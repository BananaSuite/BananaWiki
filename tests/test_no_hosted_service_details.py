"""Nothing a self-hosted copy ships with points at the project's own hosted service.

The contact address, the portal, the legal pages and their version belong to
whoever runs the installation: they come from its settings and its domain,
never from the service at the project's website. Only the README links there.
"""

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOMAIN = "bananawiki" + ".com"  # in two pieces, so that this file is checked too
LINKS_TO_THE_WEBSITE = {"README.md", "README.it.md"}


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="not a Git checkout, so there is no file list to check")
def test_no_file_names_the_hosted_service():
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            cwd=ROOT, capture_output=True, check=True).stdout
    files = [name for name in listed.decode().split("\0") if name and (ROOT / name).is_file()]
    assert LINKS_TO_THE_WEBSITE <= set(files), "nothing was checked"
    found = [name for name in files if name not in LINKS_TO_THE_WEBSITE
             and DOMAIN.encode() in (ROOT / name).read_bytes().lower()]
    assert found == []
