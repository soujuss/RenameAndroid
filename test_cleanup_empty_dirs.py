import contextlib
import io
import json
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

        _, modules, source_roots, empty_dirs, _ = tool.build_cleanup_plan(root)

        self.assertEqual([root / "app"], modules)
        self.assertIn(root / "app" / "src" / "main" / "java", source_roots)
        self.assertIn(empty, empty_dirs)

    def test_main_json_dry_run_success(self):
        root = self.create_project()
        empty = root / "app" / "src" / "main" / "java" / "com" / "example" / "one"
        empty.mkdir(parents=True)

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = tool.main(["--project", str(root), "--json"])

        payload = json.loads(stdout.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(payload["status"], "success")
        self.assertEqual(payload["mode"], "dry-run")
        self.assertEqual(payload["modules"], ["app"])
        self.assertEqual(payload["source_roots"], [str(Path("app") / "src" / "main" / "java")])
        self.assertIn(str(Path("app") / "src" / "main" / "java" / "com" / "example" / "one"), payload["empty_dirs"])

    def test_keeps_directory_with_file(self):
        root = self.create_project()
        package = root / "app" / "src" / "main" / "java" / "com" / "example" / "one"
        package.mkdir(parents=True)
        (package / "Main.kt").write_text("package com.example.one\n", encoding="utf-8")

        _, _, _, empty_dirs, _ = tool.build_cleanup_plan(root)

        self.assertNotIn(package, empty_dirs)

    def test_keeps_directory_with_gitkeep(self):
        root = self.create_project()
        package = root / "app" / "src" / "main" / "kotlin" / "com" / "example" / "one"
        package.mkdir(parents=True)
        (package / ".gitkeep").write_text("", encoding="utf-8")

        _, _, _, empty_dirs, _ = tool.build_cleanup_plan(root)

        self.assertNotIn(package, empty_dirs)

    def test_backup_files_block_cleanup_by_default(self):
        root = self.create_project()
        package = root / "app" / "src" / "main" / "java" / "com" / "example" / "old"
        package.mkdir(parents=True)
        backup = package / "OldActivity.kt~"
        backup.write_text("package com.example.old\n", encoding="utf-8")

        _, _, _, empty_dirs, backup_files = tool.build_cleanup_plan(root)

        self.assertNotIn(package, empty_dirs)
        self.assertEqual([], backup_files)

    def test_delete_backup_files_allows_cleanup_of_backup_only_tree(self):
        root = self.create_project()
        source_root = root / "app" / "src" / "main" / "java"
        package = source_root / "com" / "example" / "old"
        package.mkdir(parents=True)
        backup = package / "OldActivity.kt~"
        backup.write_text("package com.example.old\n", encoding="utf-8")

        _, _, source_roots, empty_dirs, backup_files = tool.build_cleanup_plan(root, delete_backup_files=True)
        deleted = tool.apply_cleanup(empty_dirs, source_roots, backup_files)

        self.assertIn(package, empty_dirs)
        self.assertEqual([backup], backup_files)
        self.assertFalse(backup.exists())
        self.assertFalse(package.exists())
        self.assertTrue(source_root.exists())
        self.assertNotIn(source_root, deleted)

    def test_delete_backup_files_keeps_directory_with_real_file(self):
        root = self.create_project()
        package = root / "app" / "src" / "main" / "java" / "com" / "example" / "old"
        package.mkdir(parents=True)
        backup = package / "OldActivity.kt~"
        source = package / "OldActivity.kt"
        backup.write_text("package com.example.old\n", encoding="utf-8")
        source.write_text("package com.example.old\n", encoding="utf-8")

        _, _, _, empty_dirs, backup_files = tool.build_cleanup_plan(root, delete_backup_files=True)

        self.assertNotIn(package, empty_dirs)
        self.assertEqual([], backup_files)

    def test_does_not_cross_source_root(self):
        root = self.create_project()
        source_root = root / "app" / "src" / "main" / "java"
        empty = source_root / "com"
        empty.mkdir(parents=True)

        _, _, source_roots, empty_dirs, _ = tool.build_cleanup_plan(root)
        deleted = tool.apply_cleanup(empty_dirs, source_roots)

        self.assertFalse(empty.exists())
        self.assertTrue(source_root.exists())
        self.assertNotIn(source_root, deleted)

    def test_finds_source_roots_across_source_sets(self):
        root = self.create_project()
        expected_roots = {
            root / "app" / "src" / "main" / "java",
            root / "app" / "src" / "main" / "kotlin",
            root / "app" / "src" / "debug" / "java",
            root / "app" / "src" / "debug" / "kotlin",
            root / "app" / "src" / "androidTest" / "java",
            root / "app" / "src" / "androidTest" / "kotlin",
        }
        for source_root in expected_roots:
            (source_root / "com" / "example" / "empty").mkdir(parents=True)

        _, _, source_roots, empty_dirs, _ = tool.build_cleanup_plan(root)

        self.assertEqual(expected_roots, set(source_roots))
        self.assertTrue({source_root / "com" / "example" / "empty" for source_root in expected_roots}.issubset(empty_dirs))

    def test_finds_source_roots_in_non_android_gradle_modules(self):
        root = self.create_project()
        build_logic = root / "build-logic" / "convention"
        source_root = build_logic / "src" / "main" / "kotlin"
        empty = source_root / "com" / "example" / "buildlogic"
        empty.mkdir(parents=True)
        (build_logic / "build.gradle.kts").write_text('plugins { kotlin("jvm") }\n', encoding="utf-8")

        _, modules, source_roots, empty_dirs, _ = tool.build_cleanup_plan(root)

        self.assertIn(build_logic, modules)
        self.assertIn(source_root, source_roots)
        self.assertIn(empty, empty_dirs)

    def test_cleanup_does_not_cross_each_source_root(self):
        root = self.create_project()
        source_roots = [
            root / "app" / "src" / "main" / "java",
            root / "app" / "src" / "debug" / "kotlin",
            root / "app" / "src" / "androidTest" / "java",
        ]
        empty_dirs = []
        for source_root in source_roots:
            empty = source_root / "com"
            empty.mkdir(parents=True)
            empty_dirs.append(empty)

        _, _, found_source_roots, collected_empty_dirs, _ = tool.build_cleanup_plan(root)
        deleted = tool.apply_cleanup(collected_empty_dirs, found_source_roots)

        for source_root, empty in zip(source_roots, empty_dirs):
            self.assertIn(source_root, found_source_roots)
            self.assertFalse(empty.exists())
            self.assertTrue(source_root.exists())
            self.assertNotIn(source_root, deleted)

    def test_dry_run_does_not_modify_disk(self):
        root = self.create_project()
        empty = root / "app" / "src" / "main" / "java" / "com" / "example" / "one"
        empty.mkdir(parents=True)

        _, _, _, empty_dirs, _ = tool.build_cleanup_plan(root)

        self.assertIn(empty, empty_dirs)
        self.assertTrue(empty.exists())

    def test_apply_deletes_empty_directory(self):
        root = self.create_project()
        empty = root / "app" / "src" / "main" / "java" / "com" / "example" / "one"
        empty.mkdir(parents=True)

        _, _, source_roots, empty_dirs, _ = tool.build_cleanup_plan(root)
        tool.apply_cleanup(empty_dirs, source_roots)

        self.assertFalse(empty.exists())
        self.assertTrue((root / "app" / "src" / "main" / "java").exists())


if __name__ == "__main__":
    unittest.main()
