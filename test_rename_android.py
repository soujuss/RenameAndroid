import subprocess
import tempfile
import unittest
from pathlib import Path

import rename_android as tool


class RenameAndroidTests(unittest.TestCase):
    def test_package_validation(self):
        self.assertTrue(tool.is_valid_package_name("com.example.app"))
        self.assertTrue(tool.is_valid_package_name("a_b.example2.app"))
        self.assertFalse(tool.is_valid_package_name("com"))
        self.assertFalse(tool.is_valid_package_name("com.2example.app"))
        self.assertFalse(tool.is_valid_package_name("com.example-app.main"))
        self.assertFalse(tool.is_valid_package_name("com.class.app"))
        self.assertFalse(tool.is_valid_package_name("com..app"))

    def test_gradle_replacement_groovy_and_kotlin(self):
        text = """
android {
    namespace 'com.old.app'
    defaultConfig {
        applicationId = "com.old.app"
    }
}
"""
        after = tool.replace_gradle_package(text, "com.old.app", "com.new.app")
        self.assertIn("namespace 'com.new.app'", after)
        self.assertIn('applicationId = "com.new.app"', after)

    def test_gradle_replacement_updates_child_namespace_prefix(self):
        text = """
android {
    namespace = "com.old.app.core.ui"
    defaultConfig {
        applicationId = "com.old.app"
    }
}
"""
        after = tool.replace_gradle_package(text, "com.old.app", "com.renamed.app")
        self.assertIn('namespace = "com.renamed.app.core.ui"', after)
        self.assertIn('applicationId = "com.renamed.app"', after)

    def test_detects_version_catalog_android_plugin_alias(self):
        text = """
plugins {
    alias(libs.plugins.android.application)
}

android {
    namespace = "com.old.app"
}
"""
        self.assertTrue(tool.is_android_module_gradle(text))
        self.assertFalse(tool.is_android_module_gradle("plugins { alias(libs.plugins.android.application) apply false }"))

    def test_manifest_replacement(self):
        text = '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.old.app"><application android:name="com.old.app.App"/></manifest>'
        after = tool.replace_manifest_package(text, "com.old.app", "com.new.app")
        self.assertIn('package="com.new.app"', after)
        self.assertIn('android:name="com.new.app.App"', after)

    def test_resource_xml_custom_view_replacement(self):
        text = """
<LinearLayout xmlns:android="http://schemas.android.com/apk/res/android">
    <com.old.app.core.ui.widget.AppToolbar
        android:id="@+id/toolbar" />
    <fragment
        android:name="com.old.app.feature.home.ui.HomeFragment" />
</LinearLayout>
"""
        after = tool.replace_resource_xml_package_refs(text, "com.old.app", "com.renamed.app")
        self.assertIn("<com.renamed.app.core.ui.widget.AppToolbar", after)
        self.assertIn('android:name="com.renamed.app.feature.home.ui.HomeFragment"', after)

    def test_source_replacement(self):
        text = """
package com.old.app

import com.old.app.Feature
import com.old.app.sub.Other

val name = "com.old.app.Feature"
"""
        after = tool.replace_source_package_refs(text, "com.old.app", "com.new.app")
        self.assertIn("package com.new.app", after)
        self.assertIn("import com.new.app.Feature", after)
        self.assertIn('"com.new.app.Feature"', after)

    def test_source_move_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            module = root / "app"
            old_dir = module / "src" / "main" / "java" / "com" / "old" / "app"
            old_dir.mkdir(parents=True)
            (old_dir / "MainActivity.kt").write_text("package com.old.app\n", encoding="utf-8")
            modules = [tool.AndroidModule(module, module / "build.gradle", "")]

            moves = tool.collect_dir_moves(modules, "com.old.app", "com.new.app")

            self.assertEqual(len(moves), 1)
            self.assertEqual(moves[0].source, old_dir)
            self.assertEqual(moves[0].target, module / "src" / "main" / "java" / "com" / "new" / "app")

    def test_build_plan_single_kotlin_app(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, stdout=subprocess.PIPE)
            app = root / "app"
            source = app / "src" / "main" / "kotlin" / "com" / "old" / "app"
            source.mkdir(parents=True)
            (app / "build.gradle.kts").write_text(
                'plugins { id("com.android.application") }\n\nandroid { namespace = "com.old.app" }\n',
                encoding="utf-8",
            )
            manifest = app / "src" / "main" / "AndroidManifest.xml"
            manifest.write_text('<manifest package="com.old.app"/>', encoding="utf-8")
            layout = app / "src" / "main" / "res" / "layout"
            layout.mkdir(parents=True)
            (layout / "activity_main.xml").write_text(
                "<com.old.app.app.core.ui.widget.AppToolbar />",
                encoding="utf-8",
            )
            (source / "MainActivity.kt").write_text("package com.old.app\n", encoding="utf-8")

            plan = tool.build_plan(root, None, "com.renamed.app")

            self.assertEqual(plan.old_package, "com.old.app")
            self.assertEqual(len(plan.modules), 1)
            self.assertEqual(len(plan.dir_moves), 1)
            self.assertEqual(
                {p.path.name for p in plan.file_changes},
                {"build.gradle.kts", "AndroidManifest.xml", "activity_main.xml", "MainActivity.kt"},
            )

    def test_ambiguous_old_package_stops(self):
        modules = [
            tool.AndroidModule(Path("app"), Path("app/build.gradle"), "android { namespace 'com.one.app'\n namespace 'com.two.app' }")
        ]
        candidates = tool.collect_package_candidates(modules)
        with self.assertRaises(tool.RenameError):
            tool.choose_old_package(candidates)

    def test_infers_shared_root_from_multi_module_namespaces(self):
        candidates = {
            "namespace": {
                "com.sword.atlas",
                "com.sword.atlas.core.common",
                "com.sword.atlas.core.network",
                "com.sword.atlas.feature.template",
            },
            "applicationId": set(),
            "manifest package": set(),
            "source path": set(),
        }
        self.assertEqual(tool.choose_old_package(candidates), "com.sword.atlas")


if __name__ == "__main__":
    unittest.main()
