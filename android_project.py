"""Shared Android Gradle project helpers."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, TypeVar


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
SOURCE_LANGUAGES = ("java", "kotlin")
PROTO_LANGUAGE = "proto"

ErrorT = TypeVar("ErrorT", bound=Exception)


@dataclass(frozen=True)
class AndroidModule:
    root: Path
    gradle_file: Path
    plugin_text: str


@dataclass(frozen=True)
class GradleSourceModule:
    root: Path
    gradle_file: Path


def run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def find_git_root(project: Path, error_type: type[ErrorT]) -> Path:
    result = run_git(["rev-parse", "--show-toplevel"], project)
    if result.returncode != 0:
        raise error_type("Target project must be inside a Git repository.")
    return Path(result.stdout.strip()).resolve()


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


def is_android_module_gradle(text: str) -> bool:
    has_android_block = re.search(r"\bandroid\s*\{", text) is not None
    has_direct_android_plugin = re.search(r"com\.android\.(application|library|test|dynamic-feature)", text) is not None
    has_android_plugin_alias = re.search(r"\balias\s*\([^)]*\bandroid[.\w-]*(application|library|test|dynamic[-.]?feature)?[^)]*\)", text) is not None
    has_android_identity = re.search(r"\b(namespace|applicationId)\s*(=|\s+)", text) is not None
    return has_android_block and (has_direct_android_plugin or has_android_plugin_alias or has_android_identity)


def find_android_modules(project: Path) -> list[AndroidModule]:
    modules: list[AndroidModule] = []
    for gradle_file in iter_files(project, names=GRADLE_FILE_NAMES):
        text = safe_read_text(gradle_file)
        if text is not None and is_android_module_gradle(text):
            modules.append(AndroidModule(gradle_file.parent, gradle_file, text))
    return sorted(modules, key=lambda module: str(module.root))


def find_android_module_roots(project: Path) -> list[Path]:
    return [module.root for module in find_android_modules(project)]


def find_gradle_source_modules(project: Path) -> list[GradleSourceModule]:
    modules: list[GradleSourceModule] = []
    for gradle_file in iter_files(project, names=GRADLE_FILE_NAMES):
        module_root = gradle_file.parent
        if any(iter_source_roots(module_root)) or any(iter_proto_roots(module_root)):
            modules.append(GradleSourceModule(module_root, gradle_file))
    return sorted(modules, key=lambda module: str(module.root))


def iter_source_sets(module_root: Path) -> Iterable[Path]:
    src_root = module_root / "src"
    if not src_root.is_dir():
        return
    for source_set in sorted(src_root.iterdir(), key=lambda path: str(path)):
        if source_set.is_dir():
            yield source_set


def iter_source_roots(module_root: Path) -> Iterable[Path]:
    for source_set in iter_source_sets(module_root):
        for language in SOURCE_LANGUAGES:
            source_root = source_set / language
            if source_root.is_dir():
                yield source_root


def iter_proto_roots(module_root: Path) -> Iterable[Path]:
    for source_set in iter_source_sets(module_root):
        proto_root = source_set / PROTO_LANGUAGE
        if proto_root.is_dir():
            yield proto_root


def rel(path: Path, base: Path) -> str:
    try:
        return str(path.relative_to(base))
    except ValueError:
        return str(path)
