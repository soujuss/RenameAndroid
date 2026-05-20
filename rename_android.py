#!/usr/bin/env python3
"""Safely rename package names in Gradle Android projects."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


JAVA_KEYWORDS = {
    "abstract",
    "assert",
    "boolean",
    "break",
    "byte",
    "case",
    "catch",
    "char",
    "class",
    "const",
    "continue",
    "default",
    "do",
    "double",
    "else",
    "enum",
    "extends",
    "final",
    "finally",
    "float",
    "for",
    "goto",
    "if",
    "implements",
    "import",
    "instanceof",
    "int",
    "interface",
    "long",
    "native",
    "new",
    "package",
    "private",
    "protected",
    "public",
    "return",
    "short",
    "static",
    "strictfp",
    "super",
    "switch",
    "synchronized",
    "this",
    "throw",
    "throws",
    "transient",
    "try",
    "void",
    "volatile",
    "while",
    "true",
    "false",
    "null",
}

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
SOURCE_EXTENSIONS = {".java", ".kt", ".kts"}
TEXT_EXTENSIONS = {".xml", ".java", ".kt", ".kts", ".gradle"}


class RenameError(Exception):
    """Expected user-facing failure."""


@dataclass(frozen=True)
class AndroidModule:
    root: Path
    gradle_file: Path
    plugin_text: str


@dataclass(frozen=True)
class FileChange:
    path: Path
    before: str
    after: str


@dataclass(frozen=True)
class DirMove:
    source: Path
    target: Path


@dataclass
class RenamePlan:
    project: Path
    git_root: Path
    old_package: str
    new_package: str
    modules: list[AndroidModule]
    file_changes: list[FileChange] = field(default_factory=list)
    dir_moves: list[DirMove] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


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
        raise RenameError("Target project must be inside a Git repository.")
    return Path(result.stdout.strip()).resolve()


def ensure_clean_worktree(git_root: Path) -> None:
    result = run_git(["status", "--porcelain"], git_root)
    if result.returncode != 0:
        raise RenameError(result.stderr.strip() or "Unable to inspect Git status.")
    if result.stdout.strip():
        raise RenameError("Git worktree is not clean. Commit or stash changes before --apply.")


def is_valid_package_name(value: str) -> bool:
    ident = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
    parts = value.split(".")
    if len(parts) < 2 or any(part == "" for part in parts):
        return False
    return all(ident.match(part) and part not in JAVA_KEYWORDS for part in parts)


def validate_package_name(value: str, label: str) -> None:
    if not is_valid_package_name(value):
        raise RenameError(f"{label} is not a valid Java/Kotlin package name: {value}")


def safe_read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        try:
            return path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            return None


def iter_files(root: Path, names: set[str] | None = None, suffixes: set[str] | None = None) -> Iterable[Path]:
    for current_root, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS]
        base = Path(current_root)
        for file_name in files:
            path = base / file_name
            if names is not None and file_name not in names:
                continue
            if suffixes is not None and path.suffix not in suffixes:
                continue
            yield path


def find_android_modules(project: Path) -> list[AndroidModule]:
    modules: list[AndroidModule] = []
    for gradle_file in iter_files(project, names=GRADLE_FILE_NAMES):
        text = safe_read_text(gradle_file)
        if text is None:
            continue
        if is_android_module_gradle(text):
            modules.append(AndroidModule(gradle_file.parent, gradle_file, text))
    modules.sort(key=lambda module: str(module.root))
    return modules


def is_android_module_gradle(text: str) -> bool:
    has_android_block = re.search(r"\bandroid\s*\{", text) is not None
    has_direct_android_plugin = re.search(r"com\.android\.(application|library|test|dynamic-feature)", text) is not None
    has_android_plugin_alias = re.search(r"\balias\s*\([^)]*\bandroid[.\w-]*(application|library|test|dynamic[-.]?feature)?[^)]*\)", text) is not None
    has_android_identity = re.search(r"\b(namespace|applicationId)\s*(=|\s+)", text) is not None
    return has_android_block and (has_direct_android_plugin or has_android_plugin_alias or has_android_identity)


def extract_gradle_value(text: str, key: str) -> list[str]:
    patterns = [
        rf"\b{re.escape(key)}\s*=\s*['\"]([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)['\"]",
        rf"\b{re.escape(key)}\s+['\"]([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)['\"]",
    ]
    values: list[str] = []
    for pattern in patterns:
        values.extend(re.findall(pattern, text))
    return values


def extract_manifest_package(text: str) -> list[str]:
    return re.findall(r"<manifest\b[^>]*\bpackage\s*=\s*['\"]([^'\"]+)['\"]", text, flags=re.DOTALL)


def package_from_source_path(path: Path, source_root: Path) -> str | None:
    try:
        rel = path.parent.relative_to(source_root)
    except ValueError:
        return None
    if not rel.parts:
        return None
    package = ".".join(rel.parts)
    return package if is_valid_package_name(package) else None


def collect_package_candidates(modules: list[AndroidModule]) -> dict[str, set[str]]:
    candidates: dict[str, set[str]] = {
        "namespace": set(),
        "applicationId": set(),
        "manifest package": set(),
        "source path": set(),
    }
    for module in modules:
        candidates["namespace"].update(extract_gradle_value(module.plugin_text, "namespace"))
        candidates["applicationId"].update(extract_gradle_value(module.plugin_text, "applicationId"))
        manifest = module.root / "src" / "main" / "AndroidManifest.xml"
        if manifest.exists():
            text = safe_read_text(manifest)
            if text is not None:
                candidates["manifest package"].update(extract_manifest_package(text))
        for source_set in module.root.glob("src/*"):
            for language in ("java", "kotlin"):
                source_root = source_set / language
                if not source_root.is_dir():
                    continue
                for source_file in iter_files(source_root, suffixes={".java", ".kt"}):
                    package = package_from_source_path(source_file, source_root)
                    if package:
                        candidates["source path"].add(package)
    return candidates


def choose_old_package(candidates: dict[str, set[str]]) -> str:
    for source in ("namespace", "applicationId", "manifest package", "source path"):
        values = {value for value in candidates[source] if is_valid_package_name(value)}
        if len(values) == 1:
            return next(iter(values))
        if len(values) > 1:
            prefix_candidate = choose_prefix_candidate(values)
            if prefix_candidate:
                return prefix_candidate
    raise RenameError("Unable to infer old package name. Pass --old-package.")


def choose_prefix_candidate(values: set[str]) -> str | None:
    candidates = sorted(values, key=lambda value: (value.count("."), len(value), value))
    for candidate in candidates:
        if all(is_same_or_child_package(value, candidate) for value in values):
            return candidate
    return None


def is_same_or_child_package(value: str, package: str) -> bool:
    return value == package or value.startswith(f"{package}.")


def replace_gradle_package(text: str, old: str, new: str) -> str:
    def replace_key(source: str, key: str) -> str:
        patterns = [
            (
                rf"(\b{re.escape(key)}\s*=\s*['\"]){re.escape(old)}((?:\.[A-Za-z_][A-Za-z0-9_]*)*)(['\"])",
                rf"\g<1>{new}\2\3",
            ),
            (
                rf"(\b{re.escape(key)}\s+['\"]){re.escape(old)}((?:\.[A-Za-z_][A-Za-z0-9_]*)*)(['\"])",
                rf"\g<1>{new}\2\3",
            ),
        ]
        for pattern, replacement in patterns:
            source = re.sub(pattern, replacement, source)
        return source

    text = replace_key(text, "namespace")
    text = replace_key(text, "applicationId")
    return text


def replace_manifest_package(text: str, old: str, new: str) -> str:
    text = re.sub(
        rf"(<manifest\b[^>]*\bpackage\s*=\s*['\"]){re.escape(old)}(['\"])",
        rf"\g<1>{new}\2",
        text,
        flags=re.DOTALL,
    )
    return replace_qualified_package_refs(text, old, new)


def replace_resource_xml_package_refs(text: str, old: str, new: str) -> str:
    return replace_qualified_package_refs(text, old, new)


def replace_source_package_refs(text: str, old: str, new: str) -> str:
    text = re.sub(rf"(^\s*package\s+){re.escape(old)}(\b)", rf"\g<1>{new}\2", text, flags=re.MULTILINE)
    text = re.sub(rf"(^\s*import\s+){re.escape(old)}(\.)", rf"\g<1>{new}\2", text, flags=re.MULTILINE)
    return replace_qualified_package_refs(text, old, new)


def replace_qualified_package_refs(text: str, old: str, new: str) -> str:
    return re.sub(rf"(?<![A-Za-z0-9_]){re.escape(old)}(?=\.|[^A-Za-z0-9_]|$)", new, text)


def build_file_changes(modules: list[AndroidModule], old: str, new: str) -> tuple[list[FileChange], list[str]]:
    changes: list[FileChange] = []
    skipped: list[str] = []
    for module in modules:
        gradle_text = safe_read_text(module.gradle_file)
        if gradle_text is None:
            skipped.append(f"Skipped non-UTF-8 Gradle file: {module.gradle_file}")
        else:
            after = replace_gradle_package(gradle_text, old, new)
            if after != gradle_text:
                changes.append(FileChange(module.gradle_file, gradle_text, after))

        for source_set in module.root.glob("src/*"):
            manifest = source_set / "AndroidManifest.xml"
            if manifest.exists():
                text = safe_read_text(manifest)
                if text is None:
                    skipped.append(f"Skipped non-UTF-8 manifest: {manifest}")
                else:
                    after = replace_manifest_package(text, old, new)
                    if after != text:
                        changes.append(FileChange(manifest, text, after))

            res_root = source_set / "res"
            if res_root.is_dir():
                for resource_xml in iter_files(res_root, suffixes={".xml"}):
                    text = safe_read_text(resource_xml)
                    if text is None:
                        skipped.append(f"Skipped non-UTF-8 resource XML: {resource_xml}")
                        continue
                    after = replace_resource_xml_package_refs(text, old, new)
                    if after != text:
                        changes.append(FileChange(resource_xml, text, after))

            for language in ("java", "kotlin"):
                source_root = source_set / language
                if not source_root.is_dir():
                    continue
                for source_file in iter_files(source_root, suffixes={".java", ".kt"}):
                    text = safe_read_text(source_file)
                    if text is None:
                        skipped.append(f"Skipped non-UTF-8 source file: {source_file}")
                        continue
                    after = replace_source_package_refs(text, old, new)
                    if after != text:
                        changes.append(FileChange(source_file, text, after))
    return changes, skipped


def collect_dir_moves(modules: list[AndroidModule], old: str, new: str) -> list[DirMove]:
    moves: list[DirMove] = []
    old_parts = old.split(".")
    new_parts = new.split(".")
    for module in modules:
        for source_set in module.root.glob("src/*"):
            for language in ("java", "kotlin"):
                source_root = source_set / language
                source = source_root.joinpath(*old_parts)
                if source.is_dir():
                    moves.append(DirMove(source, source_root.joinpath(*new_parts)))
    return moves


def validate_move_conflicts(moves: list[DirMove]) -> None:
    for move in moves:
        if move.source == move.target:
            continue
        if move.target.exists():
            raise RenameError(f"Target source package path already exists: {move.target}")
        if move.target.is_relative_to(move.source):
            raise RenameError(f"New package path cannot be inside old package path: {move.target}")


def build_plan(project: Path, old_package: str | None, new_package: str) -> RenamePlan:
    project = project.resolve()
    if not project.is_dir():
        raise RenameError(f"Project path does not exist or is not a directory: {project}")
    validate_package_name(new_package, "New package")

    git_root = find_git_root(project)
    modules = find_android_modules(project)
    if not modules:
        raise RenameError("No Android Gradle modules found.")

    candidates = collect_package_candidates(modules)
    if old_package is None:
        old_package = choose_old_package(candidates)
    validate_package_name(old_package, "Old package")
    if old_package == new_package:
        raise RenameError("Old package and new package are the same.")

    file_changes, skipped = build_file_changes(modules, old_package, new_package)
    dir_moves = collect_dir_moves(modules, old_package, new_package)
    validate_move_conflicts(dir_moves)
    return RenamePlan(project, git_root, old_package, new_package, modules, file_changes, dir_moves, skipped)


def apply_plan(plan: RenamePlan) -> None:
    for change in plan.file_changes:
        change.path.write_text(change.after, encoding="utf-8", newline="")
    for move in plan.dir_moves:
        if move.source == move.target:
            continue
        move.target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(move.source), str(move.target))
        prune_empty_dirs(move.source.parent)


def prune_empty_dirs(start: Path) -> None:
    current = start
    while current.exists():
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def rel(path: Path, base: Path) -> str:
    try:
        return str(path.relative_to(base))
    except ValueError:
        return str(path)


def print_report(plan: RenamePlan, apply: bool) -> None:
    mode = "APPLY" if apply else "DRY-RUN"
    print(f"Mode: {mode}")
    print(f"Project: {plan.project}")
    print(f"Git root: {plan.git_root}")
    print(f"Old package: {plan.old_package}")
    print(f"New package: {plan.new_package}")
    print(f"Android modules: {len(plan.modules)}")
    for module in plan.modules:
        print(f"  - {rel(module.root, plan.project)}")

    print(f"\nFiles to modify: {len(plan.file_changes)}")
    for change in plan.file_changes:
        print(f"  - {rel(change.path, plan.project)}")

    print(f"\nSource directories to move: {len(plan.dir_moves)}")
    for move in plan.dir_moves:
        print(f"  - {rel(move.source, plan.project)} -> {rel(move.target, plan.project)}")

    if plan.skipped:
        print(f"\nSkipped: {len(plan.skipped)}")
        for item in plan.skipped:
            print(f"  - {item}")

    if not apply:
        print("\nNo files were changed. Re-run with --apply to execute this plan.")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Safely rename package names in Gradle Android projects.")
    parser.add_argument("--project", required=True, help="Path to the Android project root.")
    parser.add_argument("--old-package", help="Old package name. If omitted, the tool tries to infer it.")
    parser.add_argument("--new-package", required=True, help="New package name.")
    parser.add_argument("--apply", action="store_true", help="Actually modify files. Without this, only prints a dry-run report.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    try:
        plan = build_plan(Path(args.project), args.old_package, args.new_package)
        if args.apply:
            ensure_clean_worktree(plan.git_root)
            apply_plan(plan)
        print_report(plan, args.apply)
        return 0
    except RenameError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
