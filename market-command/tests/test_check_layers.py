"""scripts/check_layers.py: mc_core and mc_mvp do not import mc_ai - not directly, not through a chain, not deferred."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_layers_t", ROOT / "scripts" / "check_layers.py")
cl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cl)


def tree(tmp: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp


BASE = {"mc_ai/__init__.py": "", "mc_ai/extract.py": "", "mc_core/__init__.py": "", "mc_mvp/__init__.py": "",
        "mc_demo/__init__.py": "", "mc_demo/ui.py": "import mc_ai.extract\n"}


def chains(root: Path) -> dict[str, list[str]]:
    return {v["module"]: v["chain"] for v in cl.check(root)["violations"]}


def test_clean_tree_and_allowed_direction(tmp_path):
    root = tree(tmp_path, {**BASE, "mc_mvp/evidence.py": "import json\nfrom mc_core import x\n"})
    res = cl.check(root)
    assert res["violations"] == []   # mc_demo.ui -> mc_ai is allowed
    assert res["errors"] == []


def test_direct_import_forms(tmp_path):
    root = tree(tmp_path, {**BASE, "mc_mvp/a.py": "import mc_ai\n", "mc_mvp/b.py": "from mc_ai.extract import f\n",
                           "mc_core/c.py": "from mc_ai import extract\n"})
    got = chains(root)
    assert got["mc_mvp.a"] == ["mc_mvp.a", "mc_ai"]
    assert got["mc_mvp.b"][-1].startswith("mc_ai")
    assert got["mc_core.c"][-1].startswith("mc_ai")


def test_transitive_through_another_package(tmp_path):
    """mc_mvp takes the version from mc_demo; if mc_demo/__init__ pulls in mc_ai, mc_mvp violates the rule."""
    root = tree(tmp_path, {**BASE, "mc_demo/__init__.py": "from mc_demo import ui\n",
                           "mc_mvp/workbench.py": ("def v():\n    from mc_demo import DEMO_VERSION\n"
                                                   "    return DEMO_VERSION\n")})
    assert chains(root)["mc_mvp.workbench"] == ["mc_mvp.workbench", "mc_demo", "mc_demo.ui", "mc_ai"]


def test_submodule_import_does_not_count_sibling(tmp_path):
    """Importing mc_demo.page executes mc_demo/__init__ and page, but not the sibling ui."""
    root = tree(tmp_path, {**BASE, "mc_demo/page.py": "", "mc_mvp/w.py": "import mc_demo.page\n"})
    assert "mc_mvp.w" not in chains(root)


def test_dynamic_and_relative(tmp_path):
    root = tree(tmp_path, {**BASE,
                           "mc_mvp/dyn.py": "import importlib\nm = importlib.import_module('mc_ai.extract')\n",
                           "mc_mvp/dun.py": "m = __import__('mc_ai')\n",
                           "mc_mvp/sub/__init__.py": "", "mc_mvp/sub/r.py": "from .. import evidence\n",
                           "mc_mvp/evidence.py": "from . import dyn\n"})
    got = chains(root)
    assert {"mc_mvp.dyn", "mc_mvp.dun", "mc_mvp.evidence", "mc_mvp.sub.r"} <= set(got)
    assert got["mc_mvp.sub.r"] == ["mc_mvp.sub.r", "mc_mvp.evidence", "mc_mvp.dyn", "mc_ai"]


def test_banned_package_missing_still_detected(tmp_path):
    """mc_ai does not exist yet, but importing it is already a violation."""
    root = tree(tmp_path, {"mc_core/__init__.py": "import mc_ai\n", "mc_mvp/__init__.py": ""})
    assert chains(root) == {"mc_core": ["mc_core", "mc_ai"]}


def test_syntax_error_is_reported(tmp_path):
    root = tree(tmp_path, {**BASE, "mc_mvp/bad.py": "def (:\n"})
    assert cl.check(root)["errors"][0]["module"] == "mc_mvp.bad"


def test_real_repository_is_clean(tmp_path):
    out = tmp_path / "layers.json"
    cmd = [sys.executable, str(ROOT / "scripts" / "check_layers.py"), "--out", str(out)]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=300,  # noqa: S603
                          check=False)
    res = json.loads(out.read_text(encoding="utf-8"))
    assert proc.returncode == 0, proc.stdout
    assert res["violations"] == []
    assert res["errors"] == []
    assert res["modules"] > 100
