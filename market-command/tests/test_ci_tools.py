"""Unit tests for the CI tools: English-only gate, publication guard, secret-scan rules, changed-line parsing."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def load(name: str) -> ModuleType:
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", SCRIPTS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module   # dataclasses look the module up while the class is created
    spec.loader.exec_module(module)
    return module


english = load("check_english")
guard = load("guard")
secrets = load("secrets_scan")
changed = load("ruff_changed_lines")
gitdiff = load("gitdiff")

RU = "\u043f\u0440\u0438\u0432\u0435\u0442"  # a Cyrillic word, built from escapes so this file stays English-only


# ---------------------------------------------------------------- English-only gate

def test_comment_and_docstring_on_changed_lines_are_rejected():
    src = f'"""Module {RU}."""\n\ndef f():\n    """Docstring {RU}."""\n    x = 1  # note {RU}\n    return x\n'
    found = english.python_findings("m.py", src, {1, 4, 5})
    expected = [("m.py:5", "comment"), ("m.py:1", "docstring"), ("m.py:4", "docstring")]
    assert [(f.where, f.kind) for f in found] == expected


def test_ui_string_literal_is_allowed():
    src = f'LABEL = "{RU}"\nTITLE = ("{RU}" "{RU}")\n'
    assert english.python_findings("ui.py", src, {1, 2}) == []


def test_unchanged_lines_are_not_checked():
    src = f"x = 1  # {RU}\ny = 2  # english\n"
    assert english.python_findings("m.py", src, {2}) == []


def test_markdown_changed_lines_only():
    src = f"# Title\n\n{RU} text\nEnglish text\n"
    assert [f.where for f in english.markdown_findings("d.md", src, {3, 4})] == ["d.md:3"]
    assert english.markdown_findings("d.md", src, {4}) == []


def test_messages_and_pr_event(tmp_path):
    assert english.message_findings("commit abc", f"Fix\n\nBody {RU}\n")[0].text == f"Body {RU}"
    event = tmp_path / "event.json"
    event.write_text('{"pull_request": {"title": "Add X", "body": "' + RU + '"}}', encoding="utf-8")
    assert [f.where for f in english.event_findings(str(event))] == ["PR description"]
    assert english.event_findings(None) == []


# ---------------------------------------------------------------- publication guard

def test_hashed_terms_are_found_without_storing_them():
    entries = [guard.entry_for("Secret Org Name")]
    assert "Secret Org Name" not in str(entries)
    data = b"prefix SECRET_ORG name ... secret org name ... " * 3
    assert guard.count_terms(data, [guard.entry_for("secret-org name")]) == 3   # '_' normalizes to '-'
    assert guard.count_terms(b"Secret Org Name " * 70_000, entries) == 70_000   # crosses the 1 MiB chunk border


def test_paths_rules():
    found = guard.scan_paths([
        "market-command/data/raw/README.md",
        "market-command/data/raw/x_1.LICENSE.txt",
        "market-command/data/raw/x_1/manifest.json",
        "market-command/data/raw/x_1/sdmx_data.json",
        "market-command/lab/notes.txt",
        "board/status.md",
        "market-command/mc_x/private/key.txt",
        "market-command/docs/laboratory.md",
    ])
    assert found == [
        ("G2 raw data file", "market-command/data/raw/x_1/sdmx_data.json"),
        ("G1 forbidden directory", "market-command/lab/notes.txt"),
        ("G1 forbidden directory", "board/status.md"),
        ("G1 forbidden directory", "market-command/mc_x/private/key.txt"),
    ]


def test_contacts_and_machine_traces():
    home = "/" + "home" + "/someone/"
    drive = "C:" + "\\" + "Us" + "ers" + "\\someone"
    # Values the guard must catch are assembled at runtime, so this source file itself passes the guard.
    email = "person" + chr(64) + "company.uz"
    phone = "+998 71 123 45 " + "67"
    host = "LAPTOP" + "-ABC1234"
    text = (f"a {email} b test.person@example.test c {phone} d +998 71 000 00 00 "
            f"e {home}x f {drive}\\x g {host} h 123@users.noreply.github.com").encode()
    found = guard.scan_bytes(text, {}, text=True)
    assert dict(found) == {"G4 e-mail": 1, "G4 phone": 1, "G5 user path": 2, "G5 host name": 1}
    assert "G4 e-mail" not in guard.scan_bytes(text, {}, text=False)   # binary: only hashed terms and traces


# ---------------------------------------------------------------- secret-scan rules

HEX = "Hex High Entropy String"
CODE = "market-command/mc_x/settings.py"
STORE = "market-command/evidence/w9/manifest.json"


def test_digest_rules():
    full, short = "ab" * 32, "0f" * 8
    # digest stores (data files): any 16-64 hex digest
    assert secrets.accepted_by_rule(HEX, f'"recorded": "{short}"', STORE)
    assert not secrets.accepted_by_rule(HEX, f'"recorded": "{short}"', "market-command/evidence/w9/run.py")
    # elsewhere: only a full digest next to a digest key (assignment, mapping or comparison)
    assert secrets.accepted_by_rule(HEX, f'"sha256": "{full}"', CODE)
    assert secrets.accepted_by_rule(HEX, f'assert x["sha256"] == "{full}"', CODE)
    record = "market-command/data/ai_recorded/x.json"                                     # mc_ai record id
    assert secrets.accepted_by_rule(HEX, f' "record_key": "{full}",', record)
    assert not secrets.accepted_by_rule(HEX, f' "record_key": "{short}",', record)
    assert not secrets.accepted_by_rule(HEX, f'API_KEY = "{"3f9a" * 8}"', CODE)          # hex API key shape
    assert not secrets.accepted_by_rule(HEX, f'token = "{full}"', CODE)
    assert not secrets.accepted_by_rule(HEX, f'"sha256": "{short}"', CODE)                # truncated, not a digest
    assert secrets.accepted_by_rule("Secret Keyword", 'SECRET_SHA256 = "' + "c" * 64 + '"', CODE)
    assert not secrets.accepted_by_rule("Secret Keyword", 'password = "' + "c" * 64 + '"', CODE)
    assert not secrets.accepted_by_rule("Secret Keyword", "sec" + 'ret = "not-a-digest-value"', CODE)
    assert not secrets.accepted_by_rule("AWS Access Key", "anything", STORE)


def test_allowlist_is_bound_to_the_exact_line(tmp_path):
    (tmp_path / "f.py").write_text("x = 1\nIDENTIFIER_LIKE_TOKEN\n", encoding="utf-8")
    results = {"f.py": [{"type": "Base64 High Entropy String", "line_number": 2}]}
    allow = {("f.py", "Base64 High Entropy String", secrets.line_sha256("IDENTIFIER_LIKE_TOKEN"))}
    assert secrets.classify(results, tmp_path, allow) == (0, 1, [])
    (tmp_path / "f.py").write_text("x = 1\nIDENTIFIER_LIKE_TOKEN_EDITED\n", encoding="utf-8")
    assert secrets.classify(results, tmp_path, allow) == (0, 0, ["f.py:2: Base64 High Entropy String"])


# ---------------------------------------------------------------- git helpers

def test_relative_paths():
    inside = str(gitdiff.PROJECT / "mc_demo" / "page.py")
    assert gitdiff.relative(inside) == "mc_demo/page.py"
    assert gitdiff.relative("mc_demo/page.py") == "mc_demo/page.py"


# ---------------------------------------------------------------- diff parsing, English fallbacks, exemptions

def _git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)  # noqa: S603, S607


def test_added_lines_survive_unusual_names_and_header_like_content(tmp_path, monkeypatch):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "ci@example.invalid")
    _git(repo, "config", "user.name", "ci")
    _git(repo, "config", "core.autocrlf", "false")
    spaced, cyr = "a b.md", RU + ".md"
    for name in (spaced, cyr):
        (repo / name).write_text("one\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    rev = ["git", "-C", str(repo), "rev-parse", "HEAD"]
    base = subprocess.run(rev, capture_output=True, text=True, check=True).stdout.strip()  # noqa: S603
    # '++ x' becomes '+++ x' in the diff: it must not end the file's hunks
    (repo / spaced).write_text("one\n++ x\nthree " + RU + "\n", encoding="utf-8")
    (repo / cyr).write_text("one\ntwo\n", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "change")
    monkeypatch.setattr(gitdiff, "PROJECT", repo)
    assert gitdiff.added_lines(base) == {spaced: {2, 3}, cyr: {2}}
    assert gitdiff.hunk_lines("@@ -1 +1,2 @@\n+++ x\n+@@ -9 +9 @@\n") == {1, 2}


def test_unparsable_python_still_reports_cyrillic():
    src = f'def broken(:\n    """{RU}"""\n'
    assert [f.kind for f in english.python_findings("b.py", src, {2})] == ["unparsable file"]


def test_byte_order_mark_and_invalid_utf8_are_read(tmp_path):
    f = tmp_path / "x.py"
    f.write_bytes(b"\xef\xbb\xbf" + f'"""{RU}."""\n'.encode() + b"# invalid byte \xff here\n")
    text = english.read_text(f)
    assert not text.startswith(chr(0xFEFF))
    assert [x.kind for x in english.python_findings("x.py", text, {1})] == ["docstring"]


def test_changed_lines_keep_test_exemptions():
    setting = changed.per_file_ignores()
    assert setting.startswith("lint.per-file-ignores = {")
    assert '"**/tests/**" = [' in setting
    assert '"S101"' in setting
    assert '"PLR2004"' in setting
