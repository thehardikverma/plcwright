"""Guards for release hygiene: one version number, metadata that PyPI needs."""

import re
from pathlib import Path

import plcwright

ROOT = Path(__file__).resolve().parents[1]


def test_version_in_pyproject_matches_package():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version = "([^"]+)"', text, re.M)
    assert m and m.group(1) == plcwright.__version__


def test_changelog_mentions_current_version():
    assert f"[{plcwright.__version__}]" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_release_workflow_uses_trusted_publishing_not_tokens():
    wf = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "id-token: write" in wf and "pypa/gh-action-pypi-publish" in wf
    assert "password:" not in wf and "PYPI_API_TOKEN" not in wf
