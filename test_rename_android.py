import contextlib
import io
import json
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

    def test_gradle_replacement_updates_script_imports_and_strings(self):
        text = """
import com.old.app.NiaBuildType

plugins { id("com.android.application") }

group = "com.old.app.buildlogic"

android {
    namespace = "com.old.app"
}
"""
        after = tool.replace_qualified_package_refs(
            tool.replace_gradle_package(text, "com.old.app", "com.renamed.app"),
            "com.old.app",
            "com.renamed.app",
        )

        self.assertIn("import com.renamed.app.NiaBuildType", after)
        self.assertIn('group = "com.renamed.app.buildlogic"', after)
        self.assertIn('namespace = "com.renamed.app"', after)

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

    def test_proto_replacement_updates_java_package_and_import_paths(self):
        text = """
syntax = "proto3";

import "com/old/app/data/theme_brand.proto";

option java_package = "com.old.app.core.datastore";
"""
        after = tool.replace_proto_package_refs(text, "com.old.app", "com.renamed.app")

        self.assertIn('import "com/renamed/app/data/theme_brand.proto";', after)
        self.assertIn('option java_package = "com.renamed.app.core.datastore";', after)

    def test_google_services_replacement_updates_android_client_package_names(self):
        text = """
{
  "client": [
    {
      "client_info": {
        "android_client_info": {
          "package_name": "com.old.app"
        }
      }
    },
    {
      "client_info": {
        "android_client_info": {
          "package_name": "com.old.app.debug"
        }
      }
    },
    {
      "client_info": {
        "android_client_info": {
          "package_name": "com.other.app"
        }
      }
    }
  ],
  "other": "com.old.app"
}
"""
        after = tool.replace_google_services_package_refs(text, "com.old.app", "com.renamed.app")

        self.assertIn('"package_name": "com.renamed.app"', after)
        self.assertIn('"package_name": "com.renamed.app.debug"', after)
        self.assertIn('"package_name": "com.other.app"', after)
        self.assertIn('"other": "com.old.app"', after)

    def test_proguard_replacement_updates_old_package_refs_only(self):
        text = """
-keep class com.old.app.** { *; }
-if class com.old.app.feature.Home
-assumenosideeffects class com.old.app.BuildConfig {
    public static final boolean DEBUG return false;
}
-keep class com.old.application.** { *; }
-keep class com.google.protobuf.GeneratedMessageLite* { *; }
"""
        after = tool.replace_proguard_package_refs(text, "com.old.app", "com.renamed.app")

        self.assertIn("-keep class com.renamed.app.**", after)
        self.assertIn("-if class com.renamed.app.feature.Home", after)
        self.assertIn("-assumenosideeffects class com.renamed.app.BuildConfig", after)
        self.assertIn("-keep class com.old.application.**", after)
        self.assertIn("-keep class com.google.protobuf.GeneratedMessageLite*", after)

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
                'import com.old.app.NiaBuildType\n\nplugins { id("com.android.application") }\n\nandroid { namespace = "com.old.app" }\n',
                encoding="utf-8",
            )
            (app / "google-services.json").write_text(
                '{"client":[{"client_info":{"android_client_info":{"package_name":"com.old.app.debug"}}}]}',
                encoding="utf-8",
            )
            (app / "proguard-rules.pro").write_text(
                "-keep class com.old.app.** { *; }\n-keep class com.google.protobuf.GeneratedMessageLite* { *; }\n",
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
                {
                    "build.gradle.kts",
                    "google-services.json",
                    "proguard-rules.pro",
                    "AndroidManifest.xml",
                    "activity_main.xml",
                    "MainActivity.kt",
                },
            )
            proguard_change = next(change for change in plan.file_changes if change.path.name == "proguard-rules.pro")
            self.assertIn("-keep class com.renamed.app.**", proguard_change.after)
            self.assertIn("-keep class com.google.protobuf.GeneratedMessageLite*", proguard_change.after)

    def test_main_json_dry_run_success(self):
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
            (source / "MainActivity.kt").write_text("package com.old.app\n", encoding="utf-8")

            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = tool.main(
                    [
                        "--project",
                        str(root),
                        "--new-package",
                        "com.renamed.app",
                        "--json",
                    ]
                )

            payload = json.loads(stdout.getvalue())
            self.assertEqual(code, 0)
            self.assertEqual(payload["status"], "success")
            self.assertEqual(payload["mode"], "dry-run")
            self.assertEqual(payload["old_package"], "com.old.app")
            self.assertEqual(payload["new_package"], "com.renamed.app")
            self.assertEqual(payload["modules"], ["app"])
            self.assertEqual(payload["source_modules"], ["app"])
            self.assertEqual(
                payload["files_to_modify"],
                [
                    str(Path("app") / "build.gradle.kts"),
                    str(Path("app") / "src" / "main" / "kotlin" / "com" / "old" / "app" / "MainActivity.kt"),
                ],
            )
            self.assertEqual(
                payload["dir_moves"],
                [
                    {
                        "source": str(Path("app") / "src" / "main" / "kotlin" / "com" / "old" / "app"),
                        "target": str(Path("app") / "src" / "main" / "kotlin" / "com" / "renamed" / "app"),
                    }
                ],
            )
            self.assertEqual(payload["skipped"], [])

    def test_build_plan_scans_multiple_source_sets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, stdout=subprocess.PIPE)
            app = root / "app"
            (app / "src" / "main" / "kotlin" / "com" / "old" / "app").mkdir(parents=True)
            (app / "src" / "debug" / "java" / "com" / "old" / "app").mkdir(parents=True)
            (app / "src" / "androidTest" / "kotlin" / "com" / "old" / "app").mkdir(parents=True)
            (app / "build.gradle.kts").write_text(
                'plugins { id("com.android.application") }\n\nandroid { namespace = "com.old.app" }\n',
                encoding="utf-8",
            )

            source_files = {
                "MainActivity.kt": app / "src" / "main" / "kotlin" / "com" / "old" / "app" / "MainActivity.kt",
                "DebugOnly.java": app / "src" / "debug" / "java" / "com" / "old" / "app" / "DebugOnly.java",
                "MainActivityTest.kt": app
                / "src"
                / "androidTest"
                / "kotlin"
                / "com"
                / "old"
                / "app"
                / "MainActivityTest.kt",
            }
            for path in source_files.values():
                path.write_text("package com.old.app\n", encoding="utf-8")

            manifests = {
                "main_manifest": app / "src" / "main" / "AndroidManifest.xml",
                "debug_manifest": app / "src" / "debug" / "AndroidManifest.xml",
                "android_test_manifest": app / "src" / "androidTest" / "AndroidManifest.xml",
            }
            for manifest in manifests.values():
                manifest.write_text('<manifest><application android:name="com.old.app.App"/></manifest>', encoding="utf-8")

            main_layout = app / "src" / "main" / "res" / "layout" / "activity_main.xml"
            debug_layout = app / "src" / "debug" / "res" / "layout" / "debug.xml"
            test_layout = app / "src" / "androidTest" / "res" / "layout" / "test.xml"
            for layout in (main_layout, debug_layout, test_layout):
                layout.parent.mkdir(parents=True)
                layout.write_text('<fragment android:name="com.old.app.feature.home.HomeFragment" />', encoding="utf-8")

            plan = tool.build_plan(root, None, "com.renamed.app")

            self.assertEqual(
                {(move.source.parent.parent.parent.name, move.source.parent.parent.parent.parent.name) for move in plan.dir_moves},
                {("kotlin", "main"), ("java", "debug"), ("kotlin", "androidTest")},
            )
            expected_changed_paths = {
                path.relative_to(root)
                for path in (
                    *source_files.values(),
                    *manifests.values(),
                    main_layout,
                    debug_layout,
                    test_layout,
                    app / "build.gradle.kts",
                )
            }
            self.assertEqual(
                expected_changed_paths,
                {change.path.relative_to(root) for change in plan.file_changes},
            )

    def test_build_plan_includes_non_android_gradle_source_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, stdout=subprocess.PIPE)
            app = root / "app"
            app_source = app / "src" / "main" / "kotlin" / "com" / "old" / "app"
            app_source.mkdir(parents=True)
            (app / "build.gradle.kts").write_text(
                'plugins { id("com.android.application") }\n\nandroid { namespace = "com.old.app" }\n',
                encoding="utf-8",
            )
            (app_source / "MainActivity.kt").write_text(
                "package com.old.app\n\nimport com.old.app.core.model.Topic\n",
                encoding="utf-8",
            )

            model = root / "core" / "model"
            model_source = model / "src" / "main" / "kotlin" / "com" / "old" / "app" / "core" / "model"
            model_source.mkdir(parents=True)
            (model / "build.gradle.kts").write_text(
                'plugins { kotlin("jvm") }\n',
                encoding="utf-8",
            )
            (model_source / "Topic.kt").write_text(
                "package com.old.app.core.model\n\nclass Topic\n",
                encoding="utf-8",
            )
            build_logic = root / "build-logic" / "convention"
            build_logic_source = build_logic / "src" / "main" / "kotlin" / "com" / "old" / "app"
            build_logic_source.mkdir(parents=True)
            (build_logic / "build.gradle.kts").write_text(
                'plugins { kotlin("jvm") }\n\ngroup = "com.old.app.buildlogic"\n',
                encoding="utf-8",
            )
            (build_logic_source / "NiaBuildType.kt").write_text(
                "package com.old.app\n\nenum class NiaBuildType\n",
                encoding="utf-8",
            )

            plan = tool.build_plan(root, "com.old.app", "com.renamed.app")

            self.assertEqual([module.root for module in plan.modules], [app])
            self.assertEqual({module.root for module in plan.source_modules}, {app, build_logic, model})
            self.assertEqual(
                {change.path.relative_to(root) for change in plan.file_changes},
                {
                    Path("app") / "build.gradle.kts",
                    Path("build-logic") / "convention" / "build.gradle.kts",
                    Path("build-logic") / "convention" / "src" / "main" / "kotlin" / "com" / "old" / "app" / "NiaBuildType.kt",
                    Path("app") / "src" / "main" / "kotlin" / "com" / "old" / "app" / "MainActivity.kt",
                    Path("core") / "model" / "src" / "main" / "kotlin" / "com" / "old" / "app" / "core" / "model" / "Topic.kt",
                },
            )
            self.assertEqual(
                {(move.source.relative_to(root), move.target.relative_to(root)) for move in plan.dir_moves},
                {
                    (
                        Path("app") / "src" / "main" / "kotlin" / "com" / "old" / "app",
                        Path("app") / "src" / "main" / "kotlin" / "com" / "renamed" / "app",
                    ),
                    (
                        Path("build-logic") / "convention" / "src" / "main" / "kotlin" / "com" / "old" / "app",
                        Path("build-logic") / "convention" / "src" / "main" / "kotlin" / "com" / "renamed" / "app",
                    ),
                    (
                        Path("core") / "model" / "src" / "main" / "kotlin" / "com" / "old" / "app",
                        Path("core") / "model" / "src" / "main" / "kotlin" / "com" / "renamed" / "app",
                    ),
                },
            )

    def test_build_plan_copies_room_schema_files_to_new_database_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, stdout=subprocess.PIPE)
            database = root / "core" / "database"
            source = database / "src" / "main" / "kotlin" / "com" / "old" / "app" / "core" / "database"
            source.mkdir(parents=True)
            (database / "build.gradle.kts").write_text(
                'plugins { id("com.android.library") }\n\nandroid { namespace = "com.old.app.core.database" }\n',
                encoding="utf-8",
            )
            (source / "NiaDatabase.kt").write_text(
                "package com.old.app.core.database\n\nclass NiaDatabase\n",
                encoding="utf-8",
            )
            old_schema = database / "schemas" / "com.old.app.core.database.NiaDatabase"
            new_schema = database / "schemas" / "com.renamed.app.core.database.NiaDatabase"
            old_schema.mkdir(parents=True)
            new_schema.mkdir(parents=True)
            (old_schema / "1.json").write_text('{"identity":"com.old.app.core.database.NiaDatabase"}', encoding="utf-8")
            (old_schema / "2.json").write_text('{"identity":"com.old.app.core.database.NiaDatabase"}', encoding="utf-8")
            (new_schema / "2.json").write_text('{"identity":"already generated"}', encoding="utf-8")

            plan = tool.build_plan(root, "com.old.app", "com.renamed.app")

            self.assertEqual(
                [(copy.source.relative_to(root), copy.target.relative_to(root), copy.content) for copy in plan.file_copies],
                [
                    (
                        Path("core") / "database" / "schemas" / "com.old.app.core.database.NiaDatabase" / "1.json",
                        Path("core") / "database" / "schemas" / "com.renamed.app.core.database.NiaDatabase" / "1.json",
                        '{"identity":"com.renamed.app.core.database.NiaDatabase"}',
                    )
                ],
            )

    def test_build_plan_includes_proto_only_gradle_source_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, stdout=subprocess.PIPE)
            app = root / "app"
            app_source = app / "src" / "main" / "kotlin" / "com" / "old" / "app"
            app_source.mkdir(parents=True)
            (app / "build.gradle.kts").write_text(
                'plugins { id("com.android.application") }\n\nandroid { namespace = "com.old.app" }\n',
                encoding="utf-8",
            )
            (app_source / "MainActivity.kt").write_text("package com.old.app\n", encoding="utf-8")

            proto_module = root / "core" / "datastore-proto"
            proto_root = proto_module / "src" / "main" / "proto"
            proto_dir = proto_root / "com" / "old" / "app" / "data"
            proto_dir.mkdir(parents=True)
            (proto_module / "build.gradle.kts").write_text('plugins { id("com.google.protobuf") }\n', encoding="utf-8")
            (proto_dir / "user_preferences.proto").write_text(
                'import "com/old/app/data/theme_brand.proto";\noption java_package = "com.old.app.core.datastore";\n',
                encoding="utf-8",
            )

            plan = tool.build_plan(root, "com.old.app", "com.renamed.app")

            self.assertIn(proto_module, {module.root for module in plan.source_modules})
            self.assertIn(proto_dir / "user_preferences.proto", {change.path for change in plan.file_changes})
            self.assertIn(
                (proto_root / "com" / "old" / "app", proto_root / "com" / "renamed" / "app"),
                {(move.source, move.target) for move in plan.dir_moves},
            )

    def test_manifest_replaces_common_android_class_references(self):
        text = """
<manifest package="com.old.app">
    <application android:name="com.old.app.App">
        <provider
            android:name="com.old.app.data.AppProvider"
            android:authorities="com.old.app.provider" />
    </application>
</manifest>
"""
        after = tool.replace_manifest_package(text, "com.old.app", "com.new.app")

        self.assertIn('package="com.new.app"', after)
        self.assertIn('android:name="com.new.app.App"', after)
        self.assertIn('android:name="com.new.app.data.AppProvider"', after)
        self.assertIn('android:authorities="com.new.app.provider"', after)

    def test_resource_xml_replaces_fragment_provider_and_custom_view_refs(self):
        text = """
<LinearLayout xmlns:android="http://schemas.android.com/apk/res/android">
    <com.old.app.core.ui.widget.AppToolbar />
    <fragment android:name="com.old.app.feature.home.HomeFragment" />
    <provider android:name="com.old.app.data.AppProvider" />
</LinearLayout>
"""
        after = tool.replace_resource_xml_package_refs(text, "com.old.app", "com.new.app")

        self.assertIn("<com.new.app.core.ui.widget.AppToolbar", after)
        self.assertIn('android:name="com.new.app.feature.home.HomeFragment"', after)
        self.assertIn('android:name="com.new.app.data.AppProvider"', after)

    def test_ambiguous_old_package_stops(self):
        modules = [
            tool.AndroidModule(Path("app"), Path("app/build.gradle"), "android { namespace 'com.one.app'\n namespace 'com.two.app' }")
        ]
        candidates = tool.collect_package_candidates(modules)
        with self.assertRaises(tool.RenameError):
            tool.choose_old_package(candidates)

    def test_main_package_inference_error_text_includes_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, stdout=subprocess.PIPE)
            for module_name, package in (("app", "com.one.app"), ("feature", "com.two.feature")):
                module = root / module_name
                module.mkdir()
                (module / "build.gradle.kts").write_text(
                    f'plugins {{ id("com.android.library") }}\n\nandroid {{ namespace = "{package}" }}\n',
                    encoding="utf-8",
                )

            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = tool.main(["--project", str(root), "--new-package", "com.renamed.app"])

            text = stderr.getvalue()
            self.assertEqual(code, 2)
            self.assertIn("Unable to infer old package name", text)
            self.assertIn("namespace: 2", text)
            self.assertIn("com.one.app", text)
            self.assertIn("com.two.feature", text)
            self.assertIn("--old-package", text)

    def test_main_package_inference_error_json_includes_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init"], cwd=root, check=True, stdout=subprocess.PIPE)
            for module_name, package in (("app", "com.one.app"), ("feature", "com.two.feature")):
                module = root / module_name
                module.mkdir()
                (module / "build.gradle.kts").write_text(
                    f'plugins {{ id("com.android.library") }}\n\nandroid {{ namespace = "{package}" }}\n',
                    encoding="utf-8",
                )

            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = tool.main(["--project", str(root), "--new-package", "com.renamed.app", "--json"])

            payload = json.loads(stdout.getvalue())
            self.assertEqual(code, 2)
            self.assertEqual(payload["status"], "error")
            self.assertEqual(payload["code"], "package_inference_failed")
            self.assertEqual(
                payload["details"]["package_candidates"]["namespace"],
                ["com.one.app", "com.two.feature"],
            )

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

    def test_infers_shared_source_path_parent_without_root_package_file(self):
        candidates = {
            "namespace": set(),
            "applicationId": set(),
            "manifest package": set(),
            "source path": {
                "com.old.app.feature",
                "com.old.app.feature.home",
                "com.old.app.feature.detail",
            },
        }
        self.assertEqual(tool.choose_old_package(candidates), "com.old.app.feature")


if __name__ == "__main__":
    unittest.main()
