"""Stopping a maintenance command puts back what was under way (bananawiki/ops/stopping.py), run as real processes."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# A command that stops a service, waits, and starts it again on its way out, slowly.
COMMAND = """
import subprocess, sys, time
from bananawiki.ops.stopping import clean_stop
log = open(sys.argv[1], "a", buffering=1)
try:
    with clean_stop():
        try:
            print("stopped", file=log)
            time.sleep(30)
        except BaseException:
            print("putting back", file=log)
            time.sleep(1)
            subprocess.run(["sleep", "0.5"], check=True)
            print("started", file=log)
            raise
except KeyboardInterrupt:
    sys.exit(130)
"""


def start(script: str, *arguments: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", script, *arguments], cwd=ROOT, start_new_session=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env={**os.environ, "PYTHONPATH": str(ROOT)})


def wait_for(log: Path, text: str) -> None:
    deadline = time.monotonic() + 20
    while not (log.exists() and text in log.read_text()):
        assert time.monotonic() < deadline, log.read_text() if log.exists() else "nothing"
        time.sleep(0.02)


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_the_first_signal_cleans_up_and_the_next_ones_wait_for_it(tmp_path, number):
    log = tmp_path / "log"
    process = start(COMMAND, str(log))
    wait_for(log, "stopped")
    process.send_signal(number)
    wait_for(log, "putting back")
    os.killpg(process.pid, signal.SIGINT)  # an impatient Ctrl+C reaches the commands it runs too
    os.killpg(process.pid, signal.SIGTERM)
    _output, errors = process.communicate(timeout=20)
    assert process.returncode == 130 and log.read_text().split("\n") == ["stopped", "putting back", "started", ""]
    assert errors.count("Stopping.") == 1 and "Traceback" not in errors


def test_the_command_says_it_was_interrupted_and_records_it(tmp_path, monkeypatch, capsys):
    from bananawiki.ops import cli

    monkeypatch.setattr(cli.os, "geteuid", lambda: 0)
    (tmp_path / "config").mkdir()

    def interrupted(_manager, _args):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "dispatch", interrupted)
    assert cli.main(["--root", str(tmp_path), "status"]) == 130
    assert "interrupted" in capsys.readouterr().err
    assert '"interrupted"' in (tmp_path / "config/history.jsonl").read_text()
