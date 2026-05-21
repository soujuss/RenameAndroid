#!/usr/bin/env python3
"""Clean empty Java/Kotlin source directories left after package rename rollback."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from android_project import find_android_module_roots
from android_project import find_git_root as find_project_git_root
from android_project import iter_source_roots
from android_project import rel


class CleanupError(Exception):
    """Expected user-facing failure."""


def find_git_root(project: Path) -> Path:
    return find_project_git_root(project, CleanupError)


def find_source_roots(module_roots: list[Path]) -> list[Path]:
    return sorted(
        (source_root for module_root in module_roots for source_root in iter_source_roots(module_root)),
        key=lambda path: str(path),
    )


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
