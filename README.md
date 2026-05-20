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

For multi-module projects, if module namespaces share a clear root package, the tool uses that root package automatically. For example, `com.example.app`, `com.example.app.core.ui`, and `com.example.app.feature.home` resolve to `com.example.app`.

## What It Changes

- Gradle `namespace` and `applicationId`
- Manifest `package` and explicit fully-qualified old package references
- Android resource XML fully-qualified custom view and class references
- Java/Kotlin `package` declarations, `import` statements, and fully-qualified old package references
- Source directories under `src/*/java` and `src/*/kotlin`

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
- It does not rewrite ordinary docs, URLs, or unrelated third-party config text.

## Testing

Run the unit tests:

```bash
python -m unittest -v
```

Run a syntax check:

```bash
python -m py_compile rename_android.py test_rename_android.py
```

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
