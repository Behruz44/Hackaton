"""Unit tests for the CI tools: English-only gate, publication guard, secret-scan rules, changed-line parsing."""

from __future__ import annotations

import importlib.util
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

def test_digest_rules():
    assert secrets.accepted_by_rule("Hex High Entropy String", '"sha256": "' + "ab" * 32 + '"')
    assert secrets.accepted_by_rule("Hex High Entropy String", '"recorded": "' + "0f" * 8 + '"')
    assert not secrets.accepted_by_rule("Hex High Entropy String", '"key": "' + "AB12" * 8 + '"')
    assert secrets.accepted_by_rule("Secret Keyword", 'SECRET_SHA256 = "' + "c" * 64 + '"')
    assert not secrets.accepted_by_rule("Secret Keyword", 'password = "' + "c" * 64 + '"')
    assert not secrets.accepted_by_rule("Secret Keyword", "sec" + 'ret = "not-a-digest-value"')
    assert not secrets.accepted_by_rule("AWS Access Key", "anything")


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
