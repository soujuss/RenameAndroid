#!/usr/bin/env python3
"""Clean empty Java/Kotlin source directories left after package rename rollback."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable


EXCLUDED_DIRS = {
    ".git",
    ".gradle",
    ".idea",
    ".kotlin",
    "build",
    "captures",
    "node_modules",
    "out",
}

GRADLE_FILE_NAMES = {"build.gradle", "build.gradle.kts"}


class CleanupError(Exception):
    """Expected user-facing failure."""


def run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def find_git_root(project: Path) -> Path:
    result = run_git(["rev-parse", "--show-toplevel"], project)
    if result.returncode != 0:
        raise CleanupError("Target project must be inside a Git repository.")
    return Path(result.stdout.strip()).resolve()


def safe_read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        try:
            return path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            return None


def iter_files(root: Path, names: set[str] | None = None) -> Iterable[Path]:
    for current_root, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS]
        base = Path(current_root)
        for file_name in files:
            if names is not None and file_name not in names:
                continue
            yield base / file_name


def is_android_module_gradle(text: str) -> bool:
    has_android_block = re.search(r"\bandroid\s*\{", text) is not None
    has_direct_android_plugin = re.search(r"com\.android\.(application|library|test|dynamic-feature)", text) is not None
    has_android_plugin_alias = re.search(r"\balias\s*\([^)]*\bandroid[.\w-]*(application|library|test|dynamic[-.]?feature)?[^)]*\)", text) is not None
    has_android_identity = re.search(r"\b(namespace|applicationId)\s*(=|\s+)", text) is not None
    return has_android_block and (has_direct_android_plugin or has_android_plugin_alias or has_android_identity)


def find_android_module_roots(project: Path) -> list[Path]:
    roots: list[Path] = []
    for gradle_file in iter_files(project, names=GRADLE_FILE_NAMES):
        text = safe_read_text(gradle_file)
        if text is not None and is_android_module_gradle(text):
            roots.append(gradle_file.parent)
    return sorted(roots, key=lambda path: str(path))


def find_source_roots(module_roots: list[Path]) -> list[Path]:
    source_roots: list[Path] = []
    for module_root in module_roots:
        src_root = module_root / "src"
        if not src_root.is_dir():
            continue
        for source_set in src_root.iterdir():
            if not source_set.is_dir():
                continue
            for language in ("java", "kotlin"):
                source_root = source_set / language
                if source_root.is_dir():
                    source_roots.append(source_root)
    return sorted(source_roots, key=lambda path: str(path))


def is_empty_dir(path: Path) -> bool:
    try:
        next(path.iterdir())
    except StopIteration:
        return True
    except OSError:
        return False
    return False


def collect_empty_dirs(source_roots: list[Path]) -> list[Path]:
    empty_dirs: set[Path] = set()
    for source_root in source_roots:
        for current_root, dirs, files in os.walk(source_root, topdown=False):
            path = Path(current_root)
            if path == source_root:
                continue
            if files:
                continue
            child_dirs = [path / child for child in dirs]
            if all(child in empty_dirs for child in child_dirs):
                empty_dirs.add(path)
    return sorted(empty_dirs, key=lambda path: (-len(path.parts), str(path)))


def apply_cleanup(empty_dirs: list[Path], source_roots: list[Path]) -> list[Path]:
    source_root_set = {root.resolve() for root in source_roots}
    deleted: list[Path] = []
    for directory in empty_dirs:
        current = directory.resolve()
        while current.exists() and current not in source_root_set and is_empty_dir(current):
            current.rmdir()
            deleted.append(current)
            current = current.parent
    return deleted


def rel(path: Path, base: Path) -> str:
    try:
        return str(path.relative_to(base))
    except ValueError:
        return str(path)


def print_report(project: Path, git_root: Path, module_roots: list[Path], source_roots: list[Path], empty_dirs: list[Path], apply: bool) -> None:
    mode = "APPLY" if apply else "DRY-RUN"
    print(f"Mode: {mode}")
    print(f"Project: {project}")
    print(f"Git root: {git_root}")
    print(f"Android modules: {len(module_roots)}")
    for module_root in module_roots:
        print(f"  - {rel(module_root, project)}")
    print(f"\nSource roots scanned: {len(source_roots)}")
    for source_root in source_roots:
        print(f"  - {rel(source_root, project)}")
    print(f"\nEmpty directories to delete: {len(empty_dirs)}")
    for directory in empty_dirs:
        print(f"  - {rel(directory, project)}")
    if not apply:
        print("\nNo directories were deleted. Re-run with --apply to delete them.")


def build_cleanup_plan(project: Path) -> tuple[Path, list[Path], list[Path], list[Path]]:
    project = project.resolve()
    if not project.is_dir():
        raise CleanupError(f"Project path does not exist or is not a directory: {project}")
    git_root = find_git_root(project)
    module_roots = find_android_module_roots(project)
    if not module_roots:
        raise CleanupError("No Android Gradle modules found.")
    source_roots = find_source_roots(module_roots)
    empty_dirs = collect_empty_dirs(source_roots)
    return git_root, module_roots, source_roots, empty_dirs


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Clean empty Java/Kotlin source directories in Gradle Android projects.")
    parser.add_argument("--project", required=True, help="Path to the Android project root.")
    parser.add_argument("--apply", action="store_true", help="Actually delete empty directories. Without this, only prints a dry-run report.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    try:
        project = Path(args.project).resolve()
        git_root, module_roots, source_roots, empty_dirs = build_cleanup_plan(project)
        if args.apply:
            empty_dirs = apply_cleanup(empty_dirs, source_roots)
        print_report(project, git_root, module_roots, source_roots, empty_dirs, args.apply)
        return 0
    except CleanupError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
