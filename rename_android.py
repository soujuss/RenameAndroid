#!/usr/bin/env python3
"""Safely rename package names in Gradle Android projects."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from android_project import AndroidModule
from android_project import EXCLUDED_DIRS
from android_project import GradleSourceModule
from android_project import find_android_modules
from android_project import find_gradle_source_modules
from android_project import find_git_root as find_project_git_root
from android_project import is_android_module_gradle
from android_project import iter_files
from android_project import iter_proto_roots
from android_project import iter_source_roots
from android_project import iter_source_sets
from android_project import rel
from android_project import run_git
from android_project import safe_read_text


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

GRADLE_SCRIPT_FILE_NAMES = {"build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"}
GOOGLE_SERVICES_FILE_NAME = "google-services.json"
PROGUARD_RULE_SUFFIXES = {".pro"}


class RenameError(Exception):
    """Expected user-facing failure."""

    def __init__(self, message: str, code: str = "error", details: dict[str, object] | None = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}


@dataclass(frozen=True)
class FileChange:
    path: Path
    before: str
    after: str


@dataclass(frozen=True)
class DirMove:
    source: Path
    target: Path


@dataclass(frozen=True)
class FileCopy:
    source: Path
    target: Path
    content: str


@dataclass
class RenamePlan:
    project: Path
    git_root: Path
    old_package: str
    new_package: str
    modules: list[AndroidModule]
    source_modules: list[GradleSourceModule]
    file_changes: list[FileChange] = field(default_factory=list)
    dir_moves: list[DirMove] = field(default_factory=list)
    file_copies: list[FileCopy] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def find_git_root(project: Path) -> Path:
    return find_project_git_root(project, RenameError)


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


def collect_package_candidates(
    modules: list[AndroidModule],
    source_modules: list[GradleSourceModule] | list[AndroidModule] | None = None,
) -> dict[str, set[str]]:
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

    for module in source_modules or modules:
        for source_root in iter_source_roots(module.root):
            for source_file in iter_files(source_root, suffixes={".java", ".kt"}):
                package = package_from_source_path(source_file, source_root)
                if package:
                    candidates["source path"].add(package)
    return candidates


def serialize_package_candidates(candidates: dict[str, set[str]]) -> dict[str, list[str]]:
    return {source: sorted(values) for source, values in candidates.items()}


def summarize_values(values: list[str], limit: int = 8) -> str:
    if not values:
        return "none"
    shown = values[:limit]
    suffix = "" if len(values) <= limit else f" ... (+{len(values) - limit} more)"
    return ", ".join(shown) + suffix


def infer_package_suggestions(candidates: dict[str, set[str]]) -> list[str]:
    all_values = {
        value
        for values in candidates.values()
        for value in values
        if is_valid_package_name(value)
    }
    scored_values: list[tuple[int, int, int, str]] = []
    for source in ("namespace", "applicationId", "manifest package", "source path"):
        values = (value for value in candidates[source] if is_valid_package_name(value))
        for value in values:
            child_count = sum(1 for candidate in all_values if is_same_or_child_package(candidate, value))
            scored_values.append((-child_count, value.count("."), len(value), value))
    return [value for *_, value in sorted(set(scored_values))[:5]]


def package_inference_details(candidates: dict[str, set[str]]) -> dict[str, object]:
    return {
        "package_candidates": serialize_package_candidates(candidates),
        "suggested_old_packages": infer_package_suggestions(candidates),
    }


def format_package_inference_diagnostic(details: dict[str, object]) -> str:
    raw_candidates = details.get("package_candidates", {})
    candidates = raw_candidates if isinstance(raw_candidates, dict) else {}
    lines = ["Package candidates found:"]
    for source in ("namespace", "applicationId", "manifest package", "source path"):
        values = candidates.get(source, [])
        values = values if isinstance(values, list) else []
        lines.append(f"  - {source}: {len(values)} ({summarize_values([str(value) for value in values])})")

    suggestions = details.get("suggested_old_packages", [])
    if isinstance(suggestions, list) and suggestions:
        lines.append(f"Pass --old-package explicitly. Example: --old-package {suggestions[0]}")
    else:
        lines.append("Pass --old-package explicitly.")
    return "\n".join(lines)


def choose_old_package(candidates: dict[str, set[str]]) -> str:
    for source in ("namespace", "applicationId", "manifest package", "source path"):
        values = {value for value in candidates[source] if is_valid_package_name(value)}
        if len(values) == 1:
            return next(iter(values))
        if len(values) > 1:
            prefix_candidate = choose_prefix_candidate(values)
            if prefix_candidate:
                return prefix_candidate
    raise RenameError(
        "Unable to infer old package name.",
        code="package_inference_failed",
        details=package_inference_details(candidates),
    )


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


def replace_proto_package_refs(text: str, old: str, new: str) -> str:
    text = replace_qualified_package_refs(text, old, new)
    return text.replace(old.replace(".", "/"), new.replace(".", "/"))


def replace_google_services_package_refs(text: str, old: str, new: str) -> str:
    pattern = (
        rf'("package_name"\s*:\s*"){re.escape(old)}'
        rf'((?:\.[A-Za-z_][A-Za-z0-9_]*)*)(")'
    )
    return re.sub(pattern, rf"\g<1>{new}\2\3", text)


def replace_proguard_package_refs(text: str, old: str, new: str) -> str:
    return replace_qualified_package_refs(text, old, new)


def replace_qualified_package_refs(text: str, old: str, new: str) -> str:
    return re.sub(rf"(?<![A-Za-z0-9_]){re.escape(old)}(?=\.|[^A-Za-z0-9_]|$)", new, text)


def build_file_changes(
    project: Path,
    modules: list[AndroidModule],
    source_modules: list[GradleSourceModule],
    old: str,
    new: str,
) -> tuple[list[FileChange], list[str]]:
    changes: list[FileChange] = []
    changed_paths: set[Path] = set()
    skipped: list[str] = []
    android_gradle_files = {module.gradle_file for module in modules}

    for gradle_file in iter_files(project, names=GRADLE_SCRIPT_FILE_NAMES):
        gradle_text = safe_read_text(gradle_file)
        if gradle_text is None:
            skipped.append(f"Skipped non-UTF-8 Gradle script: {gradle_file}")
            continue
        after = gradle_text
        if gradle_file in android_gradle_files:
            after = replace_gradle_package(after, old, new)
        after = replace_qualified_package_refs(after, old, new)
        if after != gradle_text:
            changes.append(FileChange(gradle_file, gradle_text, after))
            changed_paths.add(gradle_file)

    for google_services_file in iter_files(project, names={GOOGLE_SERVICES_FILE_NAME}):
        text = safe_read_text(google_services_file)
        if text is None:
            skipped.append(f"Skipped non-UTF-8 google-services.json: {google_services_file}")
            continue
        after = replace_google_services_package_refs(text, old, new)
        if after != text:
            changes.append(FileChange(google_services_file, text, after))
            changed_paths.add(google_services_file)

    for rules_file in iter_files(project, suffixes=PROGUARD_RULE_SUFFIXES):
        text = safe_read_text(rules_file)
        if text is None:
            skipped.append(f"Skipped non-UTF-8 ProGuard/R8 rules file: {rules_file}")
            continue
        after = replace_proguard_package_refs(text, old, new)
        if after != text:
            changes.append(FileChange(rules_file, text, after))
            changed_paths.add(rules_file)

    for module in modules:
        for source_set in iter_source_sets(module.root):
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

    for module in source_modules:
        for source_root in iter_source_roots(module.root):
            for source_file in iter_files(source_root, suffixes={".java", ".kt"}):
                text = safe_read_text(source_file)
                if text is None:
                    skipped.append(f"Skipped non-UTF-8 source file: {source_file}")
                    continue
                after = replace_source_package_refs(text, old, new)
                if after != text:
                    if source_file in changed_paths:
                        continue
                    changes.append(FileChange(source_file, text, after))
                    changed_paths.add(source_file)
        for proto_root in iter_proto_roots(module.root):
            for proto_file in iter_files(proto_root, suffixes={".proto"}):
                text = safe_read_text(proto_file)
                if text is None:
                    skipped.append(f"Skipped non-UTF-8 proto file: {proto_file}")
                    continue
                after = replace_proto_package_refs(text, old, new)
                if after != text:
                    changes.append(FileChange(proto_file, text, after))
                    changed_paths.add(proto_file)
    return changes, skipped


def collect_room_schema_copies(project: Path, old: str, new: str) -> tuple[list[FileCopy], list[str]]:
    copies: list[FileCopy] = []
    skipped: list[str] = []
    for schemas_root in find_schema_roots(project):
        for schema_dir in schemas_root.iterdir():
            if not schema_dir.is_dir() or not schema_dir.name.startswith(f"{old}."):
                continue
            target_dir = schemas_root / schema_dir.name.replace(old, new, 1)
            for schema_file in sorted(schema_dir.glob("*.json"), key=lambda path: str(path)):
                target_file = target_dir / schema_file.name
                if target_file.exists():
                    continue
                text = safe_read_text(schema_file)
                if text is None:
                    skipped.append(f"Skipped non-UTF-8 Room schema: {schema_file}")
                    continue
                copies.append(FileCopy(schema_file, target_file, replace_qualified_package_refs(text, old, new)))
    return copies, skipped


def find_schema_roots(project: Path) -> list[Path]:
    roots: list[Path] = []
    for current_root, dirs, _ in os.walk(project):
        dirs[:] = [directory for directory in dirs if directory not in EXCLUDED_DIRS]
        path = Path(current_root)
        if path.name == "schemas":
            roots.append(path)
    return sorted(roots, key=lambda path: str(path))


def collect_dir_moves(modules: list[GradleSourceModule] | list[AndroidModule], old: str, new: str) -> list[DirMove]:
    moves: list[DirMove] = []
    old_parts = old.split(".")
    new_parts = new.split(".")
    for module in modules:
        for source_root in iter_source_roots(module.root):
            source = source_root.joinpath(*old_parts)
            if source.is_dir():
                moves.append(DirMove(source, source_root.joinpath(*new_parts)))
        for proto_root in iter_proto_roots(module.root):
            source = proto_root.joinpath(*old_parts)
            if source.is_dir():
                moves.append(DirMove(source, proto_root.joinpath(*new_parts)))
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
    source_modules = find_gradle_source_modules(project)

    candidates = collect_package_candidates(modules, source_modules)
    if old_package is None:
        old_package = choose_old_package(candidates)
    validate_package_name(old_package, "Old package")
    if old_package == new_package:
        raise RenameError("Old package and new package are the same.")

    file_changes, skipped = build_file_changes(project, modules, source_modules, old_package, new_package)
    file_copies, copy_skipped = collect_room_schema_copies(project, old_package, new_package)
    skipped.extend(copy_skipped)
    dir_moves = collect_dir_moves(source_modules, old_package, new_package)
    validate_move_conflicts(dir_moves)
    return RenamePlan(project, git_root, old_package, new_package, modules, source_modules, file_changes, dir_moves, file_copies, skipped)


def apply_plan(plan: RenamePlan) -> None:
    for change in plan.file_changes:
        change.path.write_text(change.after, encoding="utf-8", newline="")
    for copy in plan.file_copies:
        if copy.target.exists():
            continue
        copy.target.parent.mkdir(parents=True, exist_ok=True)
        copy.target.write_text(copy.content, encoding="utf-8", newline="")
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

    print(f"\nGradle source modules: {len(plan.source_modules)}")
    for module in plan.source_modules:
        print(f"  - {rel(module.root, plan.project)}")

    print(f"\nFiles to modify: {len(plan.file_changes)}")
    for change in plan.file_changes:
        print(f"  - {rel(change.path, plan.project)}")

    print(f"\nSource directories to move: {len(plan.dir_moves)}")
    for move in plan.dir_moves:
        print(f"  - {rel(move.source, plan.project)} -> {rel(move.target, plan.project)}")

    print(f"\nFiles to copy: {len(plan.file_copies)}")
    for copy in plan.file_copies:
        print(f"  - {rel(copy.source, plan.project)} -> {rel(copy.target, plan.project)}")

    if plan.skipped:
        print(f"\nSkipped: {len(plan.skipped)}")
        for item in plan.skipped:
            print(f"  - {item}")

    if not apply:
        print("\nNo files were changed. Re-run with --apply to execute this plan.")


def plan_to_json(plan: RenamePlan, apply: bool) -> dict[str, object]:
    return {
        "status": "success",
        "mode": "apply" if apply else "dry-run",
        "project": str(plan.project),
        "git_root": str(plan.git_root),
        "old_package": plan.old_package,
        "new_package": plan.new_package,
        "modules": [rel(module.root, plan.project) for module in plan.modules],
        "source_modules": [rel(module.root, plan.project) for module in plan.source_modules],
        "files_to_modify": [rel(change.path, plan.project) for change in plan.file_changes],
        "dir_moves": [
            {
                "source": rel(move.source, plan.project),
                "target": rel(move.target, plan.project),
            }
            for move in plan.dir_moves
        ],
        "files_to_copy": [
            {
                "source": rel(copy.source, plan.project),
                "target": rel(copy.target, plan.project),
            }
            for copy in plan.file_copies
        ],
        "skipped": plan.skipped,
    }


def error_to_json(error: RenameError) -> dict[str, object]:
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


def print_error(error: RenameError) -> None:
    print(f"Error: {error.message}", file=sys.stderr)
    if error.code == "package_inference_failed":
        print(format_package_inference_diagnostic(error.details), file=sys.stderr)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Safely rename package names in Gradle Android projects.")
    parser.add_argument("--project", required=True, help="Path to the Android project root.")
    parser.add_argument("--old-package", help="Old package name. If omitted, the tool tries to infer it.")
    parser.add_argument("--new-package", required=True, help="New package name.")
    parser.add_argument("--apply", action="store_true", help="Actually modify files. Without this, only prints a dry-run report.")
    parser.add_argument("--json", action="store_true", help="Print a machine-readable JSON report.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    try:
        plan = build_plan(Path(args.project), args.old_package, args.new_package)
        if args.apply:
            ensure_clean_worktree(plan.git_root)
            apply_plan(plan)
        if args.json:
            print_json(plan_to_json(plan, args.apply))
        else:
            print_report(plan, args.apply)
        return 0
    except RenameError as exc:
        if args.json:
            print_json(error_to_json(exc))
        else:
            print_error(exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
