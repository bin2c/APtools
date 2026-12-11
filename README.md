# APtools

面向《蓝色星原：旅谣》的 Windows 桌面端综合工具箱，基于 **Tauri 2 (Rust) + React 19 + TypeScript + SQLite** 构建。

## 核心架构
- **全局导航控制栏**：窗口置顶、透明度调节、Win32 游戏窗口绑定、全局星彩监控与声光强警报（北京时间 `04:00` 换日）。
- **五大业务模块**：
  1. **外置离线瓦片地图助手**：兼容 `8192×8192` 坐标系、`xysg / fls / xll` 瓦片、`teleports.json` 传送点与 `APBetterMap` 路线格式。
  2. **抽卡分析**：UIGF 标准 SQLite 内核 + 社区导入 + MaaFramework OCR 零风险翻页采集。
  3. **奇波图鉴进度**：独立可热更图鉴元数据 + 多维未完成/缺星彩追踪。
  4. **体力与日程**：UTC 锚点无漂移推算 + 个性化闹钟联动。
  5. **自动任务**：MaaFramework + 自研 `CustomAction` 混合引擎，遵循「高准确 · 真后台（WGC + 窗口消息）· 分级自愈容错 + 断点保活」。
- **内置更新器**：CNB（国内直连）主源 + GitHub 容灾，读取仓库根目录 `version.json`；应用内可检查、显示更新说明、下载进度、SHA256 校验，并一键替换重启。发布统一走 `tools/publish_release.ps1`。

## 本地开发命令

```powershell
# 前端类型检查与单测
npm run lint
npm test
npm run build

# Rust 核心单元测试与编译校验
cargo test --manifest-path src-tauri/Cargo.toml

# 启动完整桌面应用开发模式
npm run tauri dev
```

## 发布新版本

```powershell
# 构建 + 打便携包 + 生成 version.json + 推 GitHub/CNB + 上传 Release
powershell -ExecutionPolicy Bypass -File tools\publish_release.ps1 -Version 0.2.0 -Notes "本次更新说明"

# 只重建清单与 zip，不碰 git 和 Release
powershell -ExecutionPolicy Bypass -File tools\publish_release.ps1 -Version 0.2.0 `
  -SkipBuild -SkipPush -SkipGithubRelease -SkipCnbRelease
```

`version.json` 字段：`version` / `notes` / `url` / `size` / `sha256` / `minVersion` / `publishedAt` / `dataPackVersion`。
应用按「自动（CNB → GitHub）/ CNB / GitHub / 自定义清单」四档选源；CNB 首次推送前需把访问令牌存进 Git 凭据（用户名固定 `cnb`）。

### 便携包目录约定（重要）

便携包必须是**扁平 zip**：解压后 `APtools.exe`、`engine\`、`python\`、`启动APtools.bat` 直接位于**同一个目录**，不能再套一层 `APtools\`，也不能让 `engine` / `python` 落到别的目录。

`tools\publish_release.ps1` 会用 `includeBaseDirectory=false` 打包，并在上传前检查：

- 根目录必须存在 `APtools.exe`、`engine/live_tracker.py`、`python/python.exe`、`启动APtools.bat`、`检查运行环境.bat`；
- 出现嵌套 `APtools/` 根目录会直接拒绝发布。

内置更新器的安装脚本同时兼容扁平包和旧的 `APtools/` 子目录包。

发布后或拿到别人的 zip 时，可以单独跑一次结构自检：

```powershell
powershell -ExecutionPolicy Bypass -File tools\verify_package.ps1
# 或指定文件
powershell -ExecutionPolicy Bypass -File tools\verify_package.ps1 -ZipPath D:\APtools-v0.2.2-win64-portable.zip
```

自检会确认根目录必需文件、是否出现嵌套 `APtools/`，并把 SHA256 与 `version.json` 对比。

### CNB 发布

CNB 使用访问令牌（用户名固定 `cnb`）认证 Git 和 OpenAPI。首次需要存一次令牌：

```powershell
# 只存令牌
powershell -ExecutionPolicy Bypass -File tools\set_cnb_token.ps1

# 存完立刻推送 main + tag、建 CNB Release、上传 zip、校验 CNB version.json
powershell -ExecutionPolicy Bypass -File tools\set_cnb_token.ps1 -Publish

# 令牌已存好时，单独重发
powershell -ExecutionPolicy Bypass -File tools\publish_cnb.ps1
```

也可以双击 `tools\发布CNB.bat`。脚本会在最后请求
`https://cnb.cool/ao1sora/APtools/-/git/raw/main/version.json`，确认返回的 `version` 与本地一致。
CNB 不可用时应用会自动回退 GitHub，所以 CNB 发布失败不会阻塞 GitHub 侧的更新。

令牌权限：

- `repo` 读写：`git push` 与 CNB 清单，必需。
- `repo-release:rw`：创建 CNB Release 并上传 zip 镜像；没有这个权限时，CNB 清单仍可更新，只是 zip 继续从 GitHub 下载，脚本会给出警告并继续校验清单。

注意：CNB 的 Git 推送走直连（脚本会临时清空 `HTTPS_PROXY/HTTP_PROXY/ALL_PROXY`），否则本机 Clash 7890 可能让 `git push` 卡在 `CloseWait`。
