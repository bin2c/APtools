# APtools 项目整体架构、进度摘要与 AI 开发交接文档

> **文档用途**：供后续接手开发的 AI 助手或工程师快速、准确地掌握 `APtools` 的整体架构、模块边界、数据契约、当前进度、关键踩坑记录与用户产品偏好，无需重新摸排代码即可直接承接新需求。  
> **项目根目录**：`g:\antigravity\AzPrTools`  
> **文档更新日期**：2026-12-10  
> **当前版本**：`v0.1.0`（SQLite Schema `v9`）

---

## 1. 项目摘要与核心定位

**APtools** 是面向 PC 游戏《蓝色星原：旅谣》（`AzurPromilia.exe` / `AzurPromilia_Win64.exe`）的 Windows 桌面一体化辅助工具箱，采用 **Tauri 2 + React 19 + TypeScript + Tailwind CSS v4 + Rust + SQLite + Python 3.13 隔离视觉/自动化 Sidecar** 三层架构。

### 1.1 五大核心业务模块 + 全局控制层
1. **全局标题栏与控制栏**：独立标题栏（仅标题 + 窗口控制）+ 第二行全局控制栏（自动绑定游戏窗口、**特殊奇波监控**及声光警报、窗口置顶、透明度调节、系统托盘驻留）。
2. **外置离线瓦片地图助手**：`8192×8192` 离线 WebP 瓦片地图 + 26 个传送信标 + 5 套内置路线图；支持实时坐标/朝向同步、角色跟随（`F9`）、坐骑奇波覆盖层（04:00 换日重置）、保留底图自由手绘（`Ctrl+Z/Y/S`）、高清合成导出 PNG（2048/4096）+ JSON、纯地图悬浮窗（`F12`）。
3. **抽卡分析**：双通道数据采集（通道 1 导入「蓝色星原小助手」`lsxy-gacha` JSON / UIGF JSON；通道 2 后台窗口自动翻页识别）；5 大官方卡池严格分池展示（不混排）、44 张官方真实角色/五星灵子头像、横向五星出货抽数条形图（含当前已垫进度与均值线）、分卡池流水明细。
4. **奇波图鉴进度**：160 种奇波离线图鉴，专注追踪**释放奇波技能次数**（用于领取银币奖励，非合星），支持自定义目标次数、快捷加减、批量刷满、收藏/星彩标记，以及一键跳转地图高亮该奇波全部野外刷新点。
5. **体力日程**：上方为当前体力卡片（`xxx/300` 每小时 `+10` + 顶部一键「更新数据」自动操控委托界面抓取）；下方左右两栏分工——**左栏**垂直集中展示 3 项周本/委托必做（本周往厄残影 `3/3`、危机委托蓝色晶钥石、危机委托金色晶钥石），**右栏**展示**版本时间**（当前版本结束日期与倒计时、下个版本开启时间与倒计时，可内联编辑）与**活动时间列表**（自动按进行中/即将开启/已结束分类倒计时，支持增删自定义活动）。
6. **自动任务**：精简为 2 个核心任务——**地图 Boss** 与 **刷银币（奇波循环）**，其中「刷银币」已原生集成用户原 Codex「日渡尘影 · 奇波循环（评分续刷版）」全套源码、模板与进度断点文件。

### 1.2 用户明确的产品与工程约束（接手 AI 必读）
- **绝对合规红线**：严禁引入内核驱动（如 `WinDivert`）、严禁读写游戏进程内存、严禁网络抓包注入。所有读取均基于 Windows 标准窗口捕获 + 本地识别 / 标准 JSON 导入。
- **UI 风格与文案规范**：
  - 默认 **暖浅色主题**，2K 屏友好大字号（基础 `14px`，标题 `22px`），地图画布上的悬浮控件必须使用高对比度深色毛玻璃配纯白文字（禁止在深底上使用浅色主题的深色文字变量）。
  - **界面禁止出现底层技术黑话和冗长功能说明**：不要在界面上写 `WGC`、`Win32`、`OCR`、`UTC`、`FSM`、`L1/L2/L3`、`MaaFramework`、`ShinyHelper`、`双引擎` 等技术词汇，文案必须简短直白。
  - **窗口布局层级**：第一行标题栏**只放标题和窗口按钮**；第二行全局控制栏放窗口选择、特殊奇波监控、置顶、透明度；下方才是左侧边栏与右侧主页面。所有页面必须**铺满全窗口宽高**，禁止使用左对齐窄容器（如 `max-w-3xl / 4xl / 5xl`）导致右侧或底部大片留白。
  - **原创辨识度**：保持暖色干净排版和清晰字号，但不要照搬其他工具（如 `ok-ap`）的分组结构或任务页模板。
  - **固定命名**：全局监控统一称作**「特殊奇波监控」**（图标使用原项目紫金星彩图标 `starcolor-marker.png`）；自动任务页面只保留 **地图 Boss** 与 **刷银币（奇波循环）** 两个任务。

---

## 2. 整体技术架构

```mermaid
flowchart TB
    subgraph UI["表现层：React 19 + TypeScript + Tailwind v4 + Zustand (src/)"]
        TopBar["GlobalTopBar (两行：标题栏 + 全局控制栏)"]
        Sidebar["Sidebar (主导航 + 实时体力迷你卡片)"]
        ModMap["外置地图 MapAssistantView + 6层 Canvas 渲染器"]
        ModGacha["抽卡分析 GachaAnalyzerView (Lazy) + 横向头像条形图"]
        ModKibo["奇波图鉴 KiboCodexView (技能次数 + 地图点位联动)"]
        ModStamina["体力日程 StaminaScheduleView (4项核心数据 + 一键更新)"]
        ModAuto["自动任务 AutoTaskView (地图 Boss + 奇波循环)"]
        ModSettings["设置与更新 SettingsView"]
    end

    subgraph Rust["宿主内核层：Tauri 2 + Rust + SQLite (src-tauri/src/)"]
        IPC["lib.rs (56 个 Tauri Commands + 事件分发 + 托盘)"]
        DB["db.rs (SQLite Schema v7 · WAL · 自动迁移)"]
        WinMgr["window_mgr.rs (Win32 枚举/绑定/置顶/透明)"]
        Mgrs["Sidecar 进程池管理\ntracker.rs / star_watcher.rs / stamina_watcher.rs\ngacha_ocr.rs / auto_task.rs"]
    end

    subgraph Py["视觉与自动化引擎层：Python 3.13 隔离 Sidecar (engine/)"]
        LivePy["live_tracker.py\n(APbetterMap bsm.locator + TerrainTracker 双引擎)"]
        StarPy["star_watcher.py\n(特殊奇波模板匹配 + 多帧防抖)"]
        StaminaPy["stamina_watcher.py\n(持续后台窗口捕获 + WinRT OCR 300上限)"]
        ResPy["resource_updater.py\n(一键操控委托界面读取体力/往厄残影/蓝金晶钥石)"]
        GachaPy["gacha_ocr_scanner.py\n(单会话后台捕获 + WinRT OCR 自动翻页)"]
        AutoPy["auto_task_runner.py + kibo_loop/\n(地图 Boss 闭环 + 集成日渡尘影奇波循环)"]
    end

    UI <--> |"Tauri invoke() / listen() 事件总线"| Rust
    Rust <--> |"stdin/stdout JSON-Lines + stderr 诊断透传"| Py
    Rust <--> DB
```

### 2.1 技术选型与运行环境
| 层级 | 技术栈 | 本机验证版本 / 路径 |
| :--- | :--- | :--- |
| 桌面容器与后端 | Tauri 2 + Rust + `rusqlite` (bundled) + `windows` crate | Rust `1.100.1` (`%USERPROFILE%\.cargo\bin`) |
| 前端框架 | React 19 + TypeScript 5 + Vite 6 + Tailwind CSS v4 + Zustand + Lucide + ECharts (按需懒加载) | Node `v20.9.0` |
| 视觉与自动化 Sidecar | Python 3.13 + `windows_capture` + `opencv-python` + `numpy` + `Pillow` + Windows 原生 `WinRT OCR` | `G:\python3.13\python.exe` |
| 外部只读增强依赖（可选） | `APbetterMap` 内置 `bsm.locator`（存在时自动启用，缺失时无缝降级原生 `TerrainTracker`） | `D:\APbetterMap-v1.7.0-win64-full\APbetterMap\APbetterMap.exe` |

---

## 3. 代码目录结构与文件职责

### 3.1 前端 (`src/`)
- **入口与全局状态**
  - `src/App.tsx`：主壳层布局、3 秒游戏窗口存活/自动发现轮询、特殊奇波警报监听、体力自动校准同步监听、60 秒全局满体闹钟检查。
  - `src/stores/useAppStore.ts`：Zustand 全局状态（设置、窗口绑定、特殊奇波监控、实时体力与同步状态、跨模块奇波地图高亮联动、Toast）。
  - `src/styles/index.css`：暖浅色/深色 CSS 变量主题令牌与全局 `width/height: 100%` 铺满规则。
- **全局组件 (`src/components/`)**
  - `GlobalTopBar.tsx`：第一行纯标题栏（`38px`）+ 第二行全局控制栏（`50px`，窗口选择、特殊奇波监控、试报/静音、置顶、透明度）。
  - `Sidebar.tsx`：左侧主导航 + 底部实时体力迷你卡片（`xxx / 300`）+ 设置/收起按钮。
  - `StarAlertBanner.tsx`：特殊奇波触发时的顶部醒目告警横幅（带紫金图标与一键静音）。
- **业务模块 (`src/modules/`)**
  - `map/MapAssistantView.tsx` & `map/mapCanvasRenderer.ts`：6 层 Canvas 离线瓦片渲染（总览底图 → 视口按需 HD WebP 瓦片 → 奇波覆盖层 → 预设/手绘路线与编号 → 传送信标/奇波高亮 → 真实精灵图玩家指针 `player-pointer.png`）+ 高清 PNG/JSON 导出。
  - 地图助手以 MapOverlayPayload.kiboSpawnsByRegion 向游戏覆盖窗口同步已选奇波。MapOverlayView 按实时定位区域取点，沿用路线投影，并与主地图共用奇波图标渲染和缓存逻辑。
  - `gacha/GachaAnalyzerView.tsx` & `gacha/GachaCharts.tsx`：分卡池抽卡分析、44 张真实头像渲染（`NAME_TO_AVATAR_ID` 兜底）、横向五星出货抽数条形图（含当前已垫进度条）、投入占比环图、分卡池流水明细与自动翻页采集面板。
  - `kibo/KiboCodexView.tsx`：160 种奇波技能次数追踪、属性/完成度筛选、批量刷满、导出/导入与地图点位跳转。
  - `stamina/StaminaScheduleView.tsx`：顶栏一键「更新数据」+ 当前体力主卡 + 下方两栏布局（左栏：往厄残影 `3/3` / 蓝晶钥石 / 金晶钥石；右栏：当前/下个版本时间进度与可增删的活动倒计时日历，预置《蓝色星原》1.0 公测版本及官方活动时间）。
  - `autotask/AutoTaskView.tsx`：仅保留「地图 Boss」与「刷银币（奇波循环）」双任务控制台 + 全高实时日志窗口。
  - `character/EquipmentCodexView.tsx` 从侧栏「养成 → 装备图鉴」独立加载，导航 ID 为 `equipment`。
  - 自定义快捷键由 SettingsView 批量保存。hotkeys.rs 监听全局暂停，地图页使用 utils/hotkeys.ts 匹配小窗和跟随。默认分别为 F12、F10、F9。侧栏常驻显示暂停键，任务 HUD 和地图覆盖层通过 src/utils/pauseKey.ts 初读设置并订阅 pause-key-changed。
  - GlobalTopBar 的主侧栏按钮读写 useAppStore 的 sidebarCollapsed 状态，Sidebar 消费该状态。地图小窗单独隐藏顶栏和侧栏，退出时恢复主侧栏的收起状态。
  - 一键家园由 HomeQuickSection 依次调用 start_home_task，home_task.rs 运行 engine/home_quick.py 和旧磨坊、出售脚本。全局暂停通过 stdin 通知执行器并停止队列。收菜识别建筑管理和奇波牧场旁的篮子，孵化先领取再补空位。小铺需用户自行进入，按本次选定的包数核价后购买。模板在 engine/home_loop，离线回放工具为 tools/home_quick_replay.py。
  - `SettingsView.tsx`：常规、闹钟规则、画面捕获/快捷键、本体与数据包双通道更新、SQLite 备份与诊断包导出。
  - 内置更新由 `src-tauri/src/updater.rs` 选择补丁。新清单保留 `patch`，可选的 `deltas[]` 与它使用相同字段。每份差分只对应一个起始版本。旧客户端首次升级仍走原路径。
  - `tools/publish_release.ps1` 从最近 3 个可用旧版便携 ZIP 逐一构建直达包。内嵌 Python 执行 `tools/update_delta.py`，使用 Windows MSDelta 处理主程序，附带其余变更文件和删除清单。发布时先反向还原核验，再登记清单并加入 GitHub 附件。禁用差分时只需从清单移除 `deltas`。
  - `src-tauri/src/download_update.ps1` 和差分脚本均编入客户端。下载器按预期哈希隔离半包，校验缓存并按 HTTP Range 续传。升级前先验证差分 ZIP、旧 EXE 和还原后 EXE 的 SHA-256，生成临时 `.apdelta.ready.zip` 交原安装脚本处理，成功后清理该临时包。失败时可手选完整包。
- **服务桥接与工具 (`src/services/`, `src/utils/`, `src/types/`)**
  - `*Bridge.ts`：封装 Tauri `invoke`/`listen` 并带浏览器预览模式降级。
  - `audioAlert.ts`：Web Audio API 内置合成提示音（免外部音频依赖）。
  - `gameTime.ts` / `routeCodec.ts` / `gachaAnalyzer.ts` / `kiboStats.ts`：纯逻辑领域函数，全部配有 Vitest 单元测试（`*.test.ts`）。

### 3.2 Rust 后端 (`src-tauri/src/`)
- `lib.rs`：Tauri 应用初始化、托盘菜单、最小化到托盘、退出时强制回收全部 Python 子进程、全部 56 个 `#[tauri::command]` 入口。
- `models.rs`：前后端共享序列化结构体（统一 `#[serde(rename_all = "camelCase")]`）。
- `db.rs`：SQLite 数据库封装（WAL 模式、Schema v7、幂等迁移、7 个 Rust 单元测试）；包含 `import_gacha_records` 与专门面向分钟级 OCR 采集的 `merge_gacha_ocr_records`（按同一分钟区间 `[minute, minute+60)` 比对 `(uid, gacha_type, item_type, item_id)` 计数，避免通道 2 翻页采集与通道 1 JSON 导入产生重复记录）。
- `window_mgr.rs`：Win32 窗口枚举（使用 `PROCESS_QUERY_LIMITED_INFORMATION` + `QueryFullProcessImageNameW` 兼容提权游戏进程）、窗口状态检测、层级透明度调节。
- `tracker.rs`：管理 `live_tracker.py`（已显式设置 `PYTHONIOENCODING=utf-8` 避免中文 Windows GBK 断流），转发 `live-position-update` 事件，带 `stderr` 管道诊断回传。
- `star_watcher.rs`：管理 `star_watcher.py`，命中后写入 `star_detections` 表并广播 `star-alert-triggered`。
- `stamina_watcher.rs`：管理 `stamina_watcher.py`，识别到 `xxx/300` 后直接持久化 `stamina_profile_v2` 并广播 `stamina-profile-updated` 与 `stamina-sync-status`。
- `gacha_ocr.rs`：管理 `gacha_ocr_scanner.py`（已显式设置 `PYTHONIOENCODING=utf-8` + `stderr` 透传），调用 `db.merge_gacha_ocr_records` 跨通道分钟级去重入库，累计上报「新增 / 去重」计数，捕获入库失败与子进程异常提前退出并广播 `gacha-ocr-progress`。
- `auto_task.rs`：管理 `auto_task_runner.py`，支持急停释放与断点写入 `auto_task_checkpoints`，广播 `auto-task-update`。

### 3.3 Python Sidecar 引擎 (`engine/`)
- `live_tracker.py`：双引擎实时定位（优先只读加载 `APbetterMap` `bsm.locator` + `bsm.calibrate` + `bsm.heading`，缺省降级原生 `TerrainTracker` 两阶段确认），完整 64 位 `ctypes` 签名与 Per-Monitor DPI 感知。
- `star_watcher.py`：特殊奇波后台监控（单帧直触阈值 + 多帧防抖 + 冷却防刷屏）。
- `stamina_watcher.py`：后台读取 `xxx/300`。读数与当前推算一致时保留已有恢复计时基准。一键更新可用「日常委托」加号弹窗的下次回复倒计时校准体力，按每点 360 秒和回满倒计时交叉检查。
- `resource_updater.py`：使用游戏窗口捕获，按独立页标题和底部标签选中状态区分六种委托相关画面。从大世界按 `Esc`，经「委托 → 地区委托」读取往厄残影，进入「日常委托」读取体力与加号弹窗的恢复倒计时，经「星协集会 → 危机讨伐」读取两种晶钥石。按字段裁剪识别区域，点击前验证前台和目标窗口，切页后先留出加载时间，连续两次确认目标页后再操作。委托入口最多等 25 秒，其他切页和体力详情最多等 12 秒。失败时报告所处步骤，并保留已读到的资源。
- `gacha_ocr_scanner.py`：单会话捕获游戏窗口并用 WinRT OCR 读取历史，兼容分钟级时间和全角点、间隔点、破折号。从「观测 → 历史记录」进入后核对卡池与页面变化，按池暂存后提交。当前实现先回首页，再沿下一页向旧记录扫描，带本地截止时间时可以提前结束。提交时按旧到新排列，通过 `merge_gacha_ocr_records` 按账号、卡池、物品和分钟核对次数，保留既有 JSON 记录并补入新抽取。若游戏未确认切页，界面提示手动切换。
- `auto_task_runner.py` + `engine/kibo_loop/`：
  - `map_boss`：地图 Boss 5 步闭环任务框架。
  - `silver_farm[:mode[:target]]`：直接路由至 `engine/kibo_loop/azpr_kibo_runner.py`，驱动原生集成的用户原版「日渡尘影 · 奇波循环」（`kibo.py`、`loop.py`、`roster.py`、`checkpoint.py`、`windows_game.py`、`日渡尘影.json`、23 张模板图及进度文件 `奇波进度.json` / `已刷奇波.json`）。战斗中以右侧队伍编号确认当前槽位，确认后才施放奇波技能。

### 3.4 离线静态资源 (`public/` & `engine/`)
- `public/map-assets/`：132 张 512×512 WebP 离线瓦片（`xysg` 64、`fls` 64、`xll` 4）+ 3 张 1024px 总览图 + `teleports.json`（26 信标）+ `scan-routes.json`（7 套预设路线，含 `route-maps/` 的 2 张裁切图）+ `player-pointer.png`（128×64 双帧真实指针精灵图）。
- `public/icons/`：`starcolor-marker.png`、`starcolor-bright.png`（原项目紫金星彩图标）。
- `public/gacha-assets/`：`mappings.json`（官方卡池与物品映射）+ `avatars/*.png`（44 张官方真实头像：23 角色 + 21 五星灵子）。
- `public/kibo-assets/kibo-catalog.json`：160 种奇波离线数据（158 种含属性，153 种含 `8192×8192` 野外刷新点坐标）。
- `engine/maps_cache/`：`xysg_z7_d8.png`、`fls_z7_d8.png`、`xll_z7_d8.png`。
- `engine/markers/`：`rare-starcolor-lavender.png`、`rare-bright.png`、`rare-reference.png`。

---

## 4. 数据契约与核心接口清单

### 4.1 SQLite 数据库 Schema (`v7`，位于 `%APPDATA%\com.azprtools.app\azprtools.db`)
| 表名 | 用途 | 关键主键 / 约束 |
| :--- | :--- | :--- |
| `schema_meta` | Schema 版本号（当前 `'7'`） | `key` |
| `kv_settings` | 全局应用配置 JSON（`app_settings`） | `key` |
| `alarm_rules` | 闹钟与提醒规则（默认 3 条：体力将满、特殊奇波监控警报、每日 04:00） | `id` |
| `gacha_records_v2` | 抽卡全量记录 | 联合主键 `(uid, record_id, reward_index)` |
| `kibo_progress_v3` | 奇波图鉴技能施放次数、目标次数、星彩/置顶标记 | `kibo_id` |
| `star_detections` | 特殊奇波监控发现历史（按 04:00 游戏日统计当日次数） | `id` |
| `custom_route_maps` | 用户保存的手绘/导入自定义路线图 | `id` |
| `map_coverage` | 每日坐骑奇波扫图覆盖轨迹（按 04:00 游戏日自动重置） | `region` |
| `stamina_profile_v2` | 体力锚点（上限 `300`、恢复 `360s/点`、阈值 `280`） | `profile_id='default'` |
| `weekly_resources_v1` | 本周往厄残影剩余（`0..3`，周一 04:00 自动重置）、蓝/金晶钥石、委托快捷键 | `profile_id='default'` |
| `schedule_tasks` | 历史保留表（当前体力页已精简移除通用待办，保留后端兼容） | `id` |
| `auto_task_checkpoints` | 自动任务断点持久化 | `task_id` |

### 4.2 Tauri 事件总线（Rust → Frontend）
| 事件名 | Payload 类型 | 触发时机 |
| :--- | :--- | :--- |
| `live-position-update` | `LivePositionSnapshot` | 地图实时坐标/朝向更新或诊断状态变化 |
| `star-alert-triggered` | `StarMonitorState` | 特殊奇波监控命中告警 |
| `stamina-sync-status` | `StaminaSyncStatus` | 后台自动体力同步状态更新 |
| `stamina-profile-updated` | `StaminaProfile` | 后台或一键「更新数据」刷新体力锚点并落库 |
| `resource-update-progress` | `{ step, total, message }` | 一键「更新数据」步骤进度推送 |
| `weekly-resources-updated` | `WeeklyResourceSnapshot` | 一键「更新数据」更新往厄残影与蓝/金晶钥石后落库 |
| `gacha-ocr-progress` | `GachaOcrStatus` | 抽卡自动翻页采集进度/报错/完成 |
| `auto-task-update` | `AutoTaskStatus` | 自动任务（地图 Boss / 奇波循环）状态、步骤与实时日志 |

### 4.3 主要 Tauri Commands 分组
- **窗口与全局**：`list_game_windows`、`bind_game_window`（绑定成功后自动拉起 `stamina_watcher`）、`get_bound_window_status`、`set_main_window_opacity`、`load_app_settings`、`save_app_settings`、`list_alarm_rules`、`upsert_alarm_rule`、`delete_alarm_rule`。
- **特殊奇波监控**：`get_star_monitor_state`、`set_star_monitor_enabled`、`trigger_test_star_alert`、`acknowledge_star_alert`。
- **外置地图**：`start_live_tracker`、`stop_live_tracker`、`get_live_position`、`list_custom_route_maps`、`save_custom_route_map`、`rename_custom_route_map`、`delete_custom_route_map`、`load_map_coverage`、`save_map_coverage`、`clear_map_coverage`、`export_map_bundle`。
- **抽卡分析**：`list_gacha_accounts`、`load_gacha_records`、`import_gacha_records`、`delete_gacha_account`、`scan_local_helper_backups`、`read_local_helper_backup`、`export_gacha_backup`、`start_gacha_ocr_scan`、`stop_gacha_ocr_scan`、`get_gacha_ocr_status`。
- **奇波图鉴**：`list_kibo_progress`、`upsert_kibo_progress`、`batch_upsert_kibo_progress`、`export_kibo_progress_backup`。
- **体力与委托资源**：`load_stamina_profile`、`save_stamina_profile`、`start_stamina_auto_sync`、`stop_stamina_auto_sync`、`get_stamina_sync_status`、`trigger_stamina_scan_now`、`load_weekly_resources`、`save_weekly_resources`、`run_resource_auto_update`。
- **自动任务与维护**：`get_auto_task_status`、`start_auto_task`、`emergency_stop_auto_task`、`list_auto_task_checkpoints`、`clear_auto_task_checkpoint`、`backup_database_snapshot`、`export_diagnostic_bundle`、`check_for_updates`、`get_data_dir_path`。

---

## 5. 当前功能完成进度总览

| 模块 | 当前状态 | 已验证项 | 待实机精调 / 后续可扩展项 |
| :--- | :--- | :--- | :--- |
| 全局顶栏 + 侧边栏 + 诊断日志 + 窗口自适应 | **已完成** | 标题栏/控制栏两行分离；全模块铺满窗口无留白；启动自动绑定 `AzurPromilia.exe`；左下角新增「日志」（集中采集各模块实时事件、错误红点徽标、级别/模块筛选、搜索、复制与一键导出诊断包）及「收起侧边栏」切换 | 后续可接入真实 GitHub/Gitee Release 更新清单与自动下载安装器 |
| 特殊奇波监控 | **已完成** | 紫金图标接入；试报仅测试提示音与横幅且**不增加今日计数**；静音/告警横幅/计数落库通过 | 可根据实机不同亮度场景微调模板阈值与冷却时长 |
| 外置离线地图助手 | **实机坐标传输已验证** | 132 瓦片、26 信标、7 套路线。其中弗利斯、新芽山谷两张新图在地图和 PNG 导出中只绘制中央路线区域。强制 UTF-8 后实机收到 75 次定位更新 | 大世界指针跟随流畅度与跨区切换待实测 |
| 抽卡分析 | **已验证单页入库，五池自动全流程待验收** | 两张实机历史页各识别 5 条。此前桌面入口向原账号新增 5 条，最新为 12 月 9 日 14:14。支持按池提交、分钟级次数合并和刷新流水 | 自动切池及翻页待实机核验。当前代码从首页往后扫描，再按旧到新提交。用户要求的末页往首页采集仍待对齐 |
| 奇波图鉴进度 | **已完成** | 160 种奇波离线目录；技能次数统计/批量刷满/备份；一键跳转地图高亮全部刷新点 | 可联动「奇波循环」的 `奇波进度.json` / `已刷奇波.json` 自动同步已完成次数 |
| 体力日程 + 一键更新数据 | **六张实机截图和延迟加载回放通过** | 正确读出体力 `9/300`、往厄残影剩余 `3/3`、蓝色晶钥石 `0/5`、金色晶钥石 `0/10`。模拟委托加载 9 秒、体力详情延迟 6 秒和等待超时 | 待实机核对从大世界触发后的实际加载、恢复倒计时与完整入库 |
| 自动任务（地图 Boss + 奇波循环） | **奇波循环槽位识别回放通过，Boss 为闭环框架** | 奇波循环由右侧队伍编号确认当前角色。7 张实机战斗截图在 2560×1440 和 1920×1080 下共通过 14 项槽位检查，未确认角色时停止施放。既有 `3 / 3 / 3` 断点保留 | 待实机续跑整轮。地图 Boss 尚待录入传送点位、战斗识别模板与拾取坐标 |

---

## 6. 关键演进与更新日志（Changelog）

1. **阶段 0–1（架构搭建与离线地图）**
   - 初始化 Tauri 2 + React 19 + Tailwind v4 + SQLite 工程。
   - 导入离线 WebP 瓦片地图、26 个信标、5 套扫图路线；实现 6 层 Canvas 渲染、手绘保留底图、高清 2048/4096 PNG + JSON 导出、悬浮纯地图（`F12`）。
2. **阶段 2–5（抽卡、图鉴、体力、自动任务）**
   - 抽卡分析：参考本地「蓝色星原小助手」备份格式，实现 `lsxy-gacha` & UIGF 双格式导入 + `(uid, record_id, reward_index)` 联合去重 + ECharts 懒加载拆包（主包 ~115 KB gzip）。
   - 奇波图鉴：按用户需求从「合星」调整为追踪**释放奇波技能次数**（银币奖励导向），抽取 160 种奇波数据并打通地图刷新点高亮。
   - 窗口检测修复：`window_mgr.rs` 从 `PROCESS_QUERY_INFORMATION` 升级为 `PROCESS_QUERY_LIMITED_INFORMATION` + `QueryFullProcessImageNameW`，解决提权游戏进程无法读取进程名问题。
3. **UI 重构与实时指针/图标修复**
   - 切换暖浅色默认主题与大字号排版；将标题栏拆为纯标题栏 + 第二行全局控制栏；移除所有窄 `max-w-*` 容器，修复全窗口铺满适配；修复地图画布深色悬浮 HUD 在浅色主题下字色发黑看不清的缺陷。
   - 导入用户原项目真实 `player-pointer.png`（双帧旋转指针）与 `rare-starcolor-lavender.png`；统一更名为「特殊奇波监控」；清理界面所有技术黑话。
   - 实时定位修复：在 `live_tracker.py` 中补齐 Per-Monitor DPI 感知、64 位 `ctypes` 句柄返回类型、两阶段确认分支，并完整对齐 `ShinyHelper` 的 **`APbetterMap bsm.locator` + `TerrainTracker` 双引擎管线**；`tracker.rs` 放开 `stderr` 诊断透传。
4. **委托数据一键更新、官方头像、分池抽卡与奇波循环集成**
   - 体力系统升级为 **上限 `300`、每小时 `+10`**（Schema v6/v7 自动迁移）；重构「体力日程」为上方体力卡 + 左栏周本 3 项（往厄残影 `3/3`、蓝/金晶钥石）+ 右栏版本时间与活动日历（预置 1.0 公测版本至 `2027-01-05 03:59`、1.1 版本预告及 5 项官方活动，支持自由编辑/增删）。
   - 从 BiliGame Wiki 离线化全部 **44/44 张官方真实角色与五星灵子头像**；抽卡分析改为严格分卡池切换 + 横向五星出货头像条形图。
   - 自动任务精简为「地图 Boss」与「刷银币（奇波循环）」，并将用户原 Codex `奇波循环-评分续刷版` 完整迁入 `engine/kibo_loop/` 并通过 `azpr_kibo_runner.py` 原生接入 UI。
5. **实机联调与 GPT 协同修复（详见根目录 `UPDATE_LOG.md`，2026-12-09 22:05–22:40）**
   - **`[22:05]` Python Sidecar UTF-8 编码断流根因修复**：定位到中文 Windows 下 Python 默认以 GBK 输出导致 Rust UTF-8 读流在第一条中文消息处直接退出的致命缺陷；在 `tracker.rs`、`gacha_ocr.rs` 显式注入 `PYTHONIOENCODING=utf-8`，实机对照验证修复后收到 75 次实时坐标更新；同时修复 `gacha_ocr_scanner.py` 抓帧失败时被完成事件覆写错误的逻辑。
   - **`[22:26]` 实机抽卡时间格式与委托真实路径对齐**：`gacha_ocr_scanner.py` 适配实机历史页仅精确到分钟（无秒数）及全角点/间隔点分隔符，连续页保留同分钟记录并校准实机下一页坐标（实机第 1、2 页各识别 5 条）；`resource_updater.py` 与 `lib.rs` 注入 `PYTHONIOENCODING=utf-8`、校验独立委托页标题防大世界任务追踪误判、改走 `Esc` 菜单与真实路径（往厄残影在「地区委托」、体力在「日常委托」右上角、蓝金晶钥石在「星协集会 → 危机讨伐」）、排除体力数值 `+` 号，实机在地区委托界面已稳定读出往厄残影 `3/3`。
   - **`[22:40]` 抽卡 OCR/JSON 跨通道分钟级去重与自动刷新**：`db.rs` 新增 `merge_gacha_ocr_records`（按 `[minute, minute+60)` 窗口计数避免与 JSON 导入记录重复），`gacha_ocr.rs` 上报精确的「新增 / 去重」统计与异常提前退出状态，`GachaAnalyzerView.tsx` 新增 `scanUidRef` 与 `recordsRevision`，采集结束后自动切回并刷新目标 UID 记录。
6. **试报计数修正与左下角诊断日志 / 侧边栏折叠**
   - 修正 `trigger_test_star_alert`（Rust + 前端），确保点击特殊奇波「试报」只播放提示音并弹出提醒横幅，不再写入 `star_detections` 或增加「今日发现」计数。
   - 新增全窗运行日志页面 `src/modules/LogsView.tsx` 并在 `Sidebar.tsx` 左下角加入「日志」（带未读错误数红点徽标）、「设置」与「收起侧边栏」折叠/展开按钮；`App.tsx` 统一监听全部模块事件与全局异常并自动归档至 `useAppStore` 日志流（支持 500 条滚动缓冲、按级别/模块筛选、关键词搜索、一键复制与导出诊断包）。

7. **2026-12-09 至 2026-12-10 的后续修改**
   - 抽卡 OCR 接入五池遍历、按池提交、JSON 与 OCR 次数合并和流水刷新。22:59 的末页回读方案见 `UPDATE_LOG.md`，当前代码行为及待验收项以第 3.3 节和第 5 节为准。
   - 体力日程加入恢复倒计时校准、六类游戏界面识别和按字段裁剪。打开委托后先等 2.5 秒、最多 25 秒，其他切页和体力详情先等 1.5 秒、最多 12 秒。连续确认两次再继续，超时保留已读数据。
   - 外置地图增加「弗利斯新扫图路线」和「新芽山谷新扫图路线」。`scan-routes.json` 记录图片裁切区域和地图坐标，界面及导出共用裁切逻辑。
   - 奇波循环配置启用 `active_slot`，以右侧队伍编号确认角色，修正卡在第 1 号角色切换确认的问题。继续运行会读取既有断点。

---

## 7. 开发、构建与测试命令

> 工作目录：`g:\antigravity\AzPrTools`（Windows PowerShell 5.1 环境，命令分隔请用 `;` 勿用 `&&`）

```powershell
# 启动完整桌面开发环境（Vite 热更新 + Rust 自动编译）
# 或直接双击根目录：启动APtools.cmd
npm run tauri dev

# 前端类型检查、单元测试（13 项）与生产构建
npm run lint
npm test
npm run build

# Rust 后端单元测试（7 项，注意：运行前先关闭 tauri dev 以免 target 目录文件锁阻塞）
$env:PATH = "$env:USERPROFILE\.cargo\bin;$env:PATH"
Set-Location src-tauri
cargo test --quiet

# Python Sidecar 语法校验
G:\python3.13\python.exe -m py_compile engine\live_tracker.py engine\star_watcher.py engine\stamina_watcher.py engine\resource_updater.py engine\gacha_ocr_scanner.py engine\auto_task_runner.py engine\kibo_loop\azpr_kibo_runner.py
```

### 最新一次全量回归结果（2026-12-09）
- `npm run lint` (`tsc --noEmit`)：**0 错误**
- `npm test` (`vitest run`)：**4 文件 / 13 测试全通过**
- `npm run build` (`vite build`)：**构建成功**（主包 `115.61 KB gzip`，`GachaAnalyzerView` 懒加载 `163.29 KB gzip`）
- `cargo test`：**7/7 单元测试全通过**
- Python 引擎：`live_tracker.py` 双引擎启动 0 报错；`stamina_watcher.py`、`resource_updater.py`、`gacha_ocr_scanner.py` WinRT OCR 合成图全命中；`kibo_loop` Playbook 与 Checkpoint 校验通过。

---

## 8. 给接手 AI 的重要避坑与协作提示

1. **Windows 64 位 Python `ctypes` 陷阱**：任何调用 `OpenProcess`、`EnumWindows`、`QueryFullProcessImageNameW` 的 Python 脚本，**必须**显式声明 `KERNEL32.OpenProcess.restype = wt.HANDLE` 及全部 `argtypes`，且在文件顶部调用 `SetProcessDpiAwareness(2)`，否则在 2K 缩放屏与 64 位句柄下会静默失败或坐标偏移。
2. **PowerShell 5.1 + WinRT OCR 陷阱**：
   - PowerShell Worker 顶部必须显式设置 `[Console]::InputEncoding` 和 `[Console]::OutputEncoding` 为 UTF-8，否则中文文本传回 Python 会触发 `UnicodeDecodeError`。
   - WinRT `SoftwareBitmap` 与 `IRandomAccessStream` 必须在 `finally` 中 `Dispose()`，且临时 PNG 需轮换文件名避免短暂文件锁冲突。
   - 中文 `zh-Hans-CN` 识别器常把日期中的 `-` 识别成汉字 `一` 并在两位数字间插入空格（如 `2026 一 12 一 01 1 5 ： 29 ： 40`），正则必须兼容；对孤立的 1~2 位数字（如晶钥石数量）可在白底黑字裁剪图左侧拼接 `QTY:` 锚点文字激活识别器。
3. **Sidecar 诊断与编码原则（最高优先级）**：
   - Rust 拉起任何 Python Sidecar 时，禁止使用 `.stderr(Stdio::null())`，且**必须**附加 `.env("PYTHONIOENCODING", "utf-8")`（`tracker.rs`、`gacha_ocr.rs`、`lib.rs` 已补齐；**`auto_task.rs` 已补齐，`stamina_watcher.rs` 和 `star_watcher.rs` 尚待补齐**，否则中文 Windows 默认 GBK 输出会导致 Rust 读流在第一条中文消息处直接退出）。
   - OCR 抓帧失败必须以 `error` 结束，保留失败页与累计采集量，不得被 `done` 覆盖。
   - 日常委托更新需区分大世界任务追踪与委托页独立标题；真实抽卡历史时间戳仅精确到分钟，日期分隔符可能识别为全角点或间隔点。实机委托入口在 `Esc` 菜单：往厄残影在「地区委托」卡片显示剩余次数，体力在「日常委托」右上角，蓝金晶钥石在「星协集会 → 危机讨伐」。
   - 后续所有改动建议同步追加到根目录 `UPDATE_LOG.md`。
4. **不要破坏现有数据兼容**：修改 SQLite 表结构时请递增 `schema_version` 并编写幂等 `ALTER TABLE` / `UPDATE` 迁移，保留用户本地 `azprtools.db` 与 `engine/kibo_loop/奇波进度.json` 中的历史数据。
5. **推荐优先迭代方向**（按实机反馈优先级排序）：
   - **补齐其余两个 Sidecar 的 `PYTHONIOENCODING=utf-8`**：`stamina_watcher.rs`、`star_watcher.rs`。
   - **实机核对抽卡全池采集**：自动导航已使用前台点击及画面确认，失败可手动切页。仍需确认五池自动切换、翻页、分钟级次数合并和实际入库，并对齐用户要求的末页到首页采集方向。
   - **实机核对一键更新**：用大世界起点验证 Esc 到危机讨伐全过程、加号弹窗的恢复计时以及体力和周本数据入库。
   - **实机核对奇波循环续跑**：从「汐变圜影 III」继续原进度，观察角色切换、技能反馈、计数与下一批换装。
   - **补全「地图 Boss (`map_boss`)」真实逻辑**与**奇波图鉴 ↔ 奇波循环进度双向联动**。

### [2026-12-12 17:37] 一键家园收菜与涨价出售

- 收菜处理收获物品弹窗。HomeQuickSection 与 home_task.rs 将出售排在收菜后，使用 home_quick.py 的前台和暂停检查。
- sell_runner.py 使用 home_loop/price35.npy 校验同一卡片的上箭头与 35%，仅选择名称含腿扒千层或暖洋洋炖菜的全品质料理。最大模式下每次补位后重扫完整四行，核对栏位和预计收入，尝试开启涨幅排序再扫。
- 两张用户截图、tools/home_sale_replay.py 的 17:28:39 录像、原家园回放、npm run build 和 cargo check --offline 通过。回放模拟输入，排序后沿用原帧，未验证实际排序和实机交易。无新增依赖。

### 2026-12-12 自动任务悬浮提示与默认出售

- auto_task.rs 统一显示任务悬浮框，home_task.rs 接入启动、日志和结束事件，lib.rs 阻止家园运行时另起自动任务。
- sell_runner.py 保留菜名、同卡 ↑35% 和待售栏位检查，点击采用游戏默认数量，取消最大模式、数量、单价和收入识别。HomeQuickSection 已同步说明。
- cargo check 通过。tools/home_sale_replay.py 遮挡数量、单价、收入和模式后离线回放通过。尚未实机验证悬浮窗及交易。

### 2026-12-12 家园任务按实际布局查找

- home_quick.py 和 homestead_buildings.py 先扫描生产建筑列表，再按列和滚动偏移去重、重新定位孵化桩及磨坊。派驻保持 15 只总上限，优先分配后按现有岗位补足。
- mill_runner.py 和 home_loop/mill.npz 匹配磨坊图案、产物名和生产按钮，多座磨坊共用清单。home_task.rs 从 home_quick.py 启动磨坊。收菜扩大图标搜索范围，背包与小铺支持滚动查找。
- tools/home_layout_replay.py 使用孵化和磨坊两段录像模拟多排、换位及滚动。家园、出售回放和派驻自测通过。仍按 16:9 四列生产建筑布局设计。真实滚动、生产结果和其他账号未实测。
