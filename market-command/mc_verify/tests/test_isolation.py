"""mc_verify не импортирует mc_contracts ни в каком виде (проверка по дереву разбора)."""
import ast
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]


def _sources():
    return sorted(PKG.rglob("*.py"))


def test_sources_found():
    assert len(_sources()) >= 8


def test_no_import_of_mc_contracts():
    bad = []
    for p in _sources():
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                bad += [(p.name, a.name) for a in node.names if a.name.split(".")[0] == "mc_contracts"]
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod.split(".")[0] == "mc_contracts" or (node.level == 0 and mod == "" ):
                    bad.append((p.name, mod))
                # относительный импорт выше пакета mc_verify тоже запрещён
                if node.level >= 2 and p.parent == PKG:
                    bad.append((p.name, "." * node.level + mod))
            elif isinstance(node, ast.Call):
                fn = node.func
                name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
                if name in ("import_module", "__import__", "run_path", "run_module", "spec_from_file_location", "find_spec"):
                    for a in node.args:
                        if isinstance(a, ast.Constant) and isinstance(a.value, str) and "mc_contracts" in a.value:
                            bad.append((p.name, f"{name}({a.value})"))
    assert not bad, bad


def test_pyc_not_read():
    """Ни один исходник mc_verify не обращается к файлам *.pyc."""
    for p in _sources():
        if p.name == "test_isolation.py":
            continue
        assert ".pyc" not in p.read_text(encoding="utf-8"), p


def test_blackbox_only_via_subprocess():
    """Подпроцесс валидатора вызывается только из blackbox.py, а blackbox импортируется только испытаниями."""
    users = []
    for p in _sources():
        if p.parent.name == "tests":
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.endswith("blackbox"):
                users.append(p.name)
    assert set(users) <= {"differential.py", "mutations.py", "blindspot.py", "real_check.py", "eval_recalc.py", "blindspot_family.py", "real_index.py", "real_verdicts.py", "adversarial030.py"}, users
    checker = (PKG / "checker.py").read_text(encoding="utf-8")
    assert "subprocess" not in checker and "blackbox" not in checker
