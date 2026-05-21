# RenameAndroid

Safely rename package names in Gradle Android projects.

中文文档: [README.zh-CN.md](README.zh-CN.md)

This tool is designed for conservative Android package renaming: it scans the project, builds a rename plan, prints a dry-run report by default, and only modifies files when `--apply` is provided.

## Requirements

- Python 3.9+
- Git
- A modern Gradle Android project using `build.gradle` or `build.gradle.kts`

## Usage

Preview changes without modifying files:

```bash
python rename_android.py --project C:\path\to\AndroidProject --new-package com.example.newname
```

Preview changes as machine-readable JSON:

```bash
python rename_android.py --project C:\path\to\AndroidProject --new-package com.example.newname --json
```

Apply changes:

```bash
python rename_android.py --project C:\path\to\AndroidProject --old-package com.old.app --new-package com.example.newname --apply
```

`--old-package` is optional. If omitted, the tool tries to infer it from:

1. Gradle `namespace`
2. Gradle `applicationId`
3. `AndroidManifest.xml` manifest `package`
4. Java/Kotlin source package paths

If multiple high-confidence candidates are found, the tool stops and asks you to pass `--old-package`.
The error report lists candidates by source. With `--json`, the same information is emitted as structured data:

```json
{
  "status": "error",
  "code": "package_inference_failed",
  "details": {
    "package_candidates": {
      "namespace": ["com.example.app", "com.example.catalog"]
    }
  }
}
```

For multi-module projects, if module namespaces share a clear root package, the tool uses that root package automatically. For example, `com.example.app`, `com.example.app.core.ui`, and `com.example.app.feature.home` resolve to `com.example.app`.

## What It Changes

- Gradle `namespace`, `applicationId`, and fully-qualified old package references in Gradle scripts
- Manifest `package` and explicit fully-qualified old package references
- Android resource XML fully-qualified custom view and class references
- Java/Kotlin `package` declarations, `import` statements, and fully-qualified old package references in Gradle source modules
- Protobuf `java_package`, import paths, and source directories under `src/*/proto`
- Android client `package_name` values in `google-services.json`
- ProGuard/R8 `*.pro` rules that reference the old package name
- Source directories under `src/*/java` and `src/*/kotlin` in Gradle source modules
- Room schema JSON files under `schemas/<old database class>` are copied to the renamed database class directory when missing

Example directory move:

```text
src/main/java/com/old/app -> src/main/java/com/example/newname
```

## Safety Rules

- Dry-run is the default; no files are changed unless `--apply` is used.
- `--apply` requires the target project to be inside a Git repository.
- `--apply` requires a clean Git worktree.
- The tool stops instead of guessing when old package detection is ambiguous.
- The tool refuses invalid Java/Kotlin package names.
- The tool refuses to overwrite an existing target package directory.

## What It Does Not Change

- It does not perform a whole-project string replacement.
- It does not edit `.git`, `.gradle`, `build`, `.idea`, binary files, images, or generated outputs.
- It does not rewrite ordinary docs, URLs, unrelated JSON files, or unrelated third-party config text.

## Testing

Run the unit tests:

```bash
python -m unittest -v
```

Run a syntax check:

```bash
python -m py_compile android_project.py rename_android.py cleanup_empty_dirs.py test_rename_android.py test_cleanup_empty_dirs.py
```

## Cleaning Empty Directories

Git does not track empty directories. If you apply a package rename and later roll it back with Git, empty package folders created during the rename can remain on disk.

Use the standalone cleanup tool to preview empty Java/Kotlin source directories:

```bash
python cleanup_empty_dirs.py --project C:\path\to\AndroidProject
```

Preview as machine-readable JSON:

```bash
python cleanup_empty_dirs.py --project C:\path\to\AndroidProject --json
```

Delete the reported empty directories:

```bash
python cleanup_empty_dirs.py --project C:\path\to\AndroidProject --apply
```

If old package directories are kept only because they contain editor backup files ending with `~`, preview and delete those backup files explicitly:

```bash
python cleanup_empty_dirs.py --project C:\path\to\AndroidProject --delete-backup-files
python cleanup_empty_dirs.py --project C:\path\to\AndroidProject --delete-backup-files --apply
```

The cleanup tool only scans `src/*/java` and `src/*/kotlin` under Android modules. It does not touch `res`, `build`, `.gradle`, `.idea`, or unrelated project directories. To keep an empty directory, place a file such as `.gitkeep` inside it.

## Typical Workflow

1. Commit or stash your current Android project changes.
2. Run a dry-run:

   ```bash
   python rename_android.py --project C:\path\to\AndroidProject --new-package com.example.newname
   ```

3. Review the reported files and directory moves.
4. Apply the rename:

   ```bash
   python rename_android.py --project C:\path\to\AndroidProject --new-package com.example.newname --apply
   ```

5. Review `git diff` in the Android project before committing.

6. If the Android project uses code generators such as Hilt, KSP, Room, or kapt, run a clean build after renaming so generated sources are rebuilt with the new package:

   ```bash
   ./gradlew clean
   ./gradlew assembleDebug
   ```

7. If you roll back the rename and empty package directories remain, use `cleanup_empty_dirs.py` instead of manually deleting broad directory ranges.
