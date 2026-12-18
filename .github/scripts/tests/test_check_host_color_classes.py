"""Host colour-class guards: loose colours may not go up; the module bridge list only shrinks."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "check_host_color_classes.py"
SRC = "apps/host/src"
LIST = "apps/host/module-guaranteed-classes.json"


def _git(repo, *args):
    subprocess.check_call(["git", "-C", str(repo), *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / SRC / "pages").mkdir(parents=True)
    (tmp_path / SRC / "App.tsx").write_text('<div className="text-gray-700 dark:text-gray-200 bg-nkz-surface" />\n')
    (tmp_path / SRC / "pages" / "Home.tsx").write_text('<p className="border-slate-200" />\n')
    (tmp_path / LIST).write_text(json.dumps(["bg-gray-50", "text-gray-700"]) + "\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "checkout", "-q", "-b", "feature")
    return tmp_path


def _run(repo, *args):
    return subprocess.run([sys.executable, str(SCRIPT), *args, "--base", "main"], cwd=repo, capture_output=True, text=True, check=False)


def test_ratchet_unchanged_passes(repo):
    res = _run(repo, "ratchet")
    assert res.returncode == 0, res.stderr
    assert "loose palette classes: 3 -> 3" in res.stdout
    assert "dark: variants: 1 -> 1" in res.stdout


def test_ratchet_new_loose_colour_fails(repo):
    (repo / SRC / "pages" / "New.tsx").write_text('<p className="bg-red-100" />\n')
    res = _run(repo, "ratchet")
    assert res.returncode == 1
    assert "loose palette classes" in res.stderr


def test_ratchet_new_dark_variant_fails(repo):
    (repo / SRC / "pages" / "Home.tsx").write_text('<p className="border-slate-200 dark:opacity-50" />\n')
    res = _run(repo, "ratchet")
    assert res.returncode == 1
    assert "dark: variants" in res.stderr


def test_ratchet_tokens_and_removals_pass(repo):
    (repo / SRC / "App.tsx").write_text('<div className="text-nkz-text-primary bg-nkz-surface" />\n')
    res = _run(repo, "ratchet")
    assert res.returncode == 0, res.stderr
    assert "loose palette classes: 3 -> 1" in res.stdout


def test_guaranteed_shrink_passes(repo):
    (repo / LIST).write_text(json.dumps(["bg-gray-50"]) + "\n")
    assert _run(repo, "guaranteed").returncode == 0


def test_guaranteed_growth_fails(repo):
    (repo / LIST).write_text(json.dumps(["bg-gray-50", "bg-red-100", "text-gray-700"]) + "\n")
    res = _run(repo, "guaranteed")
    assert res.returncode == 1
    assert "'bg-red-100' was added" in res.stderr


def test_guaranteed_unsorted_or_foreign_entry_fails(repo):
    (repo / LIST).write_text(json.dumps(["text-gray-700", "bg-gray-50"]) + "\n")
    assert "sorted" in _run(repo, "guaranteed").stderr
    (repo / LIST).write_text(json.dumps(["bg-gray-50", "flex"]) + "\n")
    assert "'flex' is not a palette colour class" in _run(repo, "guaranteed").stderr


def test_guaranteed_first_version_passes(repo):
    _git(repo, "checkout", "-q", "main")
    _git(repo, "rm", "-q", LIST)
    _git(repo, "commit", "-q", "-m", "no list")
    _git(repo, "checkout", "-q", "-b", "first")
    (repo / LIST).write_text(json.dumps(["bg-gray-50", "hover:bg-gray-100"]) + "\n")
    res = _run(repo, "guaranteed")
    assert res.returncode == 0, res.stderr
    assert "first version" in res.stdout


def test_guaranteed_css_must_define_every_entry(repo):
    css = repo / "out.css"
    css.write_text(".bg-gray-50{background:#f9fafb}.hover\\:text-gray-700:hover{color:#374151}")
    res = _run(repo, "guaranteed", "--css", str(css))
    assert res.returncode == 1
    assert "'text-gray-700' has no rule" in res.stderr
    css.write_text(".bg-gray-50{background:#f9fafb}.text-gray-700{color:#374151}")
    assert _run(repo, "guaranteed", "--css", str(css)).returncode == 0
