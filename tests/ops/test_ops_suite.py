"""``bananasuite``: finding and updating every BananaSuite program of a server (bananawiki/ops/suite.py)."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import pytest

from bananawiki.ops import suite


class Server:
    """A pretend server: each installed command answers from files and writes down what it was asked."""

    def __init__(self, tmp: Path):
        self.tmp, self.bin, self.units = tmp, tmp / "bin", tmp / "units"
        self.bin.mkdir()
        self.units.mkdir()
        self.log = tmp / "log"
        self.log.write_text("")

    def program(self, name: str, package: str, mode: str, *, version: str = "1.9.8", revision: str = "a" * 40,
                offered: str = "b" * 40, check: str | None = None, update: str | None = None, code: int = 0) -> Path:
        root = self.tmp / "opt" / name
        release = root / "current"
        (release / package).mkdir(parents=True)
        (release / package / "__init__.py").write_text(f'__version__ = "{version}"\n')
        (root / "config").mkdir()
        (root / "config/installation.json").write_text(json.dumps({"mode": mode, "revision": revision}))
        (root / "check").write_text(check if check is not None else json.dumps(
            {"revision": offered, "release": "v1.9.9", "fast_forward": True, "deployed": False}, indent=2))
        (root / "update").write_text(update if update is not None else "Saved a package.\n" + json.dumps(
            {"time": "now", "operation": "update", "outcome": "complete", "revision": offered}, indent=2))
        # Stands for current/banana: answers, and an update installs the new version.
        (release / "banana").write_text(
            f'#!/bin/sh\necho "{name} $*" >> {self.log}\nif [ "$3" = source ]; then cat {root}/check; exit 0; fi\n'
            f"cat {root}/update\n[ {code} = 0 ] && echo '__version__ = \"1.9.9\"' > {release / package / '__init__.py'}\n"
            f"echo 'boom: the disk is full' >&2\nexit {code}\n")
        wrapper = f'#!/bin/sh\n{suite.MARKER}\nexec /usr/bin/python3 {release / "banana"} --root {root} "$@"\n'
        (self.bin / name).write_text(wrapper)
        return root

    def git(self, *, latest: str = "v28.5.0.2", update: bool = True) -> None:
        root = self.tmp / "opt/bananagit"
        (root / "config").mkdir(parents=True)
        (root / "config/settings.json").write_text(json.dumps({"version": "28.5.0.1"}))
        script = self.bin / "bananagit-update"
        script.write_text(f'#!/bin/sh\necho "bananagit $*" >> {self.log}\ncase "$*" in\n'
                          f'*check) echo \'{json.dumps({"latest": latest, "update": update})}\';;\n'
                          f'*) echo \'{json.dumps({"outcome": "complete", "version": latest[1:]})}\';;\nesac\n')
        script.chmod(0o755)

    def calls(self) -> list[str]:
        return [line.replace(str(self.tmp), "") for line in self.log.read_text().splitlines()]

    def updates(self) -> list[str]:
        return [line.split()[0] for line in self.calls() if line.endswith(" update")]

    def run(self, *arguments: str) -> int:
        parser = argparse.ArgumentParser()
        suite.add_arguments(parser)
        return suite.run(parser.parse_args(arguments), bin_dir=self.bin, unit_dir=self.units,
                         git_root=self.tmp / "opt/bananagit")


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.delenv("SUDO_USER", raising=False)
    real = subprocess.Popen

    def through_sh(command, **options):
        # The wrappers start /usr/bin/python3; the pretend programs are shell scripts.
        script = Path(command[0])
        if script.parent == tmp_path / "bin" and "current/banana" in script.read_text():
            root = script.read_text().split("--root ")[1].split(' "$@"')[0]
            command = ["sh", f"{root}/current/banana", "--root", root, *command[1:]]
        return real(command, **options)

    monkeypatch.setattr(suite.subprocess, "Popen", through_sh)
    return Server(tmp_path)


def test_everything_is_updated_with_the_portal_first(server, capsys):
    server.program("chat", "bananachat", "web")
    server.program("bananawiki", "bananawiki", "wiki")
    server.program("portal", "bananawiki", "hosting")
    server.git()
    assert server.run("update") == 0
    assert server.updates() == ["portal", "bananawiki", "chat", "bananagit"]
    # Every source was asked before the first change.
    assert [call.split()[-1] for call in server.calls()] == ["check"] * 4 + ["update"] * 4
    shown = capsys.readouterr().out.splitlines()
    assert [line.split("  ")[0] for line in shown] == ["Program", "BananaWiki Hosting (portal)", "BananaWiki",
                                                       "BananaChat (chat)", "BananaGit"]
    assert all("updated" in line for line in shown[1:]) and "1.9.9" in shown[1] and "28.5.0.2" in shown[4]


def test_a_check_changes_nothing(server, capsys):
    server.program("bananawiki", "bananawiki", "wiki")
    server.program("bananachat", "bananachat", "web", offered="a" * 40)
    assert server.run("check") == 0
    assert server.updates() == []
    shown = capsys.readouterr().out
    assert "update available" in shown.splitlines()[1] and "up to date" in shown.splitlines()[2]


def test_what_is_current_is_left_alone(server, capsys):
    server.program("bananawiki", "bananawiki", "wiki", offered="a" * 40)
    server.git(update=False)
    assert server.run("update") == 0
    assert server.updates() == [] and "up to date" in capsys.readouterr().out


def test_a_failed_check_stops_everything_before_the_first_change(server, capsys):
    server.program("portal", "bananawiki", "hosting", check="not json\n")
    server.program("bananachat", "bananachat", "web")
    assert server.run("update") == 2
    out, err = capsys.readouterr()
    assert server.updates() == [] and "Nothing was changed" in err and "could not be checked" in out
    assert server.run("update", "--keep-going") == 2
    assert server.updates() == ["bananachat"]


def test_a_failed_update_stops_the_rest(server, capsys):
    server.program("portal", "bananawiki", "hosting", update=json.dumps({"outcome": "rolled_back", "reason": "not ready"}),
                   code=2)
    server.program("bananachat", "bananachat", "web")
    assert server.run("update") == 2
    assert server.updates() == ["portal"]
    shown = capsys.readouterr().out.splitlines()
    assert "put back: not ready" in shown[1] and "1.9.8" in shown[1] and "not updated" in shown[2]
    assert server.run("update", "--keep-going") == 2
    assert server.updates() == ["portal", "portal", "bananachat"]


def test_an_update_that_isolated_wikis_needs_attention(server, capsys):
    server.program("portal", "bananawiki", "hosting", code=2)  # outcome complete, exit code 2
    assert server.run("update") == 2
    assert "needs attention" in capsys.readouterr().out


def test_rewritten_history_is_reported_and_not_installed(server, capsys):
    server.program("bananawiki", "bananawiki", "wiki", check=json.dumps(
        {"revision": "c" * 40, "selected_branch": "main", "fast_forward": False}))
    assert server.run("update") == 2
    assert server.updates() == [] and "--allow-divergent" in capsys.readouterr().out


def test_only_and_skip(server, capsys):
    server.program("portal", "bananawiki", "hosting")
    server.program("bananachat", "bananachat", "web")
    assert server.run("update", "--only", "BananaChat") == 0
    assert server.updates() == ["bananachat"]
    assert server.run("update", "--skip", "bananachat") == 0
    assert server.updates() == ["bananachat", "portal"]
    assert server.run("update", "--only", "bananagit") == 1
    assert "bananagit is not installed here" in capsys.readouterr().err


def test_json_and_list(server, capsys):
    root = server.program("bananawiki", "bananawiki", "wiki")
    assert server.run("list", "--json") == 0
    assert server.calls() == []
    record, = json.loads(capsys.readouterr().out)
    assert record["product"] == "BananaWiki" and record["version"] == "1.9.8" and record["root"] == str(root)


def test_other_commands_and_leftovers_are_not_programs(server, capsys):
    (server.bin / "tool").write_text("#!/bin/sh\nexec /usr/bin/python3 /opt/x/current/banana --root /opt/x \"$@\"\n")
    root = server.program("bananawiki", "bananawiki", "wiki")
    (root / "config/installation.json").unlink()  # uninstalled, its data kept
    assert server.run("update") == 1
    assert "no BananaSuite program" in capsys.readouterr().err


def test_bananagit_follows_its_unit(server, tmp_path):
    """Another --root is read from the unit its updater installed."""
    (tmp_path / "srv/git/config").mkdir(parents=True)
    (server.units / "bananagit-update.service").write_text(
        f"[Service]\nExecStart=/srv/bananagit-update --root {tmp_path}/srv/git update --automatic\n")
    found, = suite.bananagit(server.bin, server.units, tmp_path / "opt/bananagit")
    assert found.update_command == ["/srv/bananagit-update", "--root", f"{tmp_path}/srv/git", "update"]


def test_the_launcher_runs_a_program_that_has_the_command(server, tmp_path):
    bin_dir = server.bin
    assert suite.install_launcher(bin_dir) and (bin_dir / "bananasuite").stat().st_mode & 0o777 == 0o755
    command = bin_dir / "bananasuite"
    nothing = subprocess.run([str(command), "check"], capture_output=True, text=True, check=False)
    assert nothing.returncode == 1 and "Update one of them first" in nothing.stderr
    for name, answer in (("alder", "exit 2"), ("birch", 'echo "birch $*"')):  # an older release, and a new one
        (bin_dir / name).write_text(f"#!/bin/sh\n{answer}\n# x/current/banana --root x\n")
        (bin_dir / name).chmod(0o755)
    done = subprocess.run([str(command), "update", "--only", "x y"], capture_output=True, text=True, check=False)
    assert done.stdout.strip() == "birch suite update --only x y"


def test_the_launcher_never_replaces_or_outlives_another_file(server):
    command = server.bin / "bananasuite"
    command.write_text("somebody else's")
    assert not suite.install_launcher(server.bin) and command.read_text() == "somebody else's"
    command.unlink()
    server.program("bananachat", "bananachat", "web")
    suite.install_launcher(server.bin)
    suite.remove_launcher(server.bin)
    assert command.exists()  # BananaChat still has it
    (server.bin / "bananachat").unlink()
    suite.remove_launcher(server.bin)
    assert not command.exists()


def test_bananavibe_is_upgraded_as_the_person_who_ran_sudo(monkeypatch):
    asked = []

    def run(command, timeout, user="", *, show=False):
        asked.append((command, user))
        return subprocess.CompletedProcess(command, 0, "bananavibe 2.0.1\nblack 26.1.0\n", "")

    monkeypatch.setattr(suite.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(suite, "_run", run)
    found, = suite.bananavibe("luca")
    suite.check(found)
    assert found.version == "2.0.1" and suite.install(found)
    assert asked == [(["/usr/bin/pipx", "list", "--short"], "luca"), (["/usr/bin/pipx", "upgrade", "bananavibe"], "luca")]
    assert suite.bananavibe("") == []  # a root shell has no BananaVibe of its own


def test_the_controller_has_the_command(server, monkeypatch, capsys):
    from bananawiki.ops import cli

    monkeypatch.setattr(cli.os, "geteuid", lambda: 0)
    monkeypatch.setattr(suite, "BIN_DIR", server.bin)
    monkeypatch.setattr(suite, "install_launcher", lambda: True)
    monkeypatch.setattr(suite, "run", lambda args: print(args.action, args.only) or 0)
    assert cli.main(["--root", "/opt/bananawiki", "suite", "update", "--only", "bananachat"]) == 0
    assert capsys.readouterr().out == "update ['bananachat']\n"
