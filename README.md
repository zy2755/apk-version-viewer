# APK 版本查看器

在 Windows 上直接查看安卓安装包（APK）的版本信息——不用装 Android SDK，不用解压，拖进窗口就能看。

![浅色界面](docs/main-light.png)

## 界面

| 浅色 | 深色 |
| --- | --- |
| ![浅色](docs/main-light.png) | ![深色](docs/main-dark.png) |

选中两个包点「版本对比」，新旧包逐字段对照，有变化的行用蓝色标出来：

![版本对比](docs/compare-light.png)

## 功能

- **拖拽导入**：把 `.apk` 直接拖进窗口，一次可以拖多个；也可以点「添加 APK」选择文件
- **列表速览**：应用名、版本名、versionCode、包名
- **详情面板**：minSdk / targetSdk / compileSdk、是否调试版本、文件大小、启动页、签名方案（v1 / v2 / v3）、证书 SHA-256、文件 SHA-256、全部权限
- **版本对比**：选中两个包 → 「版本对比」，三列（字段 / 旧包 / 新包）对照，差异行标蓝，权限增减单独列出来，可一键复制
- **零外部依赖**：AXML 和 resources.arsc 都是自己解析的，不需要 aapt2 / apksigner / Android SDK
- **Win11 原生外观**：浅色 / 深色两套 Fluent 配色，启动时跟随系统「应用模式」，右上角按钮可随时手动切换（标题栏也会跟着变）
- **高 DPI 不糊**：声明了 DPI 感知，150% / 200% 缩放下按物理像素渲染，字号与间距一起放大，不会出现整窗口被位图拉伸的发虚

## 运行

需要 Python 3.9+（官方安装包自带 tkinter）。

```bash
python "APK版本查看器.pyw"
```

也可以直接双击 `APK版本查看器.pyw`，或者把 apk 文件拖到它图标上打开。

### 可选增强（不装也能用）

```bash
pip install tkinterdnd2 pillow
```

- `tkinterdnd2`：开启拖拽导入（没装就只用「添加 APK」按钮）
- `pillow`：按钮用抗锯齿圆角（没装就是直角色块）

### 命令行模式

```bash
python "APK版本查看器.pyw" --cli 某个.apk 另一个.apk
```

## 读到的字段

| 字段 | 说明 |
| --- | --- |
| 应用名 | 从 resources.arsc 里解出的默认语言应用名 |
| 版本名 / 版本号 | `versionName` / `versionCode` |
| 包名 | `package` |
| minSdk / targetSdk / compileSdk | compileSdk 取自 `apkversion` 属性，缺失时显示 — |
| 签名方案 | v1 看 `META-INF` 里的签名文件，v2 / v3 看 APK Signing Block |
| 证书 SHA-256 | 仅在存在 v1 签名时给出（v2/v3 只判定存在，不解析证书） |
| 权限 | `uses-permission` 全量列表 |

## 目录结构

```
APK版本查看器.pyw     界面 + 命令行入口
apkversion/
  axml.py             二进制 AndroidManifest.xml 解析
  arsc.py             resources.arsc 解析（应用名、图标）
  apkreader.py        信息汇总、签名方案判定、哈希
docs/                 README 用的截图
```

## 已知限制

- 只处理 `.apk` / `.apks`；拆分包（`.apks`）只读取 base 的属性
- v2 / v3 签名只判定「存在」，不导出证书主体；需要证书细节请用 `apksigner`
- 界面按系统缩放（100% / 125% / 150% …）整比例放大；屏幕放不下时窗口会收到屏幕内