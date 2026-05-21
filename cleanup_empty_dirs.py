#!/usr/bin/env python3
"""Clean empty Java/Kotlin source directories left after package rename rollback."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from android_project import find_git_root as find_project_git_root
from android_project import find_gradle_source_modules
from android_project import iter_source_roots
from android_project import rel


BACKUP_FILE_SUFFIXES = ("~",)


class CleanupError(Exception):
    """Expected user-facing failure."""

    def __init__(self, message: str, code: str = "error", details: dict[str, object] | None = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}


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


def is_backup_file(path: Path) -> bool:
    return path.name.endswith(BACKUP_FILE_SUFFIXES)


def collect_cleanup_targets(source_roots: list[Path], delete_backup_files: bool = False) -> tuple[list[Path], list[Path]]:
    empty_dirs: set[Path] = set()
    backup_files: set[Path] = set()
    for source_root in source_roots:
        for current_root, dirs, files in os.walk(source_root, topdown=False):
            path = Path(current_root)
            if path == source_root:
                continue
            file_paths = [path / file_name for file_name in files]
            blocking_files = [file_path for file_path in file_paths if not (delete_backup_files and is_backup_file(file_path))]
            if blocking_files:
                continue
            child_dirs = [path / child for child in dirs]
            if all(child in empty_dirs for child in child_dirs):
                empty_dirs.add(path)
                if delete_backup_files:
                    backup_files.update(file_path for file_path in file_paths if is_backup_file(file_path))
    return (
        sorted(empty_dirs, key=lambda path: (-len(path.parts), str(path))),
        sorted(backup_files, key=lambda path: str(path)),
    )


def collect_empty_dirs(source_roots: list[Path]) -> list[Path]:
    empty_dirs, _ = collect_cleanup_targets(source_roots)
    return empty_dirs


def apply_cleanup(empty_dirs: list[Path], source_roots: list[Path], backup_files: list[Path] | None = None) -> list[Path]:
    for backup_file in backup_files or []:
        if backup_file.exists() and is_backup_file(backup_file):
            backup_file.unlink()

    source_root_set = {root.resolve() for root in source_roots}
    deleted: list[Path] = []
    for directory in empty_dirs:
        current = directory.resolve()
        while current.exists() and current not in source_root_set and is_empty_dir(current):
            current.rmdir()
            deleted.append(current)
            current = current.parent
    return deleted


def print_report(
    project: Path,
    git_root: Path,
    module_roots: list[Path],
    source_roots: list[Path],
    empty_dirs: list[Path],
    backup_files: list[Path],
    apply: bool,
) -> None:
    mode = "APPLY" if apply else "DRY-RUN"
    print(f"Mode: {mode}")
    print(f"Project: {project}")
    print(f"Git root: {git_root}")
    print(f"Gradle source modules: {len(module_roots)}")
    for module_root in module_roots:
        print(f"  - {rel(module_root, project)}")
    print(f"\nSource roots scanned: {len(source_roots)}")
    for source_root in source_roots:
        print(f"  - {rel(source_root, project)}")
    print(f"\nEmpty directories to delete: {len(empty_dirs)}")
    for directory in empty_dirs:
        print(f"  - {rel(directory, project)}")
    if backup_files:
        print(f"\nBackup files to delete: {len(backup_files)}")
        for backup_file in backup_files:
            print(f"  - {rel(backup_file, project)}")
    if not apply:
        print("\nNo directories were deleted. Re-run with --apply to delete them.")


def cleanup_to_json(
    project: Path,
    git_root: Path,
    module_roots: list[Path],
    source_roots: list[Path],
    empty_dirs: list[Path],
    backup_files: list[Path],
    apply: bool,
) -> dict[str, object]:
    return {
        "status": "success",
        "mode": "apply" if apply else "dry-run",
        "project": str(project),
        "git_root": str(git_root),
        "modules": [rel(module_root, project) for module_root in module_roots],
        "source_roots": [rel(source_root, project) for source_root in source_roots],
        "empty_dirs": [rel(directory, project) for directory in empty_dirs],
        "backup_files_to_delete": [rel(backup_file, project) for backup_file in backup_files],
    }


def error_to_json(error: CleanupError) -> dict[str, object]:
    payload: dict[str, object] = {
        "status": "error",
        "error": error.message,
        "code": error.code,
    }
    if error.details:
        payload["details"] = error.details
    return payload


def print_json(payload: dict[str, object]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def build_cleanup_plan(project: Path, delete_backup_files: bool = False) -> tuple[Path, list[Path], list[Path], list[Path], list[Path]]:
    project = project.resolve()
    if not project.is_dir():
        raise CleanupError(f"Project path does not exist or is not a directory: {project}")
    git_root = find_git_root(project)
    module_roots = [module.root for module in find_gradle_source_modules(project)]
    if not module_roots:
        raise CleanupError("No Gradle source modules found.")
    source_roots = find_source_roots(module_roots)
    empty_dirs, backup_files = collect_cleanup_targets(source_roots, delete_backup_files)
    return git_root, module_roots, source_roots, empty_dirs, backup_files


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Clean empty Java/Kotlin source directories in Gradle Android projects.")
    parser.add_argument("--project", required=True, help="Path to the Android project root.")
    parser.add_argument("--apply", action="store_true", help="Actually delete empty directories. Without this, only prints a dry-run report.")
    parser.add_argument("--delete-backup-files", action="store_true", help="Also delete editor backup files ending with '~' when they are the only files blocking empty directory cleanup.")
    parser.add_argument("--json", action="store_true", help="Print a machine-readable JSON report.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    try:
        project = Path(args.project).resolve()
        git_root, module_roots, source_roots, empty_dirs, backup_files = build_cleanup_plan(project, args.delete_backup_files)
        if args.apply:
            empty_dirs = apply_cleanup(empty_dirs, source_roots, backup_files)
        if args.json:
            print_json(cleanup_to_json(project, git_root, module_roots, source_roots, empty_dirs, backup_files, args.apply))
        else:
            print_report(project, git_root, module_roots, source_roots, empty_dirs, backup_files, args.apply)
        return 0
    except CleanupError as exc:
        if args.json:
            print_json(error_to_json(exc))
        else:
            print(f"Error: {exc.message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
