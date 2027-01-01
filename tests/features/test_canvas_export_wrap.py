"""The canvas export breaks its text into lines as the nodes do (canvas-export.js, run under node)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from bananawiki.wiki.features.canvas import service

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")
SCRIPT = Path(service.__file__).parent / "static" / "canvas-export.js"

# Every letter is 10 wide, so a width of 100 holds ten of them.
HARNESS = r"""
"use strict";
const source = require("fs").readFileSync(process.argv[1], "utf8")
  .replace("Canvas.exportImage = function", "Canvas.Exporter = Exporter;\n  Canvas.exportImage = function");
const BW = { Canvas: {} };
new Function("BW", "window", "document", source)(BW, {}, {});
const wrap = BW.Canvas.Exporter.prototype.wrap;
const measure = { measureText: (text) => ({ width: Array.from(text).length * 10 }) };
const cases = JSON.parse(process.argv[2]);
console.log(JSON.stringify(cases.map(([text, code]) => wrap.call({ measure }, text, 100, "13px x", code))));
"""


def wrapped(text, code=False):
    done = subprocess.run([NODE, "-e", HARNESS, str(SCRIPT), json.dumps([[text, code]])],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)[0]


@pytest.mark.parametrize(("text", "lines"), [
    ("one two three four", ["one two", "three four"]),
    ("see abcdefghijklmnopqrstuvwxyz now", ["see", "abcdefghij", "klmnopqrst", "uvwxyz now"]),
    ("\U0001f34c" * 12, ["\U0001f34c" * 10, "\U0001f34c" * 2]),  # never through the middle of a character
    ("a\n\nb", ["a", "", "b"]),
    ("", [""]),
])
def test_long_words_go_on_in_the_next_line(text, lines):
    assert wrapped(text) == lines


def test_code_keeps_its_lines():
    assert wrapped("x" * 30 + "\ny", code=True) == ["x" * 30, "y"]
