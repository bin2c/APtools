# APtools 构建与数据管线工具 (`tools/`)

本目录用于存放离线资源构建、数据同步与发布自动化脚本（与主程序代码解耦）：

1. **离线瓦片与信标构建（Phase 1）**：
   - 继承自 `G:\codex\ShinyHelper-public\tools\build_own_maps.py`，统一输出 `8192×8192` 坐标系下的 `xysg / fls` 256×256 离线瓦片、`xll` 居中偏移 `3072,3072` 底图、`d2/d8` 定位缓存及 `teleports.json`（26 个传送信标）。
2. **奇波图鉴目录同步（Phase 2）**：
   - 离线生成与校验热更新数据包 `kibo_catalog.json` 与 WebP 缩略图。
3. **双源发版与签名脚本（Phase 5）**：
   - 自动构建 Tauri 安装包、生成 ED25519 签名与 SHA-256 校验清单，同步更新 GitHub Releases 与 Gitee 镜像清单 `latest.json`。
