"""``bananasuite``: check and update every BananaSuite program installed on this server.

It finds the programs from what their installers leave behind and runs each one's own updater, which backs up,
checks that the new release works and rolls back when it does not. Nothing here replaces those checks. Everything
is checked before anything is changed, and the hosting portal goes first, because the wikis and apps that sign in
through it rely on it being the newer one.

BananaWiki and BananaChat ship the same copy of this file. Standard library only, and everything is imported at
the top: the release this runs from may be replaced while it runs.
"""

from __future__ import annotations

import argparse
import json
import os
import pwd
import re
import shlex
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .stopping import clean_stop

BIN_DIR = Path("/usr/local/bin")
UNIT_DIR = Path("/etc/systemd/system")
COMMAND = "bananasuite"
MARKER = "# Managed by BananaSuite"
#: What one program may take: building a tenant image and waiting for hundreds of wikis is slow.
UPDATE_TIMEOUT = 4 * 3600
CHECK_TIMEOUT = 600
#: What putting the installed release back may take, once an updater is asked to stop.
STOP_TIMEOUT = 3600
#: The answers of an updater that mean "this program now runs what its source offers".
DONE = {"complete", "current"}
PACKAGES = {"BananaWiki": "bananawiki/__init__.py", "BananaChat": "bananachat/__init__.py"}
ORDER = ("BananaWiki Hosting", "BananaWiki", "BananaChat", "BananaGit", "BananaVibe")
_WRAPPER = re.compile(r"^exec \S*python3\S* (?P<program>.+/current/banana) --root (?P<root>.+) \"\$@\"$", re.MULTILINE)
_VERSION = re.compile(r"^__version__(?:\s*:[^=\n]+)?\s*=\s*[\"']([^\"'\n]+)[\"']", re.MULTILINE)
# The same text whichever program writes it: it looks for a program that has the command each time it runs.
LAUNCHER = f"""#!/bin/sh
{MARKER}
# Updates every BananaSuite program on this server, through the first one that has the command.
for command in "$(dirname "$0")"/*; do
  if [ -f "$command" ] && grep -qs '/current/[b]anana --root ' "$command" &&
     "$command" suite --help >/dev/null 2>&1; then
    exec "$command" suite "$@"
  fi
done
echo "bananasuite: no installed BananaWiki or BananaChat has this command yet. Update one of them first." >&2
exit 1
"""


class SuiteError(RuntimeError):
    """A program could not be checked or updated; the message is for the operator."""


@dataclass
class Program:
    """One installed program, and the commands that check and update it."""

    product: str
    name: str
    version: str
    check_command: list[str]
    update_command: list[str]
    root: Path | None = None
    revision: str = ""
    user: str = ""
    latest: str = ""
    update: bool | None = None
    problem: str = ""
    outcome: str = "not checked"
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def title(self) -> str:
        plain = self.name.casefold() in {"", self.product.casefold(), self.product.split()[0].casefold()}
        return self.product if plain else f"{self.product} ({self.name})"

    def record(self) -> dict[str, Any]:
        return {"product": self.product, "name": self.name, "version": self.version, "latest": self.latest,
                "update_available": self.update, "outcome": self.outcome,
                **({"root": str(self.root)} if self.root else {}), **({"problem": self.problem} if self.problem else {})}


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    except OSError:
        return ""


def _json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(_read(path) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def managed(bin_dir: Path) -> list[Program]:
    """The BananaWiki and BananaChat installations, whatever they were named and wherever they live."""
    found = []
    for command in sorted(bin_dir.iterdir()) if bin_dir.is_dir() else []:
        text = _read(command) if command.name != COMMAND else ""
        match = _WRAPPER.search(text) if MARKER in text else None
        if match is None:
            continue
        root = Path(match["root"])
        settings = _json(root / "config/installation.json")
        product = next((name for name, file in PACKAGES.items() if (root / "current" / file).is_file()), "")
        if not product or not settings:
            continue  # uninstalled with its data kept, or not one of ours
        version = _VERSION.search(_read(root / "current" / PACKAGES[product]))
        hosting = product == "BananaWiki" and settings.get("mode") == "hosting"
        found.append(Program("BananaWiki Hosting" if hosting else product, command.name,
                             version[1] if version else "unknown", [str(command), "source", "check"],
                             [str(command), "update"], root=root, revision=str(settings.get("revision") or "")))
    return found


def bananagit(bin_dir: Path, unit_dir: Path, root: Path) -> list[Program]:
    """BananaGit, when its updater is set up (``bananagit-update``)."""
    unit = re.search(r"^ExecStart=(.+) update --automatic$", _read(unit_dir / "bananagit-update.service"), re.MULTILINE)
    command = shlex.split(unit[1]) if unit else []
    if "--root" in command[:-1]:
        root = Path(command[command.index("--root") + 1])
    else:
        places = (bin_dir / "bananagit-update", root / "bananagit-update")
        updater = next((place for place in places if place.is_file()), None)
        command = [str(updater), "--root", str(root)] if updater else []
    if not command or not (root / "config").is_dir():
        return []
    version = str(_json(root / "config/settings.json").get("version") or "unknown")
    return [Program("BananaGit", "bananagit", version, [*command, "check"], [*command, "update"], root=root)]


def bananavibe(user: str) -> list[Program]:
    """BananaVibe of the person who ran ``sudo``: it is installed per account, with pipx."""
    pipx = shutil.which("pipx")
    if not pipx or not user:
        return []
    try:
        listed = _run([pipx, "list", "--short"], CHECK_TIMEOUT, user).stdout
    except (SuiteError, KeyError):
        return []
    version = re.search(r"^bananavibe (\S+)", listed, re.MULTILINE)
    return [Program("BananaVibe", "bananavibe", version[1], [], [pipx, "upgrade", "bananavibe"], user=user)] if version else []


def discover(bin_dir: Path = BIN_DIR, unit_dir: Path = UNIT_DIR, git_root: Path = Path("/opt/bananagit"),
             user: str = "") -> list[Program]:
    """Every installed program, in the order they are updated."""
    found = [*managed(bin_dir), *bananagit(bin_dir, unit_dir, git_root), *bananavibe(user)]
    return sorted(found, key=lambda program: (ORDER.index(program.product), program.name))


def _run(command: list[str], timeout: int, user: str = "", *, show: bool = False) -> subprocess.CompletedProcess[str]:
    """Run one updater; *show* lets its progress through to the terminal. *user*: with that account's rights."""
    options: dict[str, Any] = {}
    if user:
        account = pwd.getpwnam(user)
        options = {"user": account.pw_uid, "group": account.pw_gid, "cwd": "/",
                   "extra_groups": os.getgrouplist(user, account.pw_gid),
                   "env": {"PATH": os.environ.get("PATH", os.defpath), "HOME": account.pw_dir, "USER": user,
                           "LOGNAME": user, "LANG": "C.UTF-8"}}
    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=None if show else subprocess.PIPE, text=True, errors="replace", **options)
    except OSError as error:
        raise SuiteError(f"could not run {command[0]}: {error.strerror or error}") from None
    with process:
        try:
            output, errors = process.communicate(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
            # Never killed: an updater that is asked to stop first puts the installed release back. Ctrl+C reached it
            # as well, so it is only waited for; after a time limit or a SIGTERM to this command it is asked here.
            if str(error) != "SIGINT":
                process.send_signal(signal.SIGINT)
            try:
                process.communicate(timeout=STOP_TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
            if isinstance(error, KeyboardInterrupt):
                raise
            raise SuiteError(f"no answer within {timeout // 60} minutes") from None
        return subprocess.CompletedProcess(command, process.returncode, output, errors)


def _answer(text: str) -> dict[str, Any]:
    """The JSON object an updater prints last; lines meant for people may come before it."""
    for match in reversed(list(re.finditer(r"^\{", text, re.MULTILINE))):
        try:
            value = json.loads(text[match.start():])
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return {}


def _last_line(text: str | None) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return "".join(char if char.isprintable() else " " for char in lines[-1])[:600] if lines else ""


def check(program: Program) -> None:
    """Ask the program's update source what it offers. Changes nothing."""
    if not program.check_command:  # pipx cannot tell without upgrading
        program.latest, program.outcome = "newest", "checked"
        return
    try:
        result = _run(program.check_command, CHECK_TIMEOUT)
        answer = _answer(result.stdout)
        if result.returncode or not answer:
            raise SuiteError(_last_line(result.stderr) or f"exit {result.returncode}, without a message")
    except SuiteError as error:
        program.problem, program.outcome = str(error), "check failed"
        return
    if "revision" in answer:
        program.latest = str(answer.get("release") or f"{answer.get('selected_branch')} {str(answer['revision'])[:9]}")
        program.update = answer["revision"] != program.revision
        if program.update and answer.get("fast_forward") is False:
            program.problem = ("its source no longer continues from the installed version; review it, then run "
                               f"'{program.name} update --allow-divergent'")
    else:
        program.latest = str(answer.get("latest") or "unknown")
        program.update = bool(answer.get("update"))
    program.outcome = "check failed" if program.problem else "checked"


def install(program: Program) -> bool:
    """Run the program's own update; whether it now runs what its source offers."""
    try:
        result = _run(program.update_command, UPDATE_TIMEOUT, program.user, show=True)
        answer = _answer(result.stdout)
        outcome = str(answer.get("outcome") or ("failed" if result.returncode else "complete"))
        program.details = answer
        if result.returncode or outcome not in DONE:
            program.problem = str(answer.get("reason") or "see the messages above")[:600]
            outcome = outcome if outcome not in DONE else "needs attention"
    except (SuiteError, KeyError) as error:
        outcome, program.problem = "failed", str(error)
    program.outcome = outcome
    if outcome in DONE and program.root:
        file = PACKAGES.get(program.product.removesuffix(" Hosting"))
        version = _VERSION.search(_read(program.root / "current" / file)) if file else None
        program.version = version[1] if version else str(program.details.get("version") or program.version)
    return outcome in DONE


def table(programs: list[Program], note: Any) -> str:
    rows = [("Program", "Installed", "Available", "")]
    rows += [(program.title, program.version, program.latest or "-", note(program)) for program in programs]
    widths = [max(len(row[column]) for row in rows) for column in range(3)]
    return "\n".join("  ".join([*(cell.ljust(width) for cell, width in zip(row, widths, strict=False)),
                                row[3]]).rstrip() for row in rows)


def _checked(program: Program) -> str:
    if program.problem:
        return f"could not be checked: {program.problem}"
    if program.update is None:
        return "only an update can tell"
    return "update available" if program.update else "up to date"


def _updated(program: Program) -> str:
    words = {"complete": "updated", "current": "up to date", "checked": "not updated", "rolled_back": "put back",
             "check failed": "not updated"}
    return words.get(program.outcome, program.outcome) + (f": {program.problem}" if program.problem else "")


def chosen(programs: list[Program], only: list[str], skip: list[str]) -> list[Program]:
    """The programs named with ``--only``, without those named with ``--skip`` (a product or a command name)."""
    def named(program: Program, names: list[str]) -> bool:
        known = {program.name.casefold(), program.product.casefold(), program.product.split()[0].casefold()}
        return any(name.casefold() in known for name in names)

    for name in [*only, *skip]:
        if not any(named(program, [name]) for program in programs):
            raise SuiteError(f"{name} is not installed here. Run '{COMMAND} list' to see what is.")
    return [program for program in programs if (not only or named(program, only)) and not named(program, skip)]


def update_all(programs: list[Program], *, keep_going: bool) -> bool:
    """Update the checked *programs* in order; whether every one of them is now current.

    A check that failed stops everything before the first change, and a failed
    update stops the rest, unless *keep_going*.
    """
    if any(program.problem for program in programs) and not keep_going:
        return False
    fine = not any(program.problem for program in programs)
    for program in programs:
        if program.problem:
            continue
        if program.update is False:
            program.outcome = "current"
            continue
        print(f"\nUpdating {program.title}: {program.version} to {program.latest}", file=sys.stderr, flush=True)
        if not install(program):
            fine = False
            if not keep_going:
                break
    return fine


def install_launcher(bin_dir: Path = BIN_DIR) -> bool:
    """Put ``/usr/local/bin/bananasuite`` in place; never over a file that is not ours. Whether it is there."""
    path = bin_dir / COMMAND
    if path.is_symlink() or (path.exists() and MARKER not in _read(path)):
        return False
    if _read(path) != LAUNCHER:
        temporary = path.with_name(f".{COMMAND}.{os.getpid()}")
        try:
            temporary.write_text(LAUNCHER, encoding="utf-8")
            temporary.chmod(0o755)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return True


def remove_launcher(bin_dir: Path = BIN_DIR) -> None:
    """Remove the command once no BananaWiki or BananaChat is left that could run it."""
    path = bin_dir / COMMAND
    others = [command for command in bin_dir.iterdir()
              if command.name != COMMAND and MARKER in _read(command) and _WRAPPER.search(_read(command))]
    if not others and not path.is_symlink() and MARKER in _read(path):
        path.unlink()


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("action", choices=("list", "check", "update"),
                        help="list what is installed, check for updates without installing, or update everything")
    parser.add_argument("--only", action="append", default=[], metavar="NAME",
                        help="Only this program (bananawiki, bananachat, bananagit, bananavibe or a command name); "
                             "can be repeated")
    parser.add_argument("--skip", action="append", default=[], metavar="NAME", help="Leave this program out; can be repeated")
    parser.add_argument("--keep-going", action="store_true",
                        help="Update the others even when one cannot be checked or its update fails")
    parser.add_argument("--json", action="store_true", help="Print the result as JSON")


def run(args: argparse.Namespace, *, bin_dir: Path = BIN_DIR, unit_dir: Path = UNIT_DIR,
        git_root: Path = Path("/opt/bananagit")) -> int:
    """``suite list|check|update``. 0: everything is fine; 1: nothing could be done; 2: something needs attention;
    130: interrupted, once the program being updated had put its installed release back."""
    try:
        with clean_stop():
            return _run_action(args, bin_dir, unit_dir, git_root)
    except KeyboardInterrupt:
        print(f"{COMMAND}: interrupted. Run '{COMMAND} check' to see what is left to update.", file=sys.stderr)
        return 130


def _run_action(args: argparse.Namespace, bin_dir: Path, unit_dir: Path, git_root: Path) -> int:
    user = os.environ.get("SUDO_USER", "")
    user = "" if user == "root" else user
    try:
        programs = chosen(discover(bin_dir, unit_dir, git_root, user), args.only, args.skip)
        if not programs:
            raise SuiteError("no BananaSuite program installed with its own installer was found on this server.")
    except SuiteError as error:
        print(f"{COMMAND}: {error}", file=sys.stderr)
        return 1
    note, fine = (lambda program: str(program.root or "")), True
    if args.action != "list":
        for program in programs:
            print(f"Checking {program.title}...", file=sys.stderr, flush=True)
            check(program)
        note, fine = _checked, not any(program.problem for program in programs)
    if args.action == "update":
        started = fine or args.keep_going
        fine = update_all(programs, keep_going=args.keep_going)
        note = _updated
        if not started:
            note = _checked
            print("\nNothing was changed. Fix the problem below, leave that program out with --skip, or update the "
                  "others anyway with --keep-going.", file=sys.stderr)
    print(json.dumps([program.record() for program in programs], indent=2) if args.json else table(programs, note))
    return 0 if fine else 2
