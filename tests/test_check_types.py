from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "tools" / "check_types.py"


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_types_mod", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _init_repo(repo: Path) -> str:
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "pyproject.toml").write_text('[tool.ty.environment]\nroot = ["./src"]\n', encoding="utf-8")
    pkg = repo / "src" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "base.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    (pkg / "app.py").write_text("from demo.base import VALUE\n\nRESULT: int = VALUE\n", encoding="utf-8")
    _git(repo, "add", "pyproject.toml", "src/demo/__init__.py", "src/demo/base.py", "src/demo/app.py")
    _git(repo, "commit", "-m", "base")
    return _git(repo, "rev-parse", "HEAD")


def test_no_changes_returns_zero(tmp_path):
    checker = _load_checker()
    base = _init_repo(tmp_path)
    assert checker.main(["--repo", str(tmp_path), "--base", base, "--python", sys.executable]) == 0


def test_committed_type_error_returns_one(tmp_path):
    checker = _load_checker()
    base = _init_repo(tmp_path)
    (tmp_path / "src" / "demo" / "app.py").write_text(
        'from demo.base import VALUE\n\nRESULT: int = "bad"\n', encoding="utf-8"
    )
    _git(tmp_path, "add", "src/demo/app.py")
    _git(tmp_path, "commit", "-m", "bad type")
    assert checker.main(["--repo", str(tmp_path), "--base", base, "--python", sys.executable]) == 1


def test_committed_valid_change_returns_zero(tmp_path):
    checker = _load_checker()
    base = _init_repo(tmp_path)
    (tmp_path / "src" / "demo" / "app.py").write_text(
        "from demo.base import VALUE\n\nRESULT: int = VALUE + 2\n", encoding="utf-8"
    )
    _git(tmp_path, "add", "src/demo/app.py")
    _git(tmp_path, "commit", "-m", "valid change")
    assert checker.main(["--repo", str(tmp_path), "--base", base, "--python", sys.executable]) == 0


def test_uncommitted_type_error_returns_one(tmp_path):
    checker = _load_checker()
    base = _init_repo(tmp_path)
    (tmp_path / "src" / "demo" / "app.py").write_text(
        'from demo.base import VALUE\n\nRESULT: int = "bad"\n', encoding="utf-8"
    )
    assert checker.main(["--repo", str(tmp_path), "--base", base, "--python", sys.executable]) == 1
