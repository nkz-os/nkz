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


def _buttons(repo, body):
    (repo / SRC / "Panel.tsx").write_text(body)
    return subprocess.run([sys.executable, str(SCRIPT), "buttons"], cwd=repo, capture_output=True, text=True, check=False)


def test_buttons_plain_primary_passes(repo):
    res = _buttons(repo, '<Button onClick={() => go(1)} className="w-full text-nkz-sm">\n  <Icon className="w-4 h-4" /> Save\n</Button>\n')
    assert res.returncode == 0, res.stdout


def test_buttons_coloured_child_fails(repo):
    res = _buttons(repo, '<div>\n<Button onClick={() => go(a > b)} className="w-full p-4">\n  <h4 className="text-blue-900">Title</h4>\n</Button>\n</div>\n')
    assert res.returncode == 1
    assert "Panel.tsx:2" in res.stdout and "text-blue-900" in res.stdout


def test_buttons_token_text_colour_fails(repo):
    res = _buttons(repo, '<Button className="p-1">\n  <span className="text-nkz-text-primary">x</span>\n</Button>\n')
    assert res.returncode == 1


def test_buttons_explicit_variant_passes(repo):
    res = _buttons(repo, '<Button variant="ghost" className="p-4">\n  <h4 className="text-blue-900">Title</h4>\n</Button>\n')
    assert res.returncode == 0, res.stdout


def test_buttons_own_background_or_computed_class_passes(repo):
    body = '<Button className="bg-white text-gray-700 hover:bg-nkz-surface">Prev</Button>\n'
    body += '<Button className={`px-2 ${styles.base}`}><span className="text-slate-500">x</span></Button>\n'
    res = _buttons(repo, body)
    assert res.returncode == 0, res.stdout


def test_buttons_hover_background_alone_does_not_exempt(repo):
    res = _buttons(repo, '<Button className="p-1 hover:bg-slate-100"><Square className="text-slate-300" /></Button>\n')
    assert res.returncode == 1


_ROW = '<Button variant="ghost" className="w-full">\n  <div>\n    <p>Name</p>\n    <p>mail</p>\n  </div>\n</Button>\n'


def test_buttons_block_children_unchanged_passes(repo):
    _git(repo, "checkout", "-q", "main")
    (repo / SRC / "Old.tsx").write_text(_ROW)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "existing row")
    _git(repo, "checkout", "-q", "feature")
    _git(repo, "merge", "-q", "main")
    res = _run(repo, "buttons")
    assert res.returncode == 0, res.stderr
    assert "buttons with block children: 1 -> 1" in res.stdout


def test_buttons_new_block_children_fail(repo):
    (repo / SRC / "New.tsx").write_text(_ROW)
    res = _run(repo, "buttons")
    assert res.returncode == 1
    assert "0 -> 1" in res.stdout and "ListRow" in res.stderr


def test_buttons_inline_children_and_list_row_do_not_count(repo):
    body = '<Button variant="ghost"><Icon className="w-4 h-4" /><span>Save</span></Button>\n'
    body += '<ListRow>\n  <p>Name</p>\n  <p>mail</p>\n</ListRow>\n<Button variant="ghost" />\n<div />\n'
    (repo / SRC / "New.tsx").write_text(body)
    res = _run(repo, "buttons")
    assert res.returncode == 0, res.stderr
    assert "0 -> 0" in res.stdout


def test_buttons_block_children_ignore_tests_dir(repo):
    (repo / SRC / "__tests__").mkdir()
    (repo / SRC / "__tests__" / "x.test.tsx").write_text(_ROW)
    res = _run(repo, "buttons")
    assert res.returncode == 0, res.stderr
