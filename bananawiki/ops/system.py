"""Everything that touches the host: accounts, systemd, pip, Docker, HTTP probes.

Kept apart from the lifecycle decisions in :mod:`.manager` so tests can run
the whole controller against a fake host. All commands go through
:meth:`System.run` (injectable ``runner``) and all HTTP probes through
``probe``.
"""

from __future__ import annotations

import contextlib
import errno
import grp
import http.client
import ipaddress
import json
import os
import pwd
import re
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
from collections.abc import Callable, Collection, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from . import MANAGED_MARKER, project_quota, suite, tenant_quotas, units
from .caddy_blocks import parse_version
from .files import (
    TENANT_DEPTH,
    Refused,
    atomic_write,
    digest_file,
    open_directory,
    open_regular,
    read_environment,
    read_json,
)
from .profile import TENANT_IMAGE, ReleaseFeatures, Service, agent_socket, hosting_storage_link, inside_tenant
from .runtime_agent import ISOLATED_WIKIS, ROUTES_FILE, ROUTES_WANTED, AgentError, load_config

Runner = Callable[..., subprocess.CompletedProcess]
AUXILIARY_SUFFIXES = ("-tts", "-maintenance", "-agent")
TENANT_FILTER = "label=org.bananawiki.role=tenant"
TRUE_VALUES = frozenset({"1", "true", "yes", "on"})  # how the portal reads a boolean setting
# The PATH of commands run through runuser as the service account: minimal, but with the sbin directories,
# where runuser itself is on Debian, Ubuntu and Fedora.
SERVICE_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
INSTANCE_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}")  # the portal's plugin state names (never an option)
PLUGIN_FOLDER = "external_plugins"  # BW_EXTERNAL_PLUGINS_DIR inside the tenant's /data
QUARANTINE_MARKER = "plugin_quarantine"  # under HOSTING_PLATFORM_STATE_DIR/<instance id>/
SYSTEM_PYTHON = "/usr/bin/python3"  # what the installed command and the agent unit run the controller with
PREFLIGHT_TIMEOUT = 180
BUILDKIT_PACKAGES = ("On Debian and Ubuntu with Docker from the distribution (docker.io): sudo apt install "
                     "docker-buildx. With Docker CE from Docker's repository (docker-ce): sudo apt install "
                     "docker-buildx-plugin. Check with 'docker buildx version'.")


def output_tail(result: subprocess.CompletedProcess, lines: int) -> str:
    """The last *lines* non-empty lines a failed command printed (its error, usually), on one line."""
    text = (result.stderr or "").strip() or (result.stdout or "").strip()
    tail = [line.strip() for line in text.splitlines() if line.strip()][-lines:]
    return " | ".join(tail)[-1000:]


def platform_state_dir(root: Path, environment: dict[str, str]) -> Path:
    """Where the portal keeps its platform state (``hosting/config.py``): next to its database unless configured."""
    configured = environment.get("HOSTING_PLATFORM_STATE_DIR", "").strip()
    if configured:
        return Path(configured)
    database = Path(environment.get("HOSTING_DATABASE_PATH", "").strip() or root / "data/hosting.db")
    return database.parent / "platform_state"


def _quarantine_marked(state: Path, instance_id: str) -> bool:
    """Whether the plugin quarantine marker of *instance_id* is set, as the portal reads it (plugin_safety)."""
    marker = state / instance_id / QUARANTINE_MARKER
    return marker.is_file() and not marker.is_symlink()


class Readiness(NamedTuple):
    """What :meth:`System.readiness` found when it stopped waiting."""

    platform: list[str]  # why the application itself is not ready (services, /health, Docker, routes)
    tenants: dict[str, str]  # data directory -> why that wiki, one the caller waited for, does not serve

    @property
    def ready(self) -> bool:
        return not self.platform and not self.tenants


class DockerUnavailable(Refused):
    """Docker did not answer when an operation began (:meth:`System.check_docker`): nothing was changed."""


class TenantStorageUnsupported(Refused):
    """The wikis running when an operation began could not start again (:meth:`System.check_tenant_storage`)."""


class BuildKitUnavailable(Refused):
    """Docker cannot build with BuildKit (no buildx component), which the tenant image needs: nothing was changed."""


class CandidateRefused(Refused):
    """The new release's own preflight (``banana preflight``) refused this server before anything stopped."""


class CandidateUnavailable(Refused):
    """The new release's preflight could not decide because of the host for now (Docker did not answer, no answer
    in time): nothing stopped, and the revision is not recorded as failed (the next run asks again)."""


class InvalidTenantQuotas(Refused, ValueError):
    """``BW_HOSTING_TENANT_QUOTAS`` in ``app.env`` is not auto, required or off; checked before anything changes."""


def base_images(dockerfile: Path) -> list[str]:
    """The registry images a Dockerfile builds ``FROM`` (earlier stages, ``scratch`` and variables excluded)."""
    images: list[str] = []
    stages: set[str] = set()
    for line in dockerfile.read_text(encoding="utf-8").splitlines():
        words = [word for word in line.split() if not word.startswith("--")]
        if len(words) < 2 or words[0].upper() != "FROM":
            continue
        image = words[1]
        if image.lower() not in stages and image != "scratch" and "$" not in image and image not in images:
            images.append(image)
        if len(words) >= 4 and words[2].upper() == "AS":
            stages.add(words[3].lower())
    return images


def needs_buildkit(dockerfile: Path) -> bool:
    """Whether a Dockerfile needs BuildKit: a ``# syntax=`` frontend or ``RUN --mount`` (every release since 1.7)."""
    for line in dockerfile.read_text(encoding="utf-8").splitlines():
        stripped = line.strip().lower()
        if stripped.startswith("# syntax=") or stripped.startswith("run") and "--mount=" in stripped:
            return True
    return False


def set_release_owner(path: Path, uid: int, gid: int, *, readonly: bool = False) -> None:
    """Change ownership through directory descriptors, never following links.

    ``readonly`` seals the tree (directories 0750, files 0640/0750). Hard links
    and special files are refused so the service cannot plant a link to a
    root-owned file for us to chown.
    """
    def visit(descriptor: int) -> None:
        if readonly:
            os.fchown(descriptor, uid, gid)
            os.fchmod(descriptor, 0o750)  # nosec B103 - release code read by the service group
        for name in os.listdir(descriptor):
            try:
                child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor)
            except OSError as error:
                if error.errno == errno.ELOOP:
                    continue  # virtual environments link to the system interpreter
                raise
            try:
                info = os.fstat(child)
                if stat.S_ISDIR(info.st_mode):
                    visit(child)
                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    os.fchown(child, uid, gid)
                    if readonly:
                        os.fchmod(child, 0o750 if info.st_mode & 0o111 else 0o640)
                else:
                    raise ValueError("Release builds cannot contain special files or hard links.")
            finally:
                os.close(child)
        if not readonly:
            os.fchown(descriptor, uid, gid)

    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        visit(descriptor)
    finally:
        os.close(descriptor)


def _http_status(url: str, *, deadline: float = 15) -> int:
    """``GET`` *url* straight from its address and return the status: no proxy, no redirect.

    Tenants answer these probes, so a reply is never followed anywhere (a
    redirect is just its 3xx status) and the whole exchange is bounded: a peer
    that trickles its reply is cut off after *deadline* seconds, not only
    after 5 silent seconds.
    """
    parts = urllib.parse.urlsplit(url)
    connection = http.client.HTTPConnection(parts.hostname or "", parts.port, timeout=5)
    expired = threading.Event()

    def expire() -> None:
        expired.set()
        sock = connection.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)  # wakes the blocked read
            except OSError:
                pass  # already closed or never connected: nothing is left to wake

    timer = threading.Timer(deadline, expire)
    timer.daemon = True
    timer.start()
    try:
        connection.request("GET", parts.path or "/")
        status = connection.getresponse().status
    except Exception as error:
        if expired.is_set():  # the cut usually surfaces as a closed connection or a malformed reply
            raise TimeoutError(f"No complete reply within {deadline} seconds.") from error
        raise
    finally:
        timer.cancel()
        connection.close()
    if expired.is_set():  # what was read before the cut may still parse as a reply
        raise TimeoutError(f"No complete reply within {deadline} seconds.")
    return int(status)


class System:
    unit_dir = Path("/etc/systemd/system")
    bin_dir = Path("/usr/local/bin")
    proxy_file = Path("/etc/caddy/Caddyfile")
    state_dir = Path("/var/lib")

    def __init__(self, *, log_dir: Path | None = None, runner: Runner | None = None,
                 probe: Callable[[str], int] | None = None, sleep: Callable[[float], None] = time.sleep):
        self.log_dir = log_dir
        self.runner = runner or subprocess.run
        self.probe = probe or _http_status
        self.sleep = sleep

    # Commands

    def run(self, command: Sequence[Any], *, check: bool = True, timeout: int = 600, cwd: Path | None = None,
            env: dict[str, str] | None = None, tail: int = 0) -> subprocess.CompletedProcess:
        """Run *command*; with *check*, a failure raises with the private log's path and, given *tail*, the
        last lines the command printed (for a build: why it failed, not only its exit code).

        *env*, when given, is the command's whole environment: nothing of the
        controller's own is added (a caller that wants it passes it along)."""
        arguments = [str(part) for part in command]
        result = self.runner(arguments, capture_output=True, text=True, timeout=timeout, cwd=cwd, check=False,
                             **({"env": env} if env is not None else {}))
        if check and result.returncode:
            detail = ""
            if self.log_dir:
                log = self.log_dir / "last-command.log"
                atomic_write(log, ((result.stdout or "") + "\n" + (result.stderr or ""))[-100000:])
                detail = f" Details are in the private log {log}."
            name = Path(arguments[0]).name
            cause = output_tail(result, tail) if tail else ""
            raise RuntimeError(f"{name} {arguments[1] if len(arguments) > 1 else ''} failed "
                               f"(exit {result.returncode}){': ' + cause if cause else ''}.{detail}")
        return result

    # Accounts and permissions

    def identity(self, name: str) -> tuple[int, int]:
        entry = pwd.getpwnam(name)
        return entry.pw_uid, entry.pw_gid

    def account(self, settings: dict[str, Any]) -> tuple[int, int]:
        name = settings["service"]
        try:
            uid, gid = self.identity(name)
        except KeyError:
            self.run(["useradd", "--system", "--user-group", "--home-dir", str(Path(settings["root"]) / "data"),
                      "--shell", "/usr/sbin/nologin", name])
            uid, gid = self.identity(name)
        if uid == 0 or gid == 0:
            raise ValueError("The application cannot use the root account or group.")
        if settings["mode"] == "hosting":
            self.run(["docker", "info"], timeout=30)
        return uid, gid

    def docker_member(self, name: str) -> bool:
        try:
            return name in grp.getgrnam("docker").gr_mem
        except KeyError:
            return False

    def docker_access(self, settings: dict[str, Any], enabled: bool) -> None:
        """Grant the portal the Docker group only for 1.4 releases; later ones use the runtime agent."""
        name = settings["service"]
        if settings["mode"] != "hosting":
            return
        if enabled and not self.docker_member(name):
            self.run(["usermod", "-aG", "docker", name])
        elif not enabled and self.docker_member(name):
            self.run(["gpasswd", "-d", name, "docker"])

    def data_permissions(self, settings: dict[str, Any]) -> None:
        """Give ``data/`` to the service account (0700/0600) and make ``site/`` world-readable.

        Tenants write inside ``data/instances/<tenant>`` while this runs as
        root (containers keep running during a unit convergence), so the walk
        uses directory descriptors and ``O_NOFOLLOW`` and never changes what a
        link points to: a file swapped for a link to ``/`` or ``/etc/shadow``
        in the middle of the walk is not chowned or chmodded. Links and special
        files a tenant made in its own directory are left alone; anywhere else
        they are refused, as are hard links to files of another owner.
        """
        uid, gid = self.identity(settings["service"])
        data = Path(settings["root"]) / "data"
        data.mkdir(mode=0o700, parents=True, exist_ok=True)
        hosting = settings["mode"] == "hosting"
        for current, directories, files, directory in os.fwalk(data, follow_symlinks=False):
            os.fchown(directory, uid, gid)
            os.fchmod(directory, 0o700)
            if (hosting and directories and inside_tenant(Path(current), data)
                    and len(Path(current).relative_to(data).parts) >= TENANT_DEPTH):
                directories.clear()  # see TENANT_DEPTH: the tenant's own deeper folders are left as they are
            for name in (*directories, *files):
                path = Path(current) / name
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    continue  # visited (by descriptor) as its own step of the walk
                if stat.S_ISLNK(info.st_mode):
                    if hosting and hosting_storage_link(path, data):
                        os.chown(name, uid, gid, dir_fd=directory, follow_symlinks=False)
                    elif not (hosting and inside_tenant(path, data)):
                        raise ValueError(f"Managed data must not contain symlinks: {path}")
                    continue
                if not stat.S_ISREG(info.st_mode):
                    if hosting and inside_tenant(path, data):
                        continue
                    raise ValueError(f"Managed data must contain only regular files: {path}")
                self._own_file(directory, name, info, uid, gid, path)
        for current, directories, files in os.walk(Path(settings["root"]) / "site"):
            for path in (Path(current), *(Path(current) / name for name in (*directories, *files))):
                if path.is_symlink():
                    raise ValueError("The static site must not contain symlinks.")
                path.chmod(0o755 if path.is_dir() else 0o644)

    @staticmethod
    def _own_file(directory: int, name: str, info: os.stat_result, uid: int, gid: int, path: Path) -> None:
        try:
            descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
        except OSError as error:
            if error.errno in (errno.ELOOP, errno.ENOENT):
                return  # replaced by a link, or removed, since it was listed
            raise
        try:
            opened = os.fstat(descriptor)
            if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                return
            if opened.st_nlink > 1 and opened.st_uid != uid:
                raise ValueError(f"Managed data must not hard-link files of another owner: {path}")
            os.fchown(descriptor, uid, gid)
            os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)

    # Releases

    def prepare_release(self, settings: dict[str, Any], release: Path, features: ReleaseFeatures) -> list[str]:
        """Build the release's venv as the service user (network: PyPI), then seal the tree read-only.

        Returns warnings for the operator (a tenant image built on a cached base image).
        """
        uid, gid = self.identity(settings["service"])
        print(f"Preparing BananaWiki {settings['mode']} at {settings['revision'][:12]}.", file=sys.stderr, flush=True)
        for current, _dirs, files in os.walk(release):
            Path(current).chmod(0o755)
            for name in files:
                path = Path(current) / name
                path.chmod(0o755 if path.stat().st_mode & 0o111 else 0o644)
        python = release / ".venv/bin/python"
        pip = ["runuser", "-u", settings["service"], "--", str(python), "-m", "pip", "install",
               "--disable-pip-version-check", "--no-cache-dir", "--no-input"]
        self.run(["python3", "-m", "venv", str(release / ".venv")])
        set_release_owner(release / ".venv", uid, gid)
        # 1.7 releases ship hash-pinned locks (scripts/lock_requirements.py): every package, the installer
        # included, at the exact version and file hashes the release was tested with. Earlier releases (a
        # rollback) resolve their requirements.txt ranges as they always did.
        build_lock, lock = release / "requirements-build.lock", release / "requirements.lock"
        locked = features.hardened and build_lock.is_file() and lock.is_file()
        # Python 3.11 ensurepip also installs setuptools; refresh inherited build tools before use.
        self.run([*pip, "--only-binary=:all:", "--no-deps", "--upgrade",
                  *(["--require-hashes", "-r", str(build_lock)] if locked else ["pip>=26.2.1", "setuptools>=83"])],
                 timeout=600, cwd=release)
        print("Installing Python dependencies; this may take several minutes.", file=sys.stderr, flush=True)
        # Releases from 1.6 on install wheels only: no package build scripts run on the server.
        binary = ["--only-binary=:all:"] if features.hardened else []
        self.run([*pip, *binary, *(["--require-hashes", "-r", str(lock)] if locked
                                   else ["-r", str(release / "requirements.txt")])], timeout=1800, cwd=release)
        warnings: list[str] = []
        if settings["mode"] == "hosting":
            print("Building the tenant image from this source revision.", file=sys.stderr, flush=True)
            warnings = self.build_tenant_image(settings, release)
        set_release_owner(release, 0, gid, readonly=True)
        return warnings

    def build_tenant_image(self, settings: dict[str, Any], release: Path) -> list[str]:
        """Build ``bananawiki-tenant:<revision>`` on the newest base image, with current distribution updates.

        The base image is pulled first (Debian and CPython fixes), and a new
        ``BW_REFRESH`` value makes Docker run ``apt-get upgrade`` and the
        package installation again instead of reusing the layers an earlier
        release cached. A registry that cannot be reached does not hold the
        release back: the image is then built on the base image already on
        this host, and the returned warning says so.

        When the build fails on a newly pulled base, it is retried once on the
        previous base (tagged back for it); the base the build does not need
        is removed. The returned warnings say when either fallback was used.
        """
        dockerfile = release / "Dockerfile.tenant"
        # The Dockerfiles need BuildKit (RUN --mount): without its buildx component Docker would fall
        # back to the legacy builder, which fails half way with "the --mount option requires BuildKit". An older
        # release (a rollback) still builds with whichever builder Docker has.
        buildkit = needs_buildkit(dockerfile)
        if buildkit:
            self.check_buildkit(settings)
        warnings: list[str] = []
        replaced: dict[str, tuple[str, str]] = {}  # base image -> (previous ID, ID the pull brought)
        for image in base_images(dockerfile):
            previous = self._image_field(image, "{{.Id}}")
            try:
                pulled = not self.run(["docker", "pull", "--quiet", image], check=False, timeout=600).returncode
            except (OSError, subprocess.SubprocessError):  # a registry that does not answer in time
                pulled = False
            if not pulled:
                warnings.append(f"Could not pull {image}: the tenant image was built on the copy cached on this "
                                "host and may lack its latest fixes (distribution updates were still applied). "
                                "Check access to the registry; the next release build pulls again.")
            elif previous and (current := self._image_field(image, "{{.Id}}")) not in (None, previous):
                replaced[image] = (previous, current)
        for warning in warnings:
            print(f"Warning: {warning}", file=sys.stderr, flush=True)
        refresh = "BW_REFRESH=" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        tag = f"{TENANT_IMAGE}:{settings['revision']}"
        build = ["docker", "build", "--pull=false", "--build-arg", refresh, "-f", str(dockerfile),
                 "-t", tag, str(release)]
        unused = {image: previous for image, (previous, _current) in replaced.items()}
        environment = {**os.environ, "DOCKER_BUILDKIT": "1"} if buildkit else None
        try:
            try:
                self.run(build, timeout=1800, env=environment, tail=6)
            except BaseException as error:
                # Whatever stopped the build (a failure, a timeout, an interruption), the previous base image
                # is the one whose FFmpeg and ACL stages Docker has cached, and the pull moved the tag off it:
                # tag it again so that it is kept. Only a reported failure is retried on it.
                if not replaced or not self._tag_previous_bases(replaced, unused) or not isinstance(error, RuntimeError):
                    raise
                names = ", ".join(replaced)
                print(f"The tenant image did not build on the newly pulled {names}; retrying once on the "
                      "previous base image.", file=sys.stderr, flush=True)
                self.run(build, timeout=1800, env=environment, tail=6)
                warnings.append(f"The tenant image did not build on the newly pulled {names}: {error} It was "
                                "built on the previous base image instead and may lack its latest fixes "
                                "(distribution updates were still applied). The next release build pulls and "
                                "tries the new base image again; if it keeps failing, check that this host "
                                "reaches ffmpeg.org and snapshot.debian.org.")
                print(f"Warning: {warnings[-1]}", file=sys.stderr, flush=True)
        finally:
            # Untagged by the pull (or, after a fallback, by the new tag), it would stay on disk for good once the
            # registry moves on, even when this build failed. Docker refuses (harmlessly) while a container or
            # another tag still uses it; the layers of the tenant images built on it are kept either way.
            for identifier in unused.values():
                try:
                    self.run(["docker", "image", "rm", identifier], check=False, timeout=120)
                except (OSError, subprocess.SubprocessError):
                    pass  # best effort: an image left behind is removed by a later build or prune
        if self._image_field(tag, "{{.Id}}", present=True) is None:
            # A buildx builder other than Docker's own (docker-container driver, selected with 'docker buildx use'
            # or BUILDX_BUILDER) builds successfully and keeps the image in its own cache: every wiki would then
            # be stopped for a release whose image Docker cannot run.
            raise RuntimeError(f"The tenant image build finished, but Docker has no image {tag}: the build probably "
                               "ran on a buildx builder that keeps its results to itself (see 'docker buildx ls'). "
                               "Select Docker's own builder with 'docker buildx use default', then retry. "
                               "Nothing was stopped.")
        return warnings

    def _tag_previous_bases(self, replaced: dict[str, tuple[str, str]], unused: dict[str, str]) -> bool:
        """Tag each base image a pull replaced back to its previous ID; False when one cannot be.

        A base tagged back is kept, and the newly pulled one becomes the unused one.
        """
        for image, (previous, current) in replaced.items():
            try:  # unchecked, so the private log keeps the output of the failed build
                tag = self.run(["docker", "tag", previous, image], check=False, timeout=60)
            except (OSError, subprocess.SubprocessError):
                return False
            if tag.returncode:
                return False
            unused[image] = current
        return True

    def _image_field(self, image: str, template: str, *, present: bool = False) -> str | None:
        """A field of *image*, or None when it is unknown; *present*: any non-None answer when Docker has it."""
        try:
            result = self.run(["docker", "image", "inspect", "--format", template, image], check=False,
                              timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode:
            return None
        return (result.stdout or "").strip() or ("" if present else None)

    def tenant_firewall(self) -> str | None:
        """Why the host firewall for tenant containers is not in force, or None once this release's rules
        (the digest stamped on the table) are loaded.

        Run as root on the host (``nft list table``); see :mod:`.firewall`.
        """
        from . import firewall

        try:
            result = self.run(["nft", "list", "table", *firewall.TABLE], check=False, timeout=30)
        except FileNotFoundError:
            return "nft is not installed"
        except (OSError, subprocess.SubprocessError) as error:
            return f"nft did not answer: {error}"
        if result.returncode:
            detail = " ".join((result.stderr or "").split())[:200]
            return f"'nft list table {' '.join(firewall.TABLE)}' failed" + (f": {detail}" if detail else "")
        try:
            expected = firewall.expected_digest()
        except (OSError, ValueError) as error:
            return f"the shipped firewall rules cannot be read: {error}"
        if firewall.loaded_digest(result.stdout or "") != expected:
            return ("the loaded rules are not this release's for this host's resolvers "
                    "(load them again: sudo bananawiki firewall | sudo nft -f -)")
        return None

    def image_created(self, image: str) -> str | None:
        """When *image* was built (Docker's ``Created``), or None when unknown."""
        return self._image_field(image, "{{.Created}}")

    def image_bytes(self, image: str, volume: Path) -> int:
        """The size Docker reports for *image* when Docker keeps its images on the filesystem of *volume*, else 0."""
        try:
            answer = self.run(["docker", "info", "--format", "{{.DockerRootDir}}"], check=False, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return 0
        directory = "" if answer.returncode else (answer.stdout or "").strip()
        try:
            if not directory or os.stat(directory).st_dev != os.stat(volume).st_dev:
                return 0
        except OSError:
            return 0
        size = self._image_field(image, "{{.Size}}")
        return int(size) if size and size.isdigit() else 0

    def remove_image(self, image: str) -> bool | None:
        """Remove *image*: True once removed, None when Docker has no such image (or does not answer), False when
        Docker kept it (a container still uses it)."""
        if self._image_field(image, "{{.Id}}", present=True) is None:
            return None
        try:
            return self.run(["docker", "image", "rm", image], check=False, timeout=120).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    # Units

    def _unit(self, name: str, suffix: str = ".service") -> Path:
        return self.unit_dir / (name + suffix)

    def _check_owned(self, path: Path, root: Path) -> None:
        if path.exists() and not units.is_managed(path.read_text(encoding="utf-8", errors="replace"), root):
            raise ValueError(f"{path.name} already exists and was not installed for {root}. "
                             "Choose another --name or migrate it explicitly.")

    def preflight(self, settings: dict[str, Any], services: list[Service]) -> None:
        root = Path(settings["root"])
        for service in services:
            self._check_owned(self._unit(service.name), root)
        self._check_owned(self.bin_dir / settings["service"], root)
        with socket.socket() as probe:
            probe.settimeout(1)
            occupied = probe.connect_ex(("127.0.0.1", int(settings["port"]))) == 0
        if occupied and not self.active(settings["service"]):
            raise ValueError(f"Port {settings['port']} is already in use. Choose another --port.")

    def unit_texts(self, settings: dict[str, Any], services: list[Service],
                   features: ReleaseFeatures) -> dict[Path, str]:
        output = {self._unit(service.name): units.service_unit(settings, service, features) for service in services}
        output[self.bin_dir / settings["service"]] = units.wrapper(settings)
        return output

    def units_outdated(self, settings: dict[str, Any], services: list[Service], features: ReleaseFeatures) -> bool:
        for path, text in self.unit_texts(settings, services, features).items():
            if not path.is_file() or path.read_text(encoding="utf-8", errors="replace") != text:
                return True
        return False

    def save_units(self, settings: dict[str, Any], names: list[str]) -> dict[str, bytes | None]:
        """The current unit files (for undoing a failed convergence)."""
        paths = [self._unit(name) for name in names] + [self.bin_dir / settings["service"]]
        return {str(path): path.read_bytes() if path.is_file() else None for path in paths}

    def restore_units(self, saved: dict[str, bytes | None]) -> None:
        for name, content in saved.items():
            path = Path(name)
            if content is None:
                path.unlink(missing_ok=True)
            else:
                atomic_write(path, content, 0o755 if path.parent == self.bin_dir else 0o644)
        self.run(["systemctl", "daemon-reload"])

    def install_units(self, settings: dict[str, Any], services: list[Service], features: ReleaseFeatures) -> None:
        root = Path(settings["root"])
        texts = self.unit_texts(settings, services, features)
        for path in texts:
            self._check_owned(path, root)
        wanted = {service.name for service in services}
        stale = [settings["service"] + suffix for suffix in AUXILIARY_SUFFIXES
                 if settings["service"] + suffix not in wanted and self._unit(settings["service"] + suffix).exists()]
        for name in stale:
            if units.is_managed(self._unit(name).read_text(encoding="utf-8", errors="replace"), root):
                self.run(["systemctl", "disable", "--now", name], check=False)
                self._unit(name).unlink()
        for path, text in texts.items():
            atomic_write(path, text, 0o755 if path.parent == self.bin_dir else 0o644)
        with contextlib.suppress(OSError):  # a convenience: never a reason to fail an update
            suite.install_launcher(self.bin_dir)
        self.docker_access(settings, not features.runtime_agent)
        self.run(["systemctl", "daemon-reload"])
        self.run(["systemctl", "enable", *(service.name for service in services)])

    def _install_schedule(self, name: str, texts: tuple[str, str], enabled: bool, root: Path) -> None:
        for suffix in (".service", ".timer"):
            path = self._unit(name, suffix)
            if path.exists() and MANAGED_MARKER not in path.read_text(encoding="utf-8", errors="replace"):
                raise ValueError(f"An unrelated unit already uses the name {path.name}.")
        atomic_write(self._unit(name), texts[0], 0o644)
        atomic_write(self._unit(name, ".timer"), texts[1], 0o644)
        self.run(["systemctl", "daemon-reload"])
        self.run(["systemctl", "enable" if enabled else "disable", "--now", name + ".timer"])

    def install_timer(self, settings: dict[str, Any], policy: dict[str, Any]) -> None:
        self._install_schedule(settings["service"] + "-update", units.update_units(settings, policy),
                               policy["enabled"], Path(settings["root"]))

    def install_backup_timer(self, settings: dict[str, Any], policy: dict[str, Any]) -> None:
        self._install_schedule(settings["service"] + "-backup", units.backup_units(settings, policy),
                               policy["enabled"], Path(settings["root"]))

    def active(self, name: str) -> bool:
        return self.run(["systemctl", "is-active", "--quiet", name], check=False, timeout=15).returncode == 0

    def start(self, names: list[str]) -> None:
        if names:
            self.run(["systemctl", "start", *names], timeout=300)

    def stop(self, names: list[str]) -> None:
        if names:
            self.run(["systemctl", "stop", *reversed(names)], timeout=300)

    # Tenant containers (the controller runs as root; the portal uses the runtime agent)

    def check_docker(self, settings: dict[str, Any]) -> None:
        """Fail with :class:`DockerUnavailable` unless Docker answers (hosting only).

        Checked before an operation stops anything, so that Docker being down
        leaves everything as it was. Only ids are listed: unlike ``inspect``,
        this cannot fail because the maintenance service, still running,
        removes a wiki meanwhile.
        """
        if settings["mode"] != "hosting":
            return
        try:
            self.run(["docker", "ps", "--all", "--quiet", "--filter", TENANT_FILTER], timeout=60)
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            raise DockerUnavailable(f"Docker did not answer, so nothing was changed: {error}") from error

    def check_buildkit(self, settings: dict[str, Any]) -> None:
        """Fail with :class:`BuildKitUnavailable` unless Docker can build with BuildKit (hosting only).

        The tenant image of every release since 1.7 needs it. Checked before
        an update prepares (so before it stops) anything, and before each build.
        """
        if settings["mode"] != "hosting":
            return
        try:
            result = self.run(["docker", "buildx", "version"], check=False, timeout=30)
        except (OSError, subprocess.SubprocessError) as error:
            cause = str(error)
        else:
            if not result.returncode:
                return
            cause = output_tail(result, 2) or f"exit {result.returncode}"
        raise BuildKitUnavailable(
            "Docker cannot build images with BuildKit, which the tenant image of this release needs "
            f"('docker buildx version' failed: {cause}). Install Docker's buildx component, then retry. "
            f"{BUILDKIT_PACKAGES} Nothing was changed.")

    def tenant_quota_setting(self, settings: dict[str, Any]) -> str:
        """``BW_HOSTING_TENANT_QUOTAS`` (auto when unset); :class:`InvalidTenantQuotas` before anything changes."""
        try:
            return tenant_quotas.setting(read_environment(Path(settings["root"]) / "config/app.env"))
        except tenant_quotas.InvalidSetting as error:
            raise InvalidTenantQuotas(str(error)) from None

    def instances_dir(self, settings: dict[str, Any]) -> Path:
        root = Path(settings["root"])
        return Path(read_environment(root / "config/app.env").get("INSTANCES_DIR", root / "data/instances"))

    def tenant_storage(self, settings: dict[str, Any], *, configured: str | None = None,
                       storage: Path | None = None, agent_problem: str | None = None) -> tenant_quotas.Policy:
        """What the runtime agent decides about hard per-wiki quotas (:func:`.tenant_quotas.decide`).

        *configured* overrides ``BW_HOSTING_TENANT_QUOTAS``; *storage* is the
        directory to check (default ``INSTANCES_DIR``); *agent_problem* why the
        agent cannot use quotas whatever the storage supports (see
        :meth:`agent_unit_quotas`). The quota registry that tells lost quotas
        (:attr:`.tenant_quotas.Policy.lost`) from storage that never had them
        is the agent's ``/var/lib/<service>-quotas``.
        """
        configured = configured or self.tenant_quota_setting(settings)
        storage = storage or self.instances_dir(settings)
        registry = self.state_dir / (settings["service"] + "-quotas")
        return tenant_quotas.decide(configured, problem=lambda: agent_problem or self.storage_problem(storage),
                                    enforced_before=lambda: tenant_quotas.registry_exists(registry))

    def agent_unit_quotas(self, settings: dict[str, Any]) -> bool:
        """Whether the runtime agent's installed unit lets it use quotas (``quotactl_fd``, ``CAP_SYS_PTRACE``).

        Units of generation 3 do; an updater from before 1.7 writes generation 2.
        """
        try:
            text = self._unit(settings["service"] + "-agent").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        found = re.search(r"^# bananawiki-ops: ([0-9]{1,4})$", text, re.MULTILINE)
        return bool(found) and int(found[1]) >= units.QUOTA_GENERATION

    def storage_problem(self, storage: Path) -> str | None:
        """Why *storage* does not enforce XFS project quotas (None: it does)."""
        try:
            self.quota_storage(storage)
        except (project_quota.QuotaError, OSError) as error:
            return str(error)
        return None

    def check_tenant_storage(self, settings: dict[str, Any], *, required: bool = False) -> tenant_quotas.Policy | None:
        """Fail with :class:`TenantStorageUnsupported` unless the running wikis could start again (hosting only).

        For releases whose runtime agent starts a wiki only on storage that
        enforces XFS project quotas when ``BW_HOSTING_TENANT_QUOTAS=required``
        (the operator's opt-in; for a release from before that setting,
        *required*) asks for them; ``auto`` never refuses. Checked,
        like :meth:`check_docker`, before an operation stops anything: on other
        storage every wiki it stops would stay down until the readiness checks
        give up. Without a running wiki nothing would be kept down, and nothing
        is checked (None). Returns the policy the wikis start under.
        """
        if settings["mode"] != "hosting":
            return None
        configured = "required" if required else self.tenant_quota_setting(settings)
        try:
            running = self.run(["docker", "ps", "--quiet", "--filter", TENANT_FILTER], timeout=60).stdout.split()
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            raise DockerUnavailable(f"Docker did not answer, so nothing was changed: {error}") from error
        if not running:
            return None
        instances = self.instances_dir(settings)
        if required:
            problem = self.storage_problem(instances)
            if problem is None:
                return tenant_quotas.Policy("required", True)
            raise TenantStorageUnsupported(
                f"Could not confirm that the wiki storage {instances} enforces XFS project quotas, which this release "
                f"needs to start a wiki ({problem}), so nothing was changed: the running wikis would not start "
                "again. Put the wiki storage on an XFS filesystem mounted with prjquota (see UPGRADING.md, "
                "\"Wiki storage and hard quotas\"), then retry.")
        policy = self.tenant_storage(settings, configured=configured)
        if not policy.refused:
            return policy
        raise TenantStorageUnsupported(
            f"The wiki storage {instances} cannot start the running wikis again, so nothing was changed: "
            f"{policy.reason}")

    def quota_storage(self, instances: Path) -> None:
        """Raise unless *instances* is on XFS with project quotas enforced (:func:`.project_quota.check_storage`)."""
        project_quota.check_storage(instances)

    def staging_reserve(self, settings: dict[str, Any], staging: Path) -> int:
        """Bytes a snapshot staged at *staging* must leave free for the hosted wikis (hosting only).

        When *staging* is on the wikis' volume: the unused part of every
        admitted storage quota plus the host reserve
        (:meth:`.project_quota.ProjectQuota.reserved_bytes`). A staged copy
        that ate into it would leave admitted wikis unable to grow to the
        limits they were promised.
        """
        if settings["mode"] != "hosting":
            return 0
        root = Path(settings["root"])
        instances = self.instances_dir(settings)
        try:
            same = os.stat(staging if staging.exists() else root).st_dev == os.stat(instances).st_dev
        except OSError:
            return 0
        return self.quota_reserve(root) if same else 0

    def quota_reserve(self, root: Path) -> int:
        """The runtime agent's reservations on the wikis' volume (0 when none were ever admitted or unreadable)."""
        try:
            config = load_config(root)
            quota = config["quota"]
            # No registry: no wiki was ever put under quota here (BW_HOSTING_TENANT_QUOTAS off, or storage without
            # quotas in auto), so none was promised any space.
            if not Path(quota["state_dir"]).is_dir():
                return 0
            manager = project_quota.ProjectQuota(
                Path(config["instances_dir"]), Path(quota["state_dir"]), max_bytes=quota["max_bytes"],
                max_inodes=quota["max_inodes"], project_start=quota["project_start"],
                storage_reserve_bytes=quota["storage_reserve_bytes"])
            reserved = manager.reserved_bytes()[1]
            over = manager.overcommitted_bytes()
            if over:
                # Wikis from before 1.7 were adopted without admission (1.6 never checked plans against the
                # volume). The snapshot leaves them their adoption headroom only, so it is not refused.
                print(f"Warning: the storage limits of hosted wikis adopted from before 1.7 exceed the free space "
                      f"on their volume by {-(-over // 2**20):,} MiB, so they can run out of space before reaching "
                      "their limits. Free space on the volume, or lower their plans (or HOSTING_AGENT_MAX_INODES); "
                      "their next start then admits them.", file=sys.stderr, flush=True)
            return reserved
        except (AgentError, project_quota.QuotaError, OSError) as error:
            # Not a reason to refuse a backup or an update: the wikis' starts do not depend on it.
            try:
                off = tenant_quotas.setting(read_environment(root / "config/app.env")) == "off"
            except tenant_quotas.InvalidSetting:
                off = False
            if not off:
                print(f"Warning: the wikis' storage reservations could not be read ({error}); the snapshot only "
                      "checks physical free space.", file=sys.stderr, flush=True)
            # BW_HOSTING_TENANT_QUOTAS=off on storage without quotas: the registry left from before reserves nothing.
            return 0

    def candidate_preflight(self, settings: dict[str, Any], release: Path) -> dict[str, Any]:
        """Run the new release's own ``banana preflight`` against this server; :class:`CandidateRefused` unless it agrees.

        The installed controller cannot know what a newer release will
        refuse once it runs (storage it cannot use, a configuration it no
        longer accepts), so it asks that release's own code, before anything
        is stopped: as root with the system Python, like the installed
        command, isolated from the environment (``-I``), within a time limit.
        It answers one JSON object on its last line of output: ``{"ok": true,
        "warnings": [...], "notes": [...]}`` (exit 0) or ``{"ok": false,
        "reason": ...}`` (exit 3). Anything else (a crash, unreadable output)
        is a refusal too. A refusal that adds ``"retryable": true`` (Docker
        did not answer), no answer in time and a preflight that could not be
        started are :class:`CandidateUnavailable`: conditions of the host, not
        of the release.
        """
        command = [SYSTEM_PYTHON, "-I", str(release / "banana"), "--root", str(settings["root"]), "preflight"]
        try:
            result = self.run(command, check=False, timeout=PREFLIGHT_TIMEOUT, cwd=release)
        except subprocess.TimeoutExpired:
            raise CandidateUnavailable(f"The new release's preflight did not answer within {PREFLIGHT_TIMEOUT} "
                                       "seconds, so nothing was stopped; the next update asks again.") from None
        except (OSError, subprocess.SubprocessError) as error:
            raise CandidateUnavailable(f"The new release's preflight could not run ({error}), so nothing was "
                                       "stopped; the next update asks again.") from None
        lines = [line for line in (result.stdout or "").splitlines() if line.strip()]
        try:
            answer = json.loads(lines[-1]) if lines else None
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise CandidateRefused(f"The new release's preflight failed (exit {result.returncode}"
                                   f"{': ' + output_tail(result, 3) if output_tail(result, 3) else ''}), so nothing "
                                   "was stopped.")
        if result.returncode == 0 and answer.get("ok") is True:
            return answer
        reason = str(answer.get("reason") or f"exit {result.returncode}")[:2000]
        if answer.get("retryable") is True:
            raise CandidateUnavailable(f"The new release could not check this server for now, so nothing was "
                                       f"stopped; the next update asks again: {reason}")
        raise CandidateRefused(f"The new release cannot run on this server, so nothing was stopped: {reason}")

    def containers(self, settings: dict[str, Any]) -> list[dict[str, Any]]:
        if settings["mode"] != "hosting":
            return []
        # A wiki removed between ``ps`` and ``inspect`` (the maintenance service terminates wikis while it runs)
        # fails the ``inspect``: list once more, so that only a Docker that keeps failing is an error.
        for last in (False, True):
            ids = self.run(["docker", "ps", "--all", "--quiet", "--filter", TENANT_FILTER]).stdout.split()
            if not ids:
                return []
            inspected = self.run(["docker", "inspect", *ids], check=last)
            if not inspected.returncode:
                break
        base = (Path(settings["root"]) / "data/instances").resolve()
        output = []
        for item in json.loads(inspected.stdout):
            labels = item.get("Config", {}).get("Labels") or {}
            directory = Path(labels.get("org.bananawiki.data-dir", "/"))
            if not directory.is_absolute() or not directory.resolve().is_relative_to(base):
                continue
            networks = (item.get("NetworkSettings") or {}).get("Networks") or {}
            output.append({
                "id": item["Id"], "running": bool((item.get("State") or {}).get("Running")),
                "addresses": [network["IPAddress"] for network in networks.values() if network.get("IPAddress")],
                "internal_port": int(labels.get("org.bananawiki.internal-port", "5001")),
                "data_dir": str(directory),
            })
        return output

    def expected_tenant_directories(self, settings: dict[str, Any]) -> set[str]:
        """Running tenants according to the portal database."""
        return set(self._running_tenants(settings, "subdomain"))

    def _running_tenants(self, settings: dict[str, Any], column: str) -> dict[str, Any]:
        """Data directory -> *column* (``subdomain`` or ``id``) of each wiki running in the portal database."""
        root = Path(settings["root"])
        environment = read_environment(root / "config/app.env")
        database = Path(environment.get("HOSTING_DATABASE_PATH", root / "data/hosting.db"))
        base = Path(environment.get("INSTANCES_DIR", root / "data/instances")).resolve()
        if not database.is_file():
            return {}
        if column not in ("subdomain", "id"):
            raise ValueError("Unknown instance column.")
        connection = sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            # Hosting schema 4: the portal never launches a wiki whose creation did not finish.
            columns = {row[1] for row in connection.execute("PRAGMA table_info(instances)")}
            ready = " AND provisioning_state='ready'" if "provisioning_state" in columns else ""
            rows = connection.execute(f"SELECT subdomain, domain_mode, {column} FROM instances "
                                      "WHERE status='running'" + ready).fetchall()
        finally:
            connection.close()
        output = {}
        for slug, mode, value in rows:
            directory = (base / (str(slug) + ("__apex" if mode == "apex" else ""))).resolve()
            if not directory.is_relative_to(base) or directory == base:
                raise ValueError("Invalid tenant path in the hosting database.")
            output[str(directory)] = value
        return output

    def stop_tenants(self, settings: dict[str, Any], directories: Collection[str]) -> None:
        """Stop and remove the wikis of *directories* (data directories) for good, best effort; verify with containers().

        Through the runtime agent when it runs: its ``tenant.stop`` waits for
        a start of the same wiki in progress (the portal's recovery may be
        starting it right now) instead of racing it. Then, and without the
        agent, their containers are stopped and removed directly.
        """
        names = sorted(Path(directory).name for directory in directories)
        socket_path = Path(agent_socket(settings))
        if socket_path.exists():
            from .agent_client import AgentClient

            client = AgentClient(socket_path, timeout=120)
            for name in names:
                try:
                    client.call("tenant.stop", {"tenant": name, "timeout": 30})
                except AgentError as error:
                    print(f"Warning: the runtime agent did not stop {name}: {error.message}", file=sys.stderr,
                          flush=True)
        wanted = {str(directory) for directory in directories}
        listed = [item for item in self.containers(settings) if item.get("data_dir") in wanted]
        self.stop_containers(listed)
        self.remove_containers(listed)

    def mark_isolated(self, settings: dict[str, Any], reasons: dict[str, str]) -> None:
        """Record *reasons* (wiki name -> why) in the portal's ``isolated-wikis.json``, keeping earlier entries.

        The portal's recovery never starts these wikis again by itself (after
        a restart of its maintenance service or of the host) until one is
        started explicitly. The directory belongs to the portal's account, so
        nothing in it is followed, and the file is handed to that account.
        """
        root = Path(settings["root"])
        uid, gid = self.identity(settings["service"])
        location = platform_state_dir(root, read_environment(root / "config/app.env"))
        try:
            relative = location.relative_to(root / "data")
        except ValueError:
            print(f"Warning: {location} is outside {root / 'data'}, so the isolated wikis were not recorded there: "
                  "the portal starts them again when its maintenance service restarts.", file=sys.stderr, flush=True)
            return
        parent = open_directory(root, str(Path("data", relative.parent)))
        try:
            try:
                os.mkdir(relative.name, 0o700, dir_fd=parent)
                os.chown(relative.name, uid, gid, dir_fd=parent, follow_symlinks=False)
            except FileExistsError:
                pass
            state = os.open(relative.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
        finally:
            os.close(parent)
        try:
            try:
                with os.fdopen(open_regular(ISOLATED_WIKIS, dir_fd=state), "rb") as handle:
                    current = json.loads(handle.read(1024 * 1024)).get("tenants")
            except (ValueError, AttributeError, OSError):  # none yet, or not ours to keep
                current = None
            if not isinstance(current, dict):
                current = {}
            value = {"schema": 1, "tenants": {**{str(key): str(item) for key, item in current.items()}, **reasons}}
            temporary = f".{ISOLATED_WIKIS}.{os.getpid()}"
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary, dir_fd=state)
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                         dir_fd=state)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                os.fchown(handle.fileno(), uid, gid)
                handle.write(json.dumps(value, indent=2, sort_keys=True) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.rename(temporary, ISOLATED_WIKIS, src_dir_fd=state, dst_dir_fd=state)
        finally:
            os.close(state)

    # Plugin quarantine

    def plugin_quarantine_candidates(self, settings: dict[str, Any], directories: Collection[str]) -> dict[str, str]:
        """The wikis of *directories* (data directories) whose own plugins may keep them from serving, by instance id.

        Only with ``HOSTING_ALLOW_TENANT_PLUGINS`` on (otherwise no wiki runs
        third-party code): a wiki still running in the portal database whose
        plugin quarantine (the portal's marker) is not in force yet and whose
        plugin folder holds something (:meth:`holds_plugins`). Nothing is
        written; the tenant's folder is read without following links.
        """
        if settings["mode"] != "hosting" or not directories:
            return {}
        root = Path(settings["root"])
        environment = read_environment(root / "config/app.env")
        if environment.get("HOSTING_ALLOW_TENANT_PLUGINS", "").strip().lower() not in TRUE_VALUES:
            return {}
        state = platform_state_dir(root, environment)
        output = {}
        for directory, instance_id in self._running_tenants(settings, "id").items():
            if directory not in directories or not isinstance(instance_id, str) \
                    or not INSTANCE_ID.fullmatch(instance_id):
                continue
            if not _quarantine_marked(state, instance_id) and self.holds_plugins(Path(directory)):
                output[directory] = instance_id
        return output

    def plugin_quarantine_in_force(self, settings: dict[str, Any], instance_id: str) -> bool:
        """Whether the portal's plugin quarantine marker of the wiki *instance_id* is set: what keeps its plugin
        code off, whether or not its plugins were also switched off in its database."""
        root = Path(settings["root"])
        return bool(INSTANCE_ID.fullmatch(instance_id)) and _quarantine_marked(
            platform_state_dir(root, read_environment(root / "config/app.env")), instance_id)

    @staticmethod
    def holds_plugins(directory: Path) -> bool:
        """Whether the wiki at *directory* may run third-party plugins: its plugin folder is not missing or empty.

        The tenant controls that folder: it is read without following links,
        and whatever cannot be listed there (a link into the rest of its
        storage, for one) counts as plugins, so only a wiki that certainly
        has none is ruled out.
        """
        folder = directory / PLUGIN_FOLDER
        try:
            info = os.lstat(folder)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        if not stat.S_ISDIR(info.st_mode):
            return stat.S_ISLNK(info.st_mode)  # a file holds nothing a wiki could load plugins from
        try:
            descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            return True  # replaced meanwhile
        try:
            return bool(os.listdir(descriptor))
        except OSError:
            return True
        finally:
            os.close(descriptor)

    def quarantine_plugins(self, settings: dict[str, Any], instance_id: str) -> None:
        """Quarantine one wiki's third-party plugins as the portal's administrators do, and start it again.

        ``hosting-admin instance quarantine-plugins`` of the current release,
        as the service account: the portal's runtime sets the wiki's
        quarantine marker, keeps a copy of its database, switches its
        external plugins off in it (``tenant.task``) and starts the wiki,
        marked running, again without them. The marker and the copy thus
        belong to the portal, whose administrators see the quarantine and
        can lift it.
        """
        if not INSTANCE_ID.fullmatch(instance_id):
            raise ValueError("Invalid instance id.")
        root = Path(settings["root"])
        current = root / "current"
        environment = {"PATH": SERVICE_PATH, "LANG": "C.UTF-8", "HOME": str(root / "data"),
                       **read_environment(root / "config/app.env")}
        self.run(["runuser", "-u", settings["service"], "--", current / ".venv/bin/python", "-m",
                  "bananawiki.hosting.admin", "instance", "quarantine-plugins", instance_id],
                 timeout=900, cwd=current, env=environment)

    def stop_containers(self, containers: list[dict[str, Any]]) -> None:
        running = [item["id"] for item in containers if item["running"]]
        self._each_container(["docker", "stop", "--time", "30"], running)

    def remove_containers(self, containers: list[dict[str, Any]]) -> None:
        self._each_container(["docker", "rm", "--force"], [item["id"] for item in containers])

    def _each_container(self, command: list[str], ids: list[str]) -> None:
        """Run *command* on tenant containers listed earlier; one that is gone meanwhile is not an error.

        The portal's maintenance service removes the containers of the wikis
        it terminates, and a journal outlives its containers when an operation
        is interrupted. After a failure the command is repeated once on the
        containers that still exist, so any other error still fails (stopping
        and removing must not be skipped). They are never started again with
        ``docker start``: the runtime agent starts each wiki behind a mount gate
        that only its own ``tenant.start`` releases, so the portal starts them.
        """
        if not ids or self.run([*command, *ids], check=False, timeout=300).returncode == 0:
            return
        present = set(self.run(["docker", "ps", "--all", "--quiet", "--no-trunc", "--filter", TENANT_FILTER],
                               timeout=60).stdout.split())
        remaining = [identifier for identifier in ids if identifier in present]
        if remaining:
            self.run([*command, *remaining], timeout=300)

    def prune_images(self, keep_revisions: set[str]) -> list[str]:
        """Remove tenant images of releases no longer kept (images still in use are left alone)."""
        listing = self.run(["docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}", TENANT_IMAGE],
                           check=False, timeout=60)
        if listing.returncode:
            return []
        removed = []
        for tag in listing.stdout.split():
            repository, _, revision = tag.partition(":")
            if repository != TENANT_IMAGE or revision in keep_revisions or revision == "<none>":
                continue
            if self.run(["docker", "image", "rm", tag], check=False, timeout=120).returncode == 0:
                removed.append(tag)
        return removed

    # Readiness

    def readiness_timeout(self, settings: dict[str, Any], tenants: int | None = None) -> int:
        """Time for the portal to bring back every running wiki (or *tenants* of them), a few at a time."""
        if settings["mode"] != "hosting":
            return 180
        environment = read_environment(Path(settings["root"]) / "config/app.env")
        try:
            startup = max(30, min(600, int(environment.get("INSTANCE_STARTUP_TIMEOUT_SECONDS", "120"))))
            workers = max(1, min(16, int(environment.get("BW_HOSTING_RECOVERY_MAX_WORKERS", "2"))))
        except ValueError:
            startup, workers = 120, 2
        try:
            count = len(self.expected_tenant_directories(settings)) if tenants is None else tenants
        except (OSError, sqlite3.Error, ValueError):
            count = 0
        waves = max(1, (count + workers - 1) // workers)
        return min(7200, max(180, waves * (2 * startup + 120)))

    def _probe_issue(self, url: str) -> str | None:
        """Why *url* does not answer 200 (tenants answer it: anything their reply raises is a failure)."""
        try:
            status = self.probe(url)
        except Exception as error:  # noqa: BLE001 - a wiki's reply must never abort an operation
            return type(error).__name__
        return None if status == 200 else f"HTTP {status}"

    @staticmethod
    def _tenant_health_url(item: dict[str, Any] | None) -> tuple[str | None, str | None]:
        """``(health URL, None)`` for a running tenant container, else ``(None, reason)``."""
        if not item or not item["running"] or not item["addresses"]:
            return None, "no running container"
        port = item["internal_port"]
        if not 1 <= port <= 65535:
            return None, "invalid tenant port"
        try:
            address = ipaddress.ip_address(item["addresses"][0])
        except ValueError:
            return None, "invalid tenant address"
        return f"http://{address}:{port}/health", None

    def serving_tenants(self, containers: Sequence[dict[str, Any]]) -> list[str]:
        """The data directories of the wikis among *containers* that answer ``/health`` now (one probe each)."""
        serving = []
        for item in containers:
            url, _ = self._tenant_health_url(item)
            if url and self._probe_issue(url) is None:
                serving.append(item["data_dir"])
        return sorted(serving)

    def tenant_issues(self, settings: dict[str, Any], services: Sequence[Service], tenants: Collection[str],
                      platform: list[str]) -> dict[str, str]:
        """Why each wiki of *tenants* (data directories) still running in the portal database does not serve.

        A wiki serves when its container runs, answers ``/health`` on its
        bridge address and, when the portal routes it, is routed by Caddy to
        that container. Problems that are no single wiki's (Docker or the
        database unreadable, no routes published) are added to *platform*.
        """
        if settings["mode"] != "hosting" or not tenants:
            return {}
        try:
            expected = self.expected_tenant_directories(settings) & set(tenants)
            current = {item["data_dir"]: item for item in self.containers(settings)} if expected else {}
        except (OSError, sqlite3.Error, ValueError, RuntimeError, json.JSONDecodeError,
                subprocess.SubprocessError) as error:  # a Docker daemon that hangs, too
            platform.append(f"Cannot inspect required tenants: {type(error).__name__}")
            return {}
        routes = self.published_routes(settings, services, platform) if expected else None
        issues = {}
        for directory in sorted(expected):
            item = current.get(directory)
            url, issue = self._tenant_health_url(item)
            if url:
                issue = self._probe_issue(url)
            if issue is None and routes is not None and item and not self._routed(routes, directory, item):
                issue = "not routed to its container"
            if issue:
                issues[directory] = issue
        return issues

    def readiness(self, settings: dict[str, Any], services: Sequence[Service], tenants: Collection[str] = (),
                  timeout: int | None = None) -> Readiness:
        """Wait until the application and the wikis of *tenants* serve, or until *timeout* has passed.

        The application (the platform) is ready when its services are
        active, it answers ``/health`` and, while it routes wikis, their
        routes are published. Of *tenants* (data directories: the wikis that
        served before an operation) only those still running in the portal
        database are waited for, so a wiki stopped, terminated or already
        broken never delays the platform. The caller decides what a wiki that
        does not serve means; whatever was not ready is recorded in
        ``last-readiness-failure.json``.
        """
        timeout = self.readiness_timeout(settings) if timeout is None else timeout
        deadline = time.monotonic() + timeout
        while True:
            platform = [f"Service is not active: {service.name}" for service in services
                        if not self.active(service.name)]
            url = f"http://127.0.0.1:{int(settings['port'])}/health"
            issue = self._probe_issue(url)
            if issue:
                platform.append(f"{url}: {issue}")
            wikis = self.tenant_issues(settings, services, tenants, platform)
            if not platform and not wikis:
                return Readiness([], {})
            if time.monotonic() >= deadline:
                break
            self.sleep(3)
        if self.log_dir:
            issues = [*platform, *(f"Tenant {Path(directory).name}: {reason}"
                                   for directory, reason in sorted(wikis.items()))]
            atomic_write(self.log_dir / "last-readiness-failure.json", json.dumps({
                "checked_at": time.time(), "revision": settings["revision"], "timeout_seconds": timeout,
                "issues": issues[:100], "omitted_issues": max(0, len(issues) - 100),
            }, indent=2) + "\n")
        return Readiness(platform, wikis)

    # Reverse proxy

    def routes_directory(self, settings: dict[str, Any]) -> Path:
        """The runtime agent's ``StateDirectory=<service>-routes``, imported by the managed Caddyfile."""
        return self.state_dir / (settings["service"] + "-routes")

    def ensure_routes_directory(self, settings: dict[str, Any]) -> None:
        """Create the routes directory before Caddy imports it (root-owned, 0755: Caddy reads it)."""
        path = self.routes_directory(settings)
        if path.is_symlink():
            raise ValueError(f"{path} must not be a symlink.")
        path.mkdir(mode=0o755, parents=True, exist_ok=True)
        path.chmod(0o755)

    def remove_routes_directory(self, path: Path) -> None:
        if path.is_dir() and not path.is_symlink():
            for name in (ROUTES_FILE, ROUTES_WANTED):
                (path / name).unlink(missing_ok=True)
            try:
                path.rmdir()
            except OSError:
                pass  # something else was put there; leave it

    def validate_proxy(self, candidate: Path, environment: dict[str, str] | None = None) -> None:
        """``caddy validate`` with the variables Caddy's unit gets (the Cloudflare API token)."""
        extra = {**read_environment(self.caddy_environment_file), **(environment or {})}
        if not extra:
            self.run(["caddy", "validate", "--config", str(candidate), "--adapter", "caddyfile"], timeout=60)
            return
        result = self.runner(["caddy", "validate", "--config", str(candidate), "--adapter", "caddyfile"],
                             capture_output=True, text=True, timeout=60, check=False, env={**os.environ, **extra})
        if result.returncode:
            detail = ((result.stderr or "").strip().splitlines() or ["no output"])[-1]
            raise RuntimeError(f"caddy validate failed (exit {result.returncode}): {detail[:500]}")

    # Caddy's own installation (certificate modes)

    @property
    def caddy_environment_file(self) -> Path:
        """Secrets for Caddy's unit (``CLOUDFLARE_API_TOKEN``), root-only, loaded by a drop-in."""
        return self.proxy_file.parent / "bananawiki-cloudflare.env"

    @property
    def caddy_dropin(self) -> Path:
        return self.unit_dir / "caddy.service.d" / "bananawiki-cloudflare.conf"

    def caddy_version(self) -> tuple[int, int, int] | None:
        """The installed Caddy's version, or None when unknown."""
        try:
            result = self.run(["caddy", "version"], check=False, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
        return parse_version(result.stdout or "") if result.returncode == 0 else None

    def caddy_modules(self) -> set[str]:
        try:
            result = self.run(["caddy", "list-modules"], check=False, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return set()
        return {line.split()[0] for line in (result.stdout or "").splitlines() if line.strip()}

    def install_caddy_environment(self, values: dict[str, str]) -> None:
        """Write Caddy's secret environment (0600) and the systemd drop-in that loads it."""
        lines = "".join(f"{key}={value}\n" for key, value in sorted(values.items()))
        atomic_write(self.caddy_environment_file, lines, 0o600)
        atomic_write(self.caddy_dropin, f"{MANAGED_MARKER}\n[Service]\nEnvironmentFile={self.caddy_environment_file}\n",
                     0o644)
        self.run(["systemctl", "daemon-reload"])

    def install_origin_certificate(self, certificate: Path, key: Path) -> tuple[str, str]:
        """Copy a Cloudflare Origin CA certificate and key where Caddy (user ``caddy``) can read them."""
        cert_text, key_text = certificate.read_text(encoding="ascii"), key.read_text(encoding="ascii")
        if "-----BEGIN CERTIFICATE-----" not in cert_text or "PRIVATE KEY-----" not in key_text:
            raise ValueError("--origin-cert and --origin-key must be PEM files (certificate, then private key).")
        targets = (self.proxy_file.parent / "bananawiki-origin.crt", self.proxy_file.parent / "bananawiki-origin.key")
        try:
            group = grp.getgrnam("caddy").gr_gid
        except KeyError:
            group = None
        key_mode = 0o640 if group is not None else 0o600
        for target, text, mode in ((targets[0], cert_text, 0o644), (targets[1], key_text, key_mode)):
            atomic_write(target, text, mode)
            if group is not None:
                os.chown(target, 0, group)
        return str(targets[0]), str(targets[1])

    def reload_proxy(self, *, check: bool = True) -> None:
        self.run(["systemctl", "reload-or-restart", "caddy"], check=check, timeout=120)

    def published_routes(self, settings: dict[str, Any], services: Sequence[Service],
                         platform: list[str]) -> tuple[dict[str, Any], dict[str, str]] | None:
        """The portal's route table and the site block rendered for each wiki, when wikis are routed directly.

        Only for hosting releases with the runtime agent in subdomain mode
        (None otherwise). The portal publishes its table (``routes.json``)
        after it recovered the wikis; the agent renders ``tenants.caddy`` with
        each container's current address. A missing or unreadable table is a
        *platform* issue: no wiki is reachable without it.
        """
        if settings["mode"] != "hosting" or not any(service.privileged for service in services):
            return None
        environment = read_environment(Path(settings["root"]) / "config/app.env")
        mode = environment.get("HOSTING_MODE", "subdomain" if settings.get("domain") else "port").lower()
        if mode != "subdomain":
            return None
        directory = self.routes_directory(settings)
        try:
            wanted = json.loads((directory / ROUTES_WANTED).read_text(encoding="utf-8"))
            rendered = (directory / ROUTES_FILE).read_text(encoding="utf-8")
        except (OSError, ValueError):
            platform.append("The portal has not published the wiki routes yet.")
            return None
        if not isinstance(wanted, dict):
            platform.append("The published wiki routes are unreadable.")
            return None
        blocks = {}
        for block in rendered.split("\n# tenant ")[1:]:
            name, _, body = block.partition("\n")
            blocks[name] = body
        return wanted, blocks

    @staticmethod
    def _routed(routes: tuple[dict[str, Any], dict[str, str]], directory: str, item: dict[str, Any]) -> bool:
        """Whether Caddy sends the wiki to *item*; one absent from the table (suspended account) needs none."""
        wanted, blocks = routes
        tenant = Path(directory).name
        if tenant not in wanted:
            return True
        return f"reverse_proxy {item['addresses'][0]}:{item['internal_port']} " in blocks.get(tenant, "")

    # Removal

    def uninstall(self, settings: dict[str, Any], names: list[str]) -> None:
        name = settings["service"]
        root = Path(settings["root"])
        for schedule in (name + "-update", name + "-backup"):
            self.run(["systemctl", "disable", "--now", schedule + ".timer"], check=False)
            self.run(["systemctl", "stop", schedule + ".service"], check=False)
        everything = {*names, *(name + suffix for suffix in AUXILIARY_SUFFIXES), name + "-update", name + "-backup"}
        for unit in sorted(everything):
            self.run(["systemctl", "disable", unit], check=False)
            for suffix in (".service", ".timer"):
                path = self._unit(unit, suffix)
                if path.exists() and MANAGED_MARKER in path.read_text(encoding="utf-8", errors="replace"):
                    path.unlink()
        command = self.bin_dir / name
        if command.exists() and units.is_managed(command.read_text(encoding="utf-8", errors="replace"), root):
            command.unlink()
        with contextlib.suppress(OSError):
            suite.remove_launcher(self.bin_dir)
        self.docker_access(settings, False)
        self.remove_proxy(settings)
        self.run(["systemctl", "daemon-reload"])

    def remove_proxy(self, settings: dict[str, Any]) -> None:
        """Undo ``proxy --install`` only if the installed file is still exactly ours."""
        record = read_json(Path(settings["root"]) / "config/proxy.json", {})
        if not record or not self.proxy_file.is_file() or digest_file(self.proxy_file) != record.get("installed_sha256"):
            return
        backup = record.get("previous")
        if backup:
            old = Path(backup)
            if not old.is_relative_to(Path(settings["root"]) / "backups") or not old.is_file():
                raise ValueError("The saved proxy configuration is missing. Restore it before uninstalling.")
            atomic_write(self.proxy_file, old.read_bytes(), 0o644)
        else:
            atomic_write(self.proxy_file, "# BananaWiki uninstalled; no sites configured.\n", 0o644)
        self.run(["systemctl", "reload-or-restart", "caddy"])
