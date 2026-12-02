"""Строка «Сборка» в блоке «Версии» страницы «Состояние и журнал»: git, BUILD.json без git, ничего; BUILD.json в пакете защиты.
Настоящий репозиторий не меняется: корень подменяется временным каталогом."""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

from mc_demo import workbench as dwb
from mc_demo.i18n import tr
from mc_demo.serve import respond
from mc_demo.views import State

REPO = Path(__file__).resolve().parents[2]
IN_GIT = (REPO / ".git").exists() or (REPO.parent / ".git").exists()   # .git в market-command или в корне репозитория
STATUS = "/view/workbench?lang=%s&w.fn=status"


@pytest.fixture(scope="module")
def state():
    return State()


def page(state, lang="ru") -> str:
    code, _, body, _ = respond(state, STATUS % lang)
    assert code == 200, body[:300]
    return body.replace("<wbr>", "")


def tmp_git(path: Path) -> str:
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.test", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.test", "PATH": "/usr/bin:/bin", "HOME": str(path)}
    (path / "f").write_text("x", encoding="utf-8")
    for cmd in (["init", "-q"], ["add", "f"], ["-c", "commit.gpgsign=false", "commit", "-q", "-m", "m"]):
        subprocess.run(["git", "-C", str(path), *cmd], check=True, env=env, capture_output=True)
    return subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()


def test_git_head_short10(tmp_path):
    head = tmp_git(tmp_path)
    (tmp_path / "BUILD.json").write_text(json.dumps({"head": "0123456789"}), encoding="utf-8")   # git важнее файла
    assert dwb.build_id(tmp_path) == f"{head[:10]} (git)"


def test_git_head_in_parent_repo(tmp_path):
    """Раскладка репозитория: .git в корне, проект — подкаталог market-command (BUILD.json в репозитории нет)."""
    head = tmp_git(tmp_path)
    proj = tmp_path / "market-command"
    proj.mkdir()
    assert dwb.build_id(proj) == f"{head[:10]} (git)"


def test_package_inside_foreign_repo_uses_build_json(tmp_path):
    """Пакет распакован прямо в корень чужого репозитория: BUILD.json пакета важнее чужого HEAD уровнем выше."""
    tmp_git(tmp_path)
    proj = tmp_path / "market-command"
    proj.mkdir()
    (proj / "BUILD.json").write_text(json.dumps({"head": "abcdef0123"}), encoding="utf-8")
    assert dwb.build_id(proj) == "abcdef0123 (BUILD.json)"


def test_build_json_without_git(tmp_path):
    (tmp_path / "BUILD.json").write_text(json.dumps({"head": "abcdef0123", "mvp_version": "x"}), encoding="utf-8")
    assert dwb.build_id(tmp_path) == "abcdef0123 (BUILD.json)"


@pytest.mark.parametrize("content", [None, "не json", "[]", "{}", '{"head": 5}', '{"head": "zzzzzzzzzz"}', '{"head": "abc"}'])
def test_unknown_without_error(tmp_path, content):
    if content is not None:
        (tmp_path / "BUILD.json").write_text(content, encoding="utf-8")
    assert dwb.build_id(tmp_path) is None


def test_deeply_nested_build_json_does_not_crash(tmp_path):
    (tmp_path / "BUILD.json").write_text("[" * 200_000 + "]" * 200_000, encoding="utf-8")   # около 400 КБ вложенности
    assert dwb.build_id(tmp_path) is None


def test_deeply_nested_build_json_page_ok(state, tmp_path, monkeypatch):
    (tmp_path / "BUILD.json").write_text('{"head": ' + "[" * 100_000 + "]" * 100_000 + "}", encoding="utf-8")
    monkeypatch.setattr(dwb, "BUILD_ROOT", tmp_path)
    assert tr("ru")("wb_build_unknown") in page(state)


def test_broken_git_dir_falls_back(tmp_path):
    (tmp_path / ".git").mkdir()   # каталог .git есть, но это не репозиторий
    (tmp_path / "BUILD.json").write_text(json.dumps({"head": "abcdef0123"}), encoding="utf-8")
    assert dwb.build_id(tmp_path) == "abcdef0123 (BUILD.json)"
    (tmp_path / "BUILD.json").unlink()
    assert dwb.build_id(tmp_path) is None


@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_page_shows_build_row(state, tmp_path, monkeypatch, lang):
    t = tr(lang)
    (tmp_path / "BUILD.json").write_text(json.dumps({"head": "abcdef0123"}), encoding="utf-8")
    monkeypatch.setattr(dwb, "BUILD_ROOT", tmp_path)
    p = page(state, lang)
    assert t("wb_build") in p and "abcdef0123" in p
    (tmp_path / "BUILD.json").unlink()
    p = page(state, lang)   # ничего нет: страница открывается, строка «неизвестна»
    assert t("wb_build") in p and t("wb_build_unknown") in p


@pytest.mark.skipif(not IN_GIT, reason="распакованный пакет без .git: сборка берётся из BUILD.json")
def test_page_in_real_repo_shows_git_head(state):
    p = page(state)
    head = dwb.build_id()
    assert head is not None and head.endswith("(git)") and head in p
    assert tr("ru")("wb_build") in p


def test_all_digit_head_passes_number_check(state, tmp_path, monkeypatch):
    # head из одних цифр не должен считаться «числом без источника»
    from mc_demo import check
    (tmp_path / "BUILD.json").write_text(json.dumps({"head": "1234567890"}), encoding="utf-8")
    monkeypatch.setattr(dwb, "BUILD_ROOT", tmp_path)
    q = {"w.fn": "status"}
    body = page(state)
    r = check.check_fragment(body, check.bundles_for(state, "workbench", q),
                             check.sources_for(state, "workbench", q, check.Sources(state)))
    assert r["problems"] == [] and "1234567890 (BUILD.json)" in body


def test_uz_labels_differ_from_ru():
    assert tr("uz")("wb_build") != tr("ru")("wb_build") and tr("uz")("wb_build_unknown") != tr("ru")("wb_build_unknown")


def load_builder():
    spec = importlib.util.spec_from_file_location("build_defense_pkg_t", REPO / "scripts" / "build_defense_pkg.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.mark.skipif(not IN_GIT, reason="нужен git-репозиторий: время берётся из коммита")
def test_package_build_json_in_manifest_and_scanner_clean(tmp_path):
    b = load_builder()
    pkg = tmp_path / "pkg"
    code = pkg / "market-command"
    (code / "mc_mvp").mkdir(parents=True)
    (code / "mc_mvp" / "__init__.py").write_text('VERSION = "mvp-9.9.9"\n', encoding="utf-8")
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    b.write_build_json(code, head, REPO)
    first = (code / "BUILD.json").read_bytes()
    b.write_build_json(code, head, REPO)   # повторная запись того же коммита даёт те же байты (время коммита, не текущее)
    assert (code / "BUILD.json").read_bytes() == first
    doc = json.loads((code / "BUILD.json").read_text(encoding="utf-8"))
    assert set(doc) == {"head", "built_at_utc", "mvp_version"}
    assert doc["head"] == head[:10] and doc["mvp_version"] == "mvp-9.9.9"
    assert doc["built_at_utc"].endswith("Z") and len(doc["built_at_utc"]) == 20
    lines = b.write_manifest(pkg)
    assert any(l.endswith("  ./market-command/BUILD.json") for l in lines)
    assert b.scan(pkg, lines, None)["findings"] == []
    assert dwb.build_id(code) == f"{head[:10]} (BUILD.json)"   # то, что запишет сборка, страница прочитает
