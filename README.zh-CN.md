# RenameAndroid

安全地修改 Gradle Android 项目的包名。

这个工具偏保守：默认只扫描并输出 dry-run 报告，不会修改任何文件；只有显式传入 `--apply` 时才会真正执行修改。它不会做全项目字符串替换，目标是快速、准确，并尽量避免误改无关内容。

## 运行要求

- Python 3.9+
- Git
- 使用 `build.gradle` 或 `build.gradle.kts` 的现代 Gradle Android 项目

## 使用方式

先预览将要修改的内容，不改文件：

```bash
python rename_android.py --project C:\path\to\AndroidProject --new-package com.example.newname
```

以机器可读 JSON 格式预览：

```bash
python rename_android.py --project C:\path\to\AndroidProject --new-package com.example.newname --json
```

确认报告没问题后再执行修改：

```bash
python rename_android.py --project C:\path\to\AndroidProject --old-package com.old.app --new-package com.example.newname --apply
```

`--old-package` 可以不传。未传时，工具会按下面顺序自动识别旧包名：

1. Gradle `namespace`
2. Gradle `applicationId`
3. `AndroidManifest.xml` 里的 manifest `package`
4. Java/Kotlin 源码目录路径

如果识别到多个高可信候选值，工具会停止，并提示你手动传入 `--old-package`。
错误报告会按来源列出候选包名。传入 `--json` 时，同样的信息会以结构化数据输出：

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

对于多模块项目，如果多个模块的 `namespace` 共享明确的根包名，工具会自动使用这个根包名。例如 `com.example.app`、`com.example.app.core.ui`、`com.example.app.feature.home` 会识别为 `com.example.app`。

## 会修改什么

- Gradle 里的 `namespace`、`applicationId` 和完整旧包名引用
- Manifest 里的 `package` 和明确的完整旧包名引用
- Android 资源 XML 里的完整自定义 View 和 class 引用
- Gradle 源码模块中 Java/Kotlin 源文件里的 `package` 声明、`import` 语句和完整旧包名引用
- Protobuf 里的 `java_package`、import 路径，以及 `src/*/proto` 下的源码目录
- `google-services.json` 里的 Android client `package_name`
- ProGuard/R8 `*.pro` 规则文件里的旧包名引用
- Gradle 源码模块里 `src/*/java` 和 `src/*/kotlin` 下的源码包目录
- `schemas/<旧数据库类名>` 下的 Room schema JSON 会在缺失时复制到改名后的数据库类目录

目录移动示例：

```text
src/main/java/com/old/app -> src/main/java/com/example/newname
```

## 安全策略

- 默认是 dry-run，不会改文件。
- 只有传入 `--apply` 才会真正修改。
- 执行 `--apply` 时，目标项目必须在 Git 仓库内。
- 执行 `--apply` 时，Git 工作区必须是干净的。
- 旧包名识别有歧义时会停止，不会猜测继续执行。
- 新旧包名必须是合法 Java/Kotlin 包名。
- 如果目标源码包目录已经存在并可能覆盖文件，工具会停止。

## 不会修改什么

- 不做全项目字符串替换。
- 不修改 `.git`、`.gradle`、`build`、`.idea`、二进制文件、图片或生成产物。
- 不修改普通文档、URL、无关 JSON 文件或无关第三方配置里的相似文本。

## 测试

运行单元测试：

```bash
python -m unittest -v
```

运行语法检查：

```bash
python -m py_compile android_project.py rename_android.py cleanup_empty_dirs.py test_rename_android.py test_cleanup_empty_dirs.py
```

## 清理空目录

Git 不跟踪空目录。如果执行包名修改后又用 Git 回退，改名过程中创建的新包路径空文件夹可能仍然留在磁盘上。

使用独立清理工具先预览将删除的 Java/Kotlin 源码空目录：

```bash
python cleanup_empty_dirs.py --project C:\path\to\AndroidProject
```

以机器可读 JSON 格式预览：

```bash
python cleanup_empty_dirs.py --project C:\path\to\AndroidProject --json
```

确认后再删除：

```bash
python cleanup_empty_dirs.py --project C:\path\to\AndroidProject --apply
```

如果旧包目录只是因为存在以 `~` 结尾的编辑器备份文件而没有被删除，可以显式预览并删除这些备份文件：

```bash
python cleanup_empty_dirs.py --project C:\path\to\AndroidProject --delete-backup-files
python cleanup_empty_dirs.py --project C:\path\to\AndroidProject --delete-backup-files --apply
```

清理工具只扫描 Android 模块下的 `src/*/java` 和 `src/*/kotlin`。它不会处理 `res`、`build`、`.gradle`、`.idea` 或项目里的其他目录。如果某个空目录需要保留，可以在里面放 `.gitkeep` 或任意文件。

## 推荐流程

1. 在 Android 项目里先提交或暂存当前改动。
2. 运行 dry-run：

   ```bash
   python rename_android.py --project C:\path\to\AndroidProject --new-package com.example.newname
   ```

3. 检查报告里的文件修改和目录移动。
4. 执行修改：

   ```bash
   python rename_android.py --project C:\path\to\AndroidProject --new-package com.example.newname --apply
   ```

5. 在 Android 项目里检查 `git diff`，确认只有预期的包名相关改动。

6. 如果项目使用 Hilt、KSP、Room、kapt 等代码生成工具，改完包名后建议先执行一次 clean，再重新构建，避免旧包名的生成代码或缓存影响编译：

   ```bash
   ./gradlew clean
   ./gradlew assembleDebug
   ```

7. 如果回退包名修改后残留空包目录，使用 `cleanup_empty_dirs.py` 清理，不要手动大范围删除目录。
