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
- **内置双通道更新器**：本体签名升级（GitHub Releases + Gitee 镜像容灾）与离线地图/图鉴数据包独立热更。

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
