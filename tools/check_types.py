from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent


def _git_lines(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def changed_src_files(repo: Path, base: str) -> list[str]:
    paths: set[str] = set()
    committed = _git_lines(repo, "diff", "--name-only", "--diff-filter=ACMR", f"{base}...HEAD")
    if committed.returncode != 0:
        committed = _git_lines(repo, "diff", "--name-only", "--diff-filter=ACMR", f"{base}..HEAD")
    if committed.returncode != 0:
        raise RuntimeError(committed.stderr.strip() or f"git diff failed for {base}")
    paths.update(line for line in committed.stdout.splitlines() if line)
    working = _git_lines(repo, "diff", "--name-only", "--diff-filter=ACMR", "HEAD")
    if working.returncode == 0:
        paths.update(line for line in working.stdout.splitlines() if line)
    untracked = _git_lines(repo, "ls-files", "--others", "--exclude-standard")
    if untracked.returncode == 0:
        paths.update(line for line in untracked.stdout.splitlines() if line)
    return sorted(
        path for path in paths if path.startswith("src/") and path.endswith(".py") and (repo / path).is_file()
    )


def find_ty() -> str | None:
    candidate = Path(sys.executable).parent / "ty"
    if candidate.is_file():
        return str(candidate)
    return shutil.which("ty")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="*")
    parser.add_argument("--base", default=None)
    parser.add_argument("--repo", type=Path, default=REPOSITORY_ROOT)
    parser.add_argument("--python", default=sys.executable)
    args = parser.parse_args(argv)
    if bool(args.base) == bool(args.files):
        print("check_types: укажите либо список файлов, либо --base <ref>", file=sys.stderr)
        return 2
    repo = args.repo.resolve()
    if args.base is not None:
        try:
            targets = changed_src_files(repo, args.base)
        except RuntimeError as exc:
            print(f"check_types: {exc}", file=sys.stderr)
            return 2
    else:
        targets = args.files
    if not targets:
        print("check_types: нет изменённых .py файлов в src/")
        return 0
    ty_bin = find_ty()
    if ty_bin is None:
        print("check_types: ty не найден", file=sys.stderr)
        return 2
    extra_args = ["--extra-search-path", "src"] if (repo / "src").is_dir() else []
    completed = subprocess.run(
        [ty_bin, "check", "--project", str(repo), "--python", args.python, *extra_args, *targets],
        cwd=repo,
        check=False,
    )
    return completed.returncode


if __name__ == "__main__":
    sys.exit(main())
