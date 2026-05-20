import subprocess
import tempfile
import unittest
from pathlib import Path

import cleanup_empty_dirs as tool


class CleanupEmptyDirsTests(unittest.TestCase):
    def create_project(self) -> Path:
        root = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init"], cwd=root, check=True, stdout=subprocess.PIPE)
        app = root / "app"
        app.mkdir()
        (app / "build.gradle.kts").write_text(
            'plugins { id("com.android.application") }\n\nandroid { namespace = "com.example.app" }\n',
            encoding="utf-8",
        )
        return root

    def test_collects_empty_package_directory(self):
        root = self.create_project()
        empty = root / "app" / "src" / "main" / "java" / "com" / "example" / "one"
        empty.mkdir(parents=True)

        _, modules, source_roots, empty_dirs = tool.build_cleanup_plan(root)

        self.assertEqual([root / "app"], modules)
        self.assertIn(root / "app" / "src" / "main" / "java", source_roots)
        self.assertIn(empty, empty_dirs)

    def test_keeps_directory_with_file(self):
        root = self.create_project()
        package = root / "app" / "src" / "main" / "java" / "com" / "example" / "one"
        package.mkdir(parents=True)
        (package / "Main.kt").write_text("package com.example.one\n", encoding="utf-8")

        _, _, _, empty_dirs = tool.build_cleanup_plan(root)

        self.assertNotIn(package, empty_dirs)

    def test_keeps_directory_with_gitkeep(self):
        root = self.create_project()
        package = root / "app" / "src" / "main" / "kotlin" / "com" / "example" / "one"
        package.mkdir(parents=True)
        (package / ".gitkeep").write_text("", encoding="utf-8")

        _, _, _, empty_dirs = tool.build_cleanup_plan(root)

        self.assertNotIn(package, empty_dirs)

    def test_does_not_cross_source_root(self):
        root = self.create_project()
        source_root = root / "app" / "src" / "main" / "java"
        empty = source_root / "com"
        empty.mkdir(parents=True)

        _, _, source_roots, empty_dirs = tool.build_cleanup_plan(root)
        deleted = tool.apply_cleanup(empty_dirs, source_roots)

        self.assertFalse(empty.exists())
        self.assertTrue(source_root.exists())
        self.assertNotIn(source_root, deleted)

    def test_dry_run_does_not_modify_disk(self):
        root = self.create_project()
        empty = root / "app" / "src" / "main" / "java" / "com" / "example" / "one"
        empty.mkdir(parents=True)

        _, _, _, empty_dirs = tool.build_cleanup_plan(root)

        self.assertIn(empty, empty_dirs)
        self.assertTrue(empty.exists())

    def test_apply_deletes_empty_directory(self):
        root = self.create_project()
        empty = root / "app" / "src" / "main" / "java" / "com" / "example" / "one"
        empty.mkdir(parents=True)

        _, _, source_roots, empty_dirs = tool.build_cleanup_plan(root)
        tool.apply_cleanup(empty_dirs, source_roots)

        self.assertFalse(empty.exists())
        self.assertTrue((root / "app" / "src" / "main" / "java").exists())


if __name__ == "__main__":
    unittest.main()
