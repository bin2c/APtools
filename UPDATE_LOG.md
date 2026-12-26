# 更新记录 UPDATE_LOG

## 更新历史

### 2026-12-26 v0.2.19 Windows 与分辨率兼容性

- 主窗口按显示器工作区、任务栏和 DPI 调整尺寸，小屏或高缩放时同步缩放界面。
- 修复窗口尺寸取整导致接近 16:9 的画面被拒绝的问题。固定坐标任务仍建议使用 16:9 或带居中黑边的 16:9 画面。
- 修复 GDI 抓屏时位图占用和不完整帧问题，单次抓屏失败后其他窗口可重新尝试 WGC。
- 改进直接启动游戏时的进程独立性，系统限制时保留原有启动方式。

- 验证通过：Python 155 项（含 13 个 Windows build 模拟、分辨率与增量），Rust 45 项（另 2 项联网测试忽略，含 11 种桌面 × 7 档 DPI 的布局计算），TypeScript 无错误。本机 Win11 22631 隐藏测试窗口 GDI 取帧尺寸通过 960×540、1366×768、1920×1080、3440×1440、3840×2160。
- 待实机：Win10/LTSC 与其他 Win11 版本、跨屏拖动和 DPI 切换、后台子会话启动游戏、原生非 16:9 游戏界面 OCR 与点击、运行中客户端升级重启。未宣称全版本实机通过。

### 2026-12-25 v0.2.17 正式发布（修复中文 Windows 下后台子会话宿主编译失败与错误信息被吞）

- **修复「后台子会话」一键启用/启动时提示 `编译子会话宿主失败：` 并弹出 `UnicodeDecodeError: 'utf-8' codec can't decode byte ...` 的问题**：
  - `engine/child_session/manager.py` 的 `ensure_host_exe()` 调用系统自带 `csc.exe` 编译 `ChildSessionHost.cs` 时显式传入 `/codepage:65001`：源码为无 BOM 的 UTF-8，不再依赖系统 ANSI 代码页（中文 Windows 默认按 GBK 解读，会把中文常量误报为 `CS1010: 常量中有换行符` 导致编译失败）；
  - csc 输出改为按原始字节捕获，再由新增的 `_decode_console_output()` 依次尝试 `mbcs` / `utf-8` / `gbk` 解码，退出码非零时错误信息带 `csc 退出码 N` 与真实编译错误详情，不再在 `PYTHONUTF8=1` 下读线程解码失败而只显示空错误；
  - `engine/automation/tests/test_child_session.py` 新增 2 个回归用例（GBK 字节解码、强制 `/codepage:65001` 且失败时回传真实错误详情）。
- 测试情况：`python -m pytest engine/automation/tests/test_child_session.py -q` ✅ 8 passed（含本机真实 csc 编译）；`python -m py_compile` 修改的 Python 文件 ✅。


### 2026-12-25 v0.2.16 正式发布（修复 Windows 10 图鉴/自动任务抓屏崩溃、更新器 PowerShell 失败兜底与诊断）

- **修复 Windows 10 上所有 WGC 抓屏路径初始化失败**（“图志扫描异常：…Toggling the capture border is not supported by the Graphics Capture API on this platform.”、“自动打 Boss 异常：…”等）：
  - 新增 `engine/wgc_compat.py`（`wgc_capture_options()`），按系统 build 号决定是否显式覆盖 `draw_border`（需 Windows 11 22H2 / build 22621+）与 `cursor_capture`（需 Windows 10 2004 / build 19041+）；旧系统传 `None` 沿用系统默认值，不再让 `windows_capture` 在会话创建阶段抛错；
  - 统一替换 7 处写死的 `WindowsCapture(..., cursor_capture=False, draw_border=False)`：`engine/gacha_ocr_scanner.py`（图鉴助手 / 增量更新）、`engine/auto_task_runner.py`、`engine/star_watcher.py`、`engine/live_tracker.py`、`engine/stamina_watcher.py`、`engine/home_runner.py`、`engine/automation/backends/capture_hub.py`；Windows 11 22H2+ 行为保持不变；
  - 新增回归用例 `engine/automation/tests/test_wgc_compat.py`（4 个 build 区间断言）。
- **软件更新器：PowerShell 下载失败时给出退出码诊断，并自动回退系统 curl.exe**：
  - `src-tauri/src/updater.rs` 的下载错误改为 “PowerShell 退出码 N（0xXXXXXXXX）：<原因>”，不再只显示笼统的“下载失败：PowerShell 执行失败”，便于区分 0xC0000022（被安全软件/策略拦截）、0xC0000135（缺依赖）、0xC0000005（崩溃）等；
  - PowerShell 无法启动、非零退出或空输出时自动改用 Windows 自带的 `curl.exe` 重新下载同一更新包，同样校验大小与 SHA256 并上报下载进度；两种方式都失败时同时给出两条失败原因；下载超时不回退；
  - `src-tauri/Cargo.toml` 增加已随依赖树缓存的 `sha2 = "0.11"`，用于 curl 兜底下载后的本地 SHA256 校验。
- 测试情况：`python -m pytest engine/automation/tests/test_wgc_compat.py -q` ✅ 4 passed；`python -m pytest engine/automation/tests/test_capture_hub.py engine/automation/tests/test_wgc_compat.py -q` ✅ 12 passed；`python -m py_compile` 修改的 8 个 Python 文件 ✅；`python -c "import ..."` 修改的 6 个引擎模块导入 ✅；`cargo check --offline`（src-tauri）✅；本机（Windows 11 build 22631）实测 `curl.exe -L --fail --silent --show-error --retry 3 --retry-delay 2 --connect-timeout 30 -o test.apdelta.zip <v0.2.15 的 delta 直链>` 退出码 0、SHA256 `703a085773ab0e621fb6c8f90287f1097d0c095ed4a6baf3f79e65025fcbc75e` 与 `version.json` 一致 ✅。Windows 10 真机抓屏与“PowerShell 被拦截 → curl 兜底”路径仍需在旧系统/受限机器上验证。

### 2026-12-25 v0.2.15 正式发布（原生后台子会话独立模块、直启游戏本体、任务总结报告、星彩日历扫图/刷闪区分、UI 全面精简、路线自优化与 3 段拆分）

- **独立一级模块「后台子会话」+ 一键启用方案 + 完成后自动退出子会话 + 完整任务总结报告**：
  - 侧边栏新增独立模块 **「后台子会话」**，拆分为 **启用 / 环境检测与修复 / 子会话日志 / 使用说明** 4 页，内置「一键启用并启动子会话」（自动串联 7 项环境检测 → 自动一键修复 → 启用子会话权限 → 启动独立桌面并自动打开 APtools）；
  - 修复跨会话启动 APtools `0xc0000142` 应用错误（切换为 Session-0 `SYSTEM` 一次性计划任务 + `WTSQueryUserToken` + `TokenLinkedToken` + `CreateProcessAsUserW`），补齐「弹出 APtools / 显示鼠标 / 只读 / 小窗 / 独立置顶 / 全屏悬停条 / 静音 / 注销子会话」与不看小窗的实时后台日志监控；
  - 任务队列与全部单项自动任务均新增 **「子会话完成后自动退出」**（安全校验仅在子会话中触发，绝不误退主桌面），并在任务结束后自动写入 **完整总结报告**（实际运行、已完成、未完成、总用时、较上次缩短耗时、路线自我优化具体段落与路点明细）到运行日志与持久化子会话日志。
- **游戏一键直启本体（告别「请用启动器启动游戏」弹窗）**：
  - `window_mgr.rs`、`child_session.rs` 与 `manager.py` 统一自动解析 `AzurPromilia.exe` / `AzurPromiliaJP.exe` 并在主窗口与后台子会话中自动附加 `-start=azurpromilia_launcher` 参数，点击「启动游戏」直接进入游戏客户端；下拉菜单仍保留官方启动器方便版本更新。
- **星彩日历区分「扫图」与「刷闪完成」+ 抽卡全池重扫防卡死**：
  - 星彩日历每日表格与底部快照图库新增 `全部 / 扫图 / 刷闪完成` 区分与筛选，刷闪结果在卡片说明与大图预览明确标注 **`刷闪完成`**；
  - 修复抽卡分析「全池完整重扫」卡住不动问题（最小化前先聚焦游戏窗、修正静态页 2s 过期与 32ms 点击驻留、`page_turn` 自动 2.6s 重试并展示明确错误提示）。
- **全局 UI 精简重排（告别透明桌面重影，全站清理冗余小字）**：
  - 回归清爽高对比实色科技表面，重构顶栏双行结构、侧栏三层分区、首页 8:4 主工作区与 14 个页面布局，全面清除冗余说明小字。
- **原生后台子会话底层与早期功能（并入 v0.2.15 发布）**：
  - 开启 `src-tauri/tauri.conf.json` 主窗口 `transparent: true`，并在 `src-tauri/src/window_mgr.rs` 接入 Windows 11 原生 `DwmExtendFrameIntoClientArea` + `DWMWA_SYSTEMBACKDROP_TYPE (DWMSBT_TRANSIENTWINDOW)` + `DWMWA_WINDOW_CORNER_PREFERENCE` + `DWMWA_USE_IMMERSIVE_DARK_MODE`，配合半透明 CSS 玻璃令牌，让桌面壁纸与底层窗口真正透过 APtools 形成磨砂玻璃透视感，切换浅/深主题实时同步；
  - 新增原生 Windows 子会话宿主与管理器 `engine/child_session/ChildSessionHost.cs` + `engine/child_session/manager.py`（零第三方软件，基于系统自带 `mstscax.dll` 的 `MsRdpClient9NotSafeForScripting` + 实测校准的 `IMsRdpExtendedSettings` `ConnectToChildSession=true` + 系统自带 `.NET 4.x csc.exe` 自动编译），配套 `src-tauri/src/child_session.rs`、`src/services/childSessionBridge.ts` 与 `src/modules/autotask/ChildSessionPanel.tsx`（入口位于「自动任务 → 编排与配置 → 后台子会话」及 `Ctrl+K`），支持环境体检、一键启用/启动/断开子会话、分辨率切换、置顶画中画小窗及在子会话内直接拉起游戏与 APtools。
- **自动跑图自动记录地图覆盖度 + 清理游戏数据冗余小字**：
  - `engine/automation/core/star_markers.py` 新增 `append_map_coverage_stroke()`，并在 `engine/automation/runner.py` 跑图/刷闪主循环中按移动距离（≥45 画布单位 / ≥2s）自动将飞行轨迹写入 `aptools.db` 的 `map_coverage`；`MapAssistantView.tsx` 检测到今日覆盖数据时自动开启覆盖层并每 4 秒同步刷新，切去地图助手即可直观检查跑图覆盖完整度；
  - 清理 `HomesteadPanel.tsx`（去掉 9 工种按钮上的 `T0 N 只` 与奇波名小字及右侧大段说明）、`MountPanel.tsx`（去掉顶部三段口径说明与页脚说明）与 `MechanicsPanel.tsx` 冗余说明文字。
- **修复弗利斯多蛋巢穴重复刷屏（63 条 → 20 条）与低分单帧误报**：
  - 修复 `engine/automation/core/star_markers.py` 中 `_marker_group()` 在同屏 2～3 颗蛋（`screenCount >= 2`）时错误把去重半径从 `650` 缩回 `120`，导致飞过一个 2～3 蛋巢穴每 4 秒就重复记一遍（单巢爆出 10～16 条）的问题；同时新增同游戏日空间去重（`450` 画布单位），同一天绕回同一蛋巢不再重复入库；
  - 收紧 `engine/automation/perception/egg_marker.py` 匹配阈值（`0.80→0.84`、单帧免复核阈值 `0.92→0.96`），降低城内亮金图标单帧误报。
- **磨砂玻璃科技视觉升级 + 全屏铺满加大字号 + 任务队列独立参数与 04:00 定时自动触发**：
  - 升级 `src/styles/index.css`、`Sidebar.tsx`、`GlobalTopBar.tsx`、`HomeDashboardView.tsx`、`AutoTaskView.tsx`：打造冷青/蓝紫环境微光下的通透磨砂玻璃表面（`backdrop-filter: blur(18–26px)` + 顶部折射高光），全局基准字号提升至 `14.5px`，移除窄居中容器让首页与自动任务启动台 100% 全宽撑满窗口；
  - 升级 `taskQueueConfig.ts`、`taskQueueRunner.ts`、`TaskQueuePanel.tsx` 与 `App.tsx`：队列每个条目拥有独立参数（可同时添加「新芽山谷·全图」与「弗利斯城邦·全图」两条不同跑图任务，或不同地图的「奇波对决」、不同刷闪路线/轮数，行内直接切换）；新增全局后台定时调度器，支持设置 `04:05`（4 点日常刷新后）每天/单次自动触发队列并显示实时倒计时。
- **全站 UI 精简重塑为「精密科技风（Light/Dark 双套重做）」+ 自动任务「分类启动台 + 全宽聚焦」+ `Ctrl+K` 全站直达**：
  - 重构 `src/styles/index.css` 浅/深两套视觉令牌：去掉冗余背景色团、装饰性玻璃重影与套娃卡片，统一为冷白石墨/深石板精密表面、`1px` 利落结构线与电光蓝青高亮，支持标题栏一键切换浅/深主题；
  - 新增全局 `Ctrl+K` 快速直达面板 `src/components/CommandPalette.tsx`（顶栏内置搜索入口），支持中文与拼音首字母 1 秒直达任意页面、任意具体自动任务与快捷系统操作；
  - 彻底重构 `src/modules/autotask/AutoTaskView.tsx`：移除令人眼花的左侧 10 项竖排二级侧栏，改为按「探索与讨伐 / 家园与育成 / 编排与配置」3 组清晰排列的启动台卡片（支持实时关键词过滤与运行中绿点直达），点进具体任务即进入 100% 全宽聚焦模式，顶部仅保留面包屑与同组轻量快切条；
  - 精简重构 `Sidebar.tsx`（重构为「核心工具 / 养成资料 / 底部系统」清晰分组，把「自动任务」提至首位）、`GlobalTopBar.tsx`（压紧顶栏高度、收拢「试报提示音」至星彩弹层）及 `HomeDashboardView.tsx`、`KiboDuelPanel.tsx`、`DispatchPanel.tsx`、`SilverFarmPanel.tsx`、`HomesteadCapturePanel.tsx`、`AutoCombatPanel.tsx`、`TaskQueuePanel.tsx`，砍除大段冗长说明与嵌套卡片，界面清爽直达。

- **新增「自动奇波对决（实录 1080p 全流程精校 + 万能 XXXm 追踪跑路）」模块（已接入自动任务）**：
  - 新增 `engine/kibo_duel_runner.py`、`src/modules/autotask/KiboDuelPanel.tsx`，并接入 `AutoTaskView.tsx`、`engine/auto_task_runner.py` 与 `src-tauri/src/auto_task.rs`；
  - 按实录 1080p 全流程完成全部 9 类画面归一化精校（离线实录帧 100% 识别命中）：开战前支持选择目标地图（弗利斯城邦 / 新芽山谷 / 夏露露村 / 当前地图），启动即按 `M` 自动切入所选地图（必要时自动调用跨地图传送进入目标区域）→ 点左下角「奇波对决」→ 自动识别左侧 9 个档位（选中态与未解锁锁头 🔒），严格从第 1 档起按顺序逐档检查，以绿色对勾 `✓` 为准挑选第一个未打勾 NPC 并点击「传送」（本档全绿勾自动切下一档，至未解锁档位止）→ 落地远距离自动追 `XXXm` 悬浮追踪标，若传到 NPC 身边无米数则自动 360° 环视锁定头顶「对决」圆形图标（`engine/markers/kibo-duel-head-badge.png`）步行靠近 → 按 `F` 自动选中未通关难度（`I/II`）确认 → 点「开始对决」→ 选首发奇波 → 对决场内每隔 10 秒自动识别并点击「👍 推荐」卡片（`engine/markers/kibo-duel-recommend-pill.png` 多角度匹配 + OCR 兜底）再按数字键 `1` → 结算页点「退出挑战」续下一位。
- **新增「AI 自定义跑图 / 刷闪路线」系统（规范文档 + 一键复制给任意 AI + 容错粘贴预览 + 直接保存开跑）**：
  - 新增规范文档 `docs/AI_ROUTE_SPEC.md`（内置新芽山谷 / 弗利斯 / 夏露露村全部 26 个真实传送点 ID 与落点坐标、跑图/刷闪分段字段规范与输出规则），可直接发给 DeepSeek / ChatGPT / Claude / Kimi / 豆包 等任意 AI；
  - 新增 `src/modules/automation/aiRouteCodec.ts` 与 `AiRouteModal.tsx` 并接入 `AutomationView.tsx` 顶栏「**AI 自定义路线**」入口：支持在地图上点选参考坐标自动带入提示词、一键复制规范发给 AI、直接粘贴 AI 完整回复（自动提取 Markdown 代码块、容错去注释/尾随逗号、中文传送点名自动匹配真实 `teleportId`、中文模式/动作自动标准化、冲突 ID 自动重命名），右侧同步渲染真实大地图路线预览，出错可一键复制纠错提示发回 AI，保存后立即可在跑图 / 刷闪页直接开跑。
- **全面吸收蔚蓝助手核心工程方案（统一失焦遮挡协调层、失败现场自动截屏留证、传送重叠精确选行、图鉴联动刷技能动态减轮、全局转向标定与状态色悬浮条）**：
  - 新增 `engine/automation/core/runtime_guard.py`：提供统一的 `ForegroundInterruptionGuard`（失焦/弹窗遮挡自动释放全部按键、等待恢复后强制重采样新帧）与 `FailureScreenshotStore` + `enforce_retention()`（传送/任务异常自动留存带水印的现场 JPEG 截图，并自动按 7 天 / 128 MiB 上限轮转清理日志与失败截图，永不触碰数据库）；
  - 升级 `engine/automation/core/teleport_v2.py`：新增 `select_overlap_row()`，当目标信标与委托/任务/奇波图标重叠弹出列表时，同时扫描固定右侧与点击点周边动态 ROI，优先精确匹配目标名并在存在唯一可传送锚点时智能代选，失败时自动留存现场截图；
  - 打通 `engine/skill_sync.py` 与 `engine/kibo_loop/`（`azpr_kibo_runner.py` / `roster.py` / `loop.py`）：刷奇波技能自动直读本地 `aptools.db` 的 `kibo_progress_v4`，自动跳过已毕业（50/50）奇波，并按本组剩余最大次数（含同组同名奇波并行换算）**动态缩减本批刷取轮数**，完成即刻更新内存跳过新毕业奇波；
  - 新增 `engine/automation/core/turn_calibration.py` 并在 `shiny_modes.py` 接入全局鼠标转向灵敏度（`deg_per_count`）EMA 持久化标定；升级 `src/modules/hud/TaskHudOverlay.tsx` 悬浮条实时状态色（蓝=运行中、红=已暂停/失焦、黄=恢复/脱困/重试、琥珀金=发现星彩）。
- **奇波图鉴扫描全面吸收「底栏动态定位 + 未解锁/已毕业零点击跳过 + 详情页底栏连续直滑」三项提速方案**：
  - `engine/kibo_codex_scanner.py` 新增分辨率自适应（1080p/2K/4K 通用）的 `detect_bottom_strip_cards()` 与 `read_visible_strip_cards()`：通过底栏米白卡片边缘实测每张可见卡的真实中心点 `centerX`（告别固定步长偏移与 `retry=1`），并依据右上角青色徽章像素占比（`<= 0.06`）对明确未解锁的奇波直接 **0 点击入库跳过**；增量更新模式下对已毕业奇波（`skip_set`）同样 0 点击直接越过，同时保留 `NO.12/12A` 变体防误跳护栏；
  - 新扫与增量扫描在详情页从 `NO.1` 起直接沿底栏平滑拖拽连续扫（拖动无位移自动滚轮兜底），彻底省去 27 次反复展开/收起「图鉴选择」面板动画，仅当出现异常或目录缺漏时自动回退面板复核，兼顾极速、全分辨率、实时断点与全字段采集。
- **删除新芽山谷旧「幻蝶×影蝠定向路线 #1」并补全角色图鉴「源千代」周本素材**：
  - 从 `engine/automation/config/routes.json` 与本地运行配置移除冗余的 `xysg_target_01`（幻蝶×影蝠定向路线 #1，保留蝴蝶灭族刷闪路线）；
  - 按星原档案室（`promilia.wiki`）客户端实装数据在 `src/data/characterMaterials.ts`、`public/character-materials.json` 与 `src/data/characterGuides.ts` 中补全 **源千代（`104001`）** 的往厄残影周本素材：**林间的迷梦 ×24（双翼之舞）** 与总计尤尼 ×584,000。
- **星彩图标识别新增「28×32 灰度结构 + 边缘锐度 + 亮度跨度」二次复核（彻底拦截路边紫花/黄土误报）**：
  - 修复 `engine/automation/perception/star_service.py` 与 `engine/star_watcher.py` 仅靠归一化颜色相关导致路边淡紫野花叠黄土小路也能打分超过 `0.84` 误报的问题：在 `StarcolorMarker` 内置 `verify_patch()`，对所有高分候选框直接核对与星彩模板的灰度结构相关（`gray_ncc ≥ 0.30`，野花为 `-0.08`，10 张真星彩含 98m 远景与小地图图标均为 `+0.56~+0.76`）、边缘锐度（`grad_p90 ≥ 95`，野花 `61`、真图标 `122~289`）与亮度动态跨度（`v_span ≥ 36`，野花 `29`、真图标 `48~62`），同时自动跳过滤掉的伪峰值，确保紫花既不会误报也不会遮挡同屏真星彩；11 张历史实测截图回归 **10/10 真星彩全保留、1/1 紫花误报全拦截**。
- **奇波图鉴换行首卡即时入库修复 + Boss/变体星结解析 + 抽卡顶栏明确拆分「增量补扫最新 / 全池完整重扫」**：
  - `engine/kibo_codex_scanner.py` 新增 `confirm_row_first()`：进入详情页首卡（`NO.1`）以及每次展开面板切换新行后，不再等点完第 2 张卡才后台落盘，而是趁当前画面仍在首卡时立即同步 `flush()` 写入并刷新悬浮框进度；若因切页/关面板右侧任务栏尚未淡入完成导致首次未读清，则在原地自动补抓一帧重读（彻底修复 `NO.1` 与换行首卡漏记及 1 卡延迟感）；
  - `parse_star_bond_bar()` 支持 `x/1`～`x/5` 通用星结目标（修复帕莫拉等 `1/1` 特殊奇波被误判为未读清的问题），微调条形卡点击稳定时长与首次等待阈值（`1.10s`）以降低无谓重试；新增回归测试验证首卡原地重试与先入库再切第 2 卡；
  - `src/modules/gacha/GachaAnalyzerView.tsx` 顶栏在已有本地记录时拆分为「**增量补扫最新**」与「**全池完整重扫**」两个独立按钮（无歧义，想从头扫完所有卡池直接点「全池完整重扫」），并清理历史误识别脏数据；
  - `src/types/gacha.ts`、`gachaAnalyzer.ts`、`GachaCharts.tsx` 将限定池与常驻池大保底统一修正为 **90 抽**（新手池保持 50 抽），与游戏内剩余保底完全对齐；`engine/gacha_ocr_scanner.py` 在增量补扫模式下自动跳过一次性新手池（`新手观测`），全池完整重扫时仍保留扫描。
- **设置页新增「游戏数据热更新」统一入口 + 游戏数据页补充 NGA 讨论外链**：
  - `engine/wiki_data_refresh.py` 与 `src-tauri/src/wiki_data.rs` 扩展星原档案室（`promilia.wiki`）并发热更新能力，除角色/灵子、装备、奇波图鉴与头像（缺图自动回退 BWIKI）外，直接从 `details/pet/{id}.json.gz` 同步**奇波家园能力值/天赋/牧场产物（`homestead-kibos.json`）**与**坐骑速度区间/骑乘技能（`mounts.json`）**；
  - `src/modules/SettingsView.tsx`（「更新与维护」页）新增「游戏数据热更新」卡片，支持**一键更新全部游戏数据**以及分项更新（1. 角色图鉴、2. 装备图鉴、3. 奇波全套含家园与捕捉点、4. 坐骑数据），更新后家园/坐骑/图鉴面板立即热重载生效；
  - `src/modules/gamedata/GameDataView.tsx` 顶栏新增「**NGA 机制导论帖**（`tid=47985685`）」「**NGA 家园数据帖**（`tid=48013187`）」外链及页内一键更新按钮。
- **奇波图鉴与抽卡采集引擎全面提速降错（内存级 RapidOCR Batch + 翻页并行流水线 + 星彩日历去重）**：
  - **奇波图鉴（`resource_updater.py` / `kibo_codex_scanner.py` / `KiboCodexView.tsx`）**：
    - `BoxOcrWorker` 改为优先使用内存级 ONNX `RapidOCR`（彻底告别 PowerShell WinRT 每框写盘，并新增 `recognize_batch` / `recognize_fast_line` `rec-only` 批量推理接口）；
    - `inspect_detail_frame` 将原每卡 10~13 次串行 OCR 重构为「单次 5 框 Batch 推理 + 按需精修」，高置信度星结奖励 1 次直出（不再无条件 3 倍率重复投票），未解锁卡片直接短路跳过；
    - 切卡等待 `_read_changed_card` 改为亚毫秒级像素差分先判翻页与停稳，再做快速标题校验，并接入 `kibo-catalog.json` 自动纠正偶发奇波名错字；已有进度时前端默认优先切「增量更新（自动跳过已毕业奇波）」。
  - **抽卡采集（`gacha_ocr_scanner.py` / `GachaAnalyzerView.tsx`）**：
    - 升级 `read_history_rows_fast`：合并 `quick_tier` / `gray_three` / `clearly_blue` 让全部三星记录免读名称，放宽不合理的 `0.95` 死阈值并在 1~2 行偶发漏读时仅对该行做局部双格精修，不再因单行波动丢弃整页回退 2560px 慢扫；
    - 全量与增量采集接入 `ThreadPoolExecutor` 翻页动画与后台 ONNX 识别双线程并行流水线，缩短点击/抓帧节流空等，且中途偶发异常时先保存本池已核验的全部页面绝不白跑；快速统计模式改为 16 格批量推理；前端抽卡页支持直接拖放 `.json` 备份导入。
  - **彻底摆脱外部第三方地图工具依赖 + 地图「清除标记 / 清除本区」支持 `Ctrl+Z` 撤销回退**：
    - 移除定位引擎 `engine/live_tracker.py`、`src-tauri/src/window_mgr.rs`、`src/utils/routeCodec.ts` 与 `tools/` 全部旧第三方地图依赖与命名，定位完全走自研原生 Terrain 引擎，底图切片与 POI 传送点改为直连星原档案室（`promilia.wiki/interactive-map/`）自动同步，并在设置页「游戏数据热更新」新增「5. 地图底图与传送点」更新项；
    - 外置地图助手 `MapAssistantView.tsx` 与 Rust 侧 `restore_star_map_markers` 新增统一 `Ctrl+Z` 撤销栈，点击「清除本区」「清除标记」「清空手绘」后按 `Ctrl+Z`（或点撤销按钮）均可一键完整恢复。
  - **自动扫奇波 / 自动扫抽卡 / 自动更新资源统一接入全局悬浮框提示**：移除 `kibo_codex_ocr.rs`、`gacha_ocr.rs` 与 `lib.rs` 中仅限主窗口被最小化才弹窗的限制，双屏或并排窗口下也会在游戏屏顶部稳定显示悬浮状态框并实时刷新已扫条数/页码，任务结束自动隐藏。
  - **星彩日历 CSV 原生导出 + 快照去重 + 路线自优化预爬升生效**：新增 Tauri 原生 `export_star_calendar_csv`（UTF-8 BOM 落盘至 `exports` 目录并自动打开文件夹，含每日抓取/发现总数、自动/手动数、星彩快照数、中文区域名与底部合计行）；修复 Windows `\\?\` 路径前缀导致 `star_calendar_snapshots` 双份重复的问题，并在 `ExplorerRouteTask` 接入优化器合成的 `opt_climb` 预爬升事件与进度感知防误超时。
- **两张自动录制全图拆分为各 3 条独立子路线 + 自动跑图界面重排（地图置顶预览 + 托管方式左移 + 运行日志下移）**：
  - `engine/automation/config/routes.json` 将两张大世界自动录制全图按地理区域均衡拆分为 6 条独立子路线（每条均绑定对应起始信标，开跑直接开图传送）：
    - **新芽山谷**：`hzr_xysg_part1`（路线 1·西区，灰石遗迹起，2 段 580 点）、`hzr_xysg_part2`（路线 2·北东区，幽湾白陵起，4 段 573 点）、`hzr_xysg_part3`（路线 3·南东区，残迹深涧起，3 段 889 点）；
    - **弗利斯**：`hzr_fls_part1`（路线 1·南区，终战之痕起，4 段 924 点）、`hzr_fls_part2`（路线 2·西区，缤纷巡游团起，2 段 622 点）、`hzr_fls_part3`（路线 3·北区，执言者祭坛起，2 段 783 点）。
  - `engine/automation/runner.py` 新增 `resolve_route_by_id()`，原生支持单条子路线或逗号串联多条子路线（如全选 3 条跑全图或任意勾选 1~2 条），按序无缝串联所有分段信标与轮数；`src-tauri/src/session_routes.rs` 自动合并缺失的内置新路线到老用户的 `routes.json`。
  - 前端自动跑图与刷闪界面升级（`TaskConfigPanel.tsx` / `SessionPreviewPanel.tsx` / `RouteMapPreview.tsx` / `AutomationView.tsx` / `subRouteCatalog.ts`）：
    - 左侧选择地图（新芽山谷 / 弗利斯）下方直接列出 3 条配色对应子路线，支持勾选任意子路线、一键「只跑」单条或「全选（跑全图）」，同时保留「自定义 / 其他路线」入口；
    - 原右下角「托管方式（运行方式检测）」整体移至左侧面板下方；
    - 原右侧上方「运行日志」下移至右侧下半区（与任务列表切换共存）；
    - 原「运行日志」位置新增交互式「路线地图预览」，高亮标注当前选中的子路线走向、起始传送点与实时坐标点，点击图例可直接勾选/取消子路线；任务队列同步适配多子路线串联执行与摘要展示。
- **自动跑图新增「山洞/封闭死角」低空深倒车脱困与即时传送切段（彻底告别进洞顶天花板死卡）**：
  - `engine/automation/tasks/explorer_route.py` 针对新芽山谷洞穴/岩顶等上方封闭场景升级脱困状态机：
    - 同一锚点（`18m` 内）连续 2 次爬升脱困均未脱身时，不再继续按 `SPACE` 顶山洞天花板，而是自动进入 `cave_retreat`（轻降 `CTRL` 0.40s + 持续 `2.20s` 纯 `S` 深倒车退洞口，全程零 `SPACE`）；
    - 若深度倒车后仍被困在封闭空间（同点累计 3 次脱困失败或同点连续 2 次节点超时），立刻停止撞墙并自动开图传送至下一段起点继续跑完剩余路线，不再耗死数分钟；
    - 脱困完成后强制保护 `3.5s` 且需平稳巡航满 `2.0s` 才允许执行 `altitude_debt_repay` / `low_altitude_trim` 压低高度，彻底避免刚爬出障碍 `0.8s` 就被 `CTRL` 压回洞口/树冠；
    - 节点超时跳过或山洞逃生时立即重置 `RouteSelfOptimizer` 采样上下文（绝不把超时跳点误学成有效绕障补丁），并给每段起点传送增加 1 次瞬时失败自动重试。
- **奇波蛋标记对齐星彩同款「单目标雷达半径去重 + 同屏多蛋分槽记录」**：
  - `engine/automation/core/star_markers.py`、`runner.py` 与 `auto_explorer.py` 为奇波蛋接入 `screenCount` 与 `EGG_RADAR_DEDUP_DISTANCE = 650.0`：飞过同一颗单蛋（`screenCount == 1`）时在 650 画布单位 / 60 秒内严格去重（重复帧不再入库也不再刷日志通知）；同一画面同时看到 2 颗及以上奇波蛋（`screenCount >= 2`）时按 `egg:` / `egg:2:` / `egg:3:` 独立分槽全部准确记录。
- **大世界飞行自动跑图统一升级为录制器同款「单循环节点巡航飞行内核」（`ExplorerRouteTask`）**：
  - 新增 `engine/automation/tasks/explorer_route.py` 并接入 `engine/automation/runner.py`，所有纯飞行扫图路线（`hzr_fls_full3`、`hzr_xysg_full3`、`fls_scan_*`、`xysg_scan_*` 等）自动切换至与 `AutoSegmentExplorer` 同源的单循环节点巡航内核：
    - 每段启动直接开图传至本段信标（0 次开机前定位，支持按段断点续跑）；
    - 自动将 2000+ 密录路点抽稀为 36 米平滑巡航节点（保留转角与端点），彻底告别密点回头打转与 `route_too_far`；
    - 彻底移除易冲突的历史 `FlightController` 451 条定时高度重放，只保留一套实时低空闭环（24m `CTRL` 轻降 `0.45s` + 爬升债偿还 + 连续 3 帧确认为地面 `mount` 才轻跳 `0.22s` 防亮背景误触发越飞越高）+ 三段式飞行脱困（`S` 后退 0.55s → `SPACE` 抬升 1.25s → `A/D+SPACE+转向` 0.80s）；
    - 节点到达半径扩至 `15.5m` 并支持擦过节点直接顺切下个节点（消除绕节点打转），1 秒滑动窗口净位移防小地图抖动假速度，悬停转向超过 `0.45s` 自动补 `W` 消除 `keys=[]` 悬停卡死；
    - 修复 `tp_fls_07`（缤纷巡游团·简易节点）等高亮背景传送点导致右下角坐骑图标被冲成 `unknown` 超时而跳过整段的问题：`MountController` 与 `ExplorerRouteTask` 在 `unknown` 时自动水平转视角复检，仍被亮景冲白时自动补按 `SPACE` 起飞并正常跑完该段；
    - 完整保留星彩/奇波蛋后台扫描、遇 Boss 强制下坐骑自动战斗续跑、失焦暂停顺延与 `RouteSelfOptimizer` 路线自优化。
- **修复自动跑图 3 级回传起点后 `height_action_failed`（`missed_event_not_replayed`）中断**：
  - `engine/automation/core/route_progress.py` `set_global_edge()` 同步清空目标点及之后的 `resolved` 集合，使重建后的 `FlightController` 能正常重放本段升降事件；
  - `engine/automation/core/flight_control.py` 普通跑图非关键（`critical=False`）升降事件掠过后改为标记 `skipped` 继续执行，不再因单次非关键 `descend` 终止整条路线；
  - `engine/automation/tasks/route_safety.py` 传送后清零上一段残留的 `_altitude_debt_sec` 与脱困计时器，防止起飞瞬间压回地面；
  - `engine/automation/core/route_optimizer.py` 排除 `low_floor_hop` 误触发自优化，且 `erase_loops()` 要求跳过弧长 ≥ `35` 才计为真实绕圈。
- **飞行脱困升级为三段式「先纯后退 → 再长按 `SPACE` 明显拉升 → 最后转圈绕出」**：
  - `engine/automation/core/navigator_v2.py` 与 `engine/automation/tasks/route_safety.py` 将原仅 `0.35s–0.65s` 的混合脱困升级为分阶段动作：先纯按 `S` 后退 `0.50–0.65s` 脱离树冠/岩壁碰撞体，再专心按住 `SPACE` `1.20–1.40s` 明显拉高，最后 `A/D + SPACE + 连续水平转向` `0.75–0.90s` 转圈绕出，并计入低空偿还债（过障平稳后自动 `W+CTRL` 回落）及路线自优化器。
- **自动跑图启动直接开图传送（跳过开机前小地图定位）**：
  - `engine/automation/tasks/auto_route.py`、`route_safety.py`、`route_context.py` 与 `runner.py` 改为启动自动跑图后不再先做小地图定位，直接打开大地图切区并传送至路线初始信标（若断点落在多段路线第 2 段及之后，则直接开图传送到该段起点信标并保留前序分段进度）；无固定 `startTeleportId` 的路线也自动回填首段/入口信标直接开图传送；同时保留定位超时自动切 `start_align` 兜底，彻底杜绝开机卡在「正在重新定位」。
- **自动跑图自我迭代与路线自优化（`RouteSelfOptimizer`）**：
  - 新增 `engine/automation/core/route_optimizer.py` 并接入 `auto_route.py`、`route_safety.py` 与 `runner.py`：
    - 跑图过程中自动监测卡顿、原地绕圈、1/2 级脱困与螺旋爬升动作，记录从卡顿前到成功突破障碍后的真实通过轨迹与爬升时长（遇传送跳过、失焦暂停、进战或定位跳变自动丢弃，绝不污染路线）。
    - 通过**环路消除（`erase_loops`）+ RDP 折线平滑 + 间距重采样**剔除无效绕圈，只保留真正成功通过障碍的干净绕行路径；飞行段若靠爬升过障，自动在入口前合成预防性 `climb`（及温和回落 `descend`）高度事件并重映射后续所有 `altitudeEvents` 索引。
    - 写入前强制通过 `routes.schema.json` 全量校验，首次优化自动在 `route_opt_backups/<route_id>.orig.json` 保留原版备份并记录 `route_opt_history.jsonl`，原子落盘至用户 `routes.json`；多圈跑图下一圈即刻热加载生效，中途手动停止也会保留已学到的绕障优化供下次使用。
- **自动刷 Boss 改为严格「次数优先 + 整块排尾」**：
  - `engine/automation/core/boss_runtime.py` 新增 `_boss_block_end()` 与 `_defer_boss_block()`：
    - 原地连刷遇到单次未刷/未确认击杀（`not_spawned` / `daily_count_not_decreased` 等）时，**不再白白消耗目标次数**，先重新传送定位补打一次；若重查战前剩余次数发现上一轮其实已击杀（如 `5 → 4/5`），自动补记击杀不超刷。
    - 若某 Boss 确实因接近失败或连续未确认击杀暂时打不了，把该 Boss **剩余的全部次数作为一整块整体排到队尾**（只排一次，防死循环），立刻切下一个 Boss 按规定次数打满，最后再回头补打队尾 Boss；不可重试错误或队尾补试仍失败时整块跳过，不再连续浪费 5 次失败传送。
- **低血量丝血条识别与防过早判死**：
  - `engine/automation/perception/combat_hud.py` 为顶部 Boss 血条新增左端锚定低血量丝血检测（支持 `0.6%–2.5%` 残血，同时拒绝右侧红色误检），避免柯瑞夏等 Boss 在 2.6% 以下时 `boss_present` 突然掉成 `False`。
  - `engine/automation/core/boss_runtime.py` 构造 `EngagementTracker` 时将 `kill_hp_ratio` 默认收紧为 `0.004`（0.4%），杜绝 1%–2% 丝血两帧即被判定击杀。
- **战斗假死门控与丝血补刀修复**：
  - `engine/automation/core/boss_combat_runtime.py` 只要仍可见 Boss 名字（如 `柯瑞夏`）或锁定标仍存在，立刻清零 `missing_since` 假死计时器，且在已进战状态下即使血条与锁定短暂闪烁也持续复核头顶名字；`lock_lost` / 未锁定时只要 Boss 名字仍在屏就不急停，继续补锁输出直至彻底打死。
- **幻域兽（柯瑞夏 / 阿玛尔蒂亚）战前战后地图次数读取修复**：
  - `engine/automation/core/teleport_v2.py` 识别 `幻域兽·柯瑞夏` 等直传点与 `柯瑞夏` 属于同一张传送卡，直接从已打开卡片读取当日剩余挑战次数。
  - `engine/automation/core/teleport_track.py` 在大地图 OCR 漏字或被玩家箭头遮挡导致 `name_not_found` 时，自动按 `anchor_catalog` 几何定位点击 Boss 图标读卡。

### 2026-12-24 v0.2.14 正式发布（任务队列、全 23 角色自动战斗、蝴蝶灭族刷闪、实时低空跑图、Boss 升级与子会话修复）

- **自动任务「任务队列」与完成后自动操作**：
  - 新增统一任务队列模块（`TaskQueuePanel.tsx` / `taskQueueRunner.ts` / `post_actions.rs`），支持自由串联「刷地图 Boss」「自动跑图」「自动刷闪」「家园奇波派驻」「刷奇波技能次数」，支持点击队列项直达对应设置页、单任务异常自动隔离跳下一项。
  - 新增完成后通知（**Server酱** / **飞书机器人** / **企业微信机器人** + 一键测试）与完成后系统操作（**退出游戏** / **60 秒倒计时关机**）。
- **统一「自动战斗」模块与全 23 角色专属手法**：
  - 新增「自动战斗」全局配置与总开关，补齐 23 名角色 HUD 头像识别模板，内置 6 套主流配队与末音/涂山小玉/源千代/红宝石/夏儿/忒拉拉/米蒂/米砂/寒悠悠等专属连招；自动跑图遇 Boss 强制下坐骑时自动接战并在击杀后无缝续跑。
- **「蝴蝶灭族路线」自动刷闪与 OK-AP 击杀确认**：
  - 完整构建 12 段纯步行蝶族清图刷闪（`xysg_butterfly_shiny`），独立选图列表、支持自定义次数与「一直」无限循环，精简冗余按钮。
  - 引入步行 8 向相机相对 `WASD` 平移、亮草地/战后暗技能栏防误下坐骑兜底、全视野野怪血条与锁定标确认击杀、战后 360° 防漏怪补扫，以及 11 段谷底悬崖防绕路与 12 点补扫视角（115 航点），每帧星彩哨兵护航绝不误杀星彩。
- **自动刷地图 Boss 全面升级**：
  - 改为单 Boss 连续原地等待 60s 打满目标次数（首次传送自动校验今日剩余次数并动态钳制，上限 5 次）；战后单人阵亡自动传传送点复活；全分辨率全灭（`CHALLENGE FAILED` + 「复苏」）自动点击复活并跳过当前 Boss；全链路失焦自动松键暂停与顺延计时；新增误触 `ESC` 暂停菜单预防与自动关闭。
- **自动跑图实时低空控制、跨图自动切换与智能分段脱困**：
  - 所有自动任务接入全局跨地图自动切图传送能力；修复带起始传送点路线的断点续跑与路由记忆。
  - 螺旋爬升禁止冲刺且连续攀升，新增实机实时低空闭环（爬升高度债自动 `CTRL` 偿还 + 周期低空修正 + 防落地轻跳护栏）、飞行受阻螺旋斜退上升脱困；修复切边后假卡死死循环，多段 V2 路线脱困优先回传当前小段起点（不清空已完成进度），同段二次受阻自动跳过至下一段继续。
  - 内置全新自动录制全图路线：**弗利斯·骑乘扫图（自动录）**（8 段）与 **新芽山谷·骑乘扫图（自动录）**（9 段）。
- **星彩快照、外置地图助手与 OK 管家子会话修复**：
  - 星彩局部证据截图视野放大 3 倍（780→420 缩略图），支持地图悬停预览与自定义快照保存目录；外置地图助手移除奇波标注区并常驻展开自定义画图；修复 OK 管家子会话启动报错退出码 `-3`（隔离 `WebView2` 数据目录、子会话跳过 UAC 自重启与无托盘降级）。

### 2026-12-24 自动任务新增「任务队列」串联模块、断点续跑修复与子会话 `-3` 隔离（源码试验，未发布）

- **自动任务新增「任务队列」模块**：
  - 新增 `src/modules/autotask/taskQueueConfig.ts`、`taskQueueRunner.ts`、`TaskQueuePanel.tsx` 并置顶接入 `AutoTaskView.tsx` 侧栏：支持自由添加「刷地图 Boss」「自动跑图」「自动刷闪」「家园奇波派驻」「刷奇波技能次数」，支持上下排序、勾选启用/禁用与实时预览各模块配置摘要；**点击队列内任意模块卡片或「去设置」按钮即可直达该模块设置页**。
  - 启动后按队列顺序自动逐个执行（单模块异常自动记录并跳下一个模块继续，手动停止立即终止）。
  - **完成后操作**（新增 Rust `src-tauri/src/post_actions.rs` 命令 `send_queue_notification` / `execute_post_queue_action`）：
    - **完成后通知**：支持 **Server酱**（SendKey 或自定义 URL）、**飞书机器人 Webhook**、**企业微信机器人 Webhook**，内置「测试通知」按钮；
    - **完成后系统操作**：支持 **无操作** / **退出游戏**（结束 `AzurPromilia.exe`）/ **完成后 60 秒倒计时关机**（带「取消计划关机」按钮，手动停止不触发）。
- **自动跑图断点续跑与路线记忆修复**：`auto_route.py` 与 `route_v2.py` 修复带 `startTeleportId` 路线恢复时跳过 `_restore_checkpoint`、中途恢复重复段前传送导致 `route_too_far` 以及失焦漏顺延 `hfsm._state_entered_at` 的问题；`AutomationView.tsx` 新增 `localStorage` 持久化记住选中的跑图/刷闪路线与参数。
- **OK 管家子会话 `-3` 修复**：`src-tauri/src/main.rs` 与 `lib.rs` 检测 Windows Child Session 与 `--task` CLI 模式，按 Session ID / PID 隔离 `WEBVIEW2_USER_DATA_FOLDER`、子会话跳过 UAC 自重启并将无托盘 `setup_tray()` 改为非致命。
- **验证**：前端 `npm run lint`（`tsc --noEmit`）0 错误、`bossQueue.test.ts` 5/5 通过；Python 回归 20/20 通过。

### 2026-12-24 根治刷闪步行转向死锁（对齐 OK-AP 8 向 WASD）、修复战前核对 `not_spawned` 240s 卡死与 Boss 单步异常隔离（源码试验，未发布）

- **刷闪步行转向死锁根治（对照实机日志 `1798045317578-1.jsonl` 与 OK-AP 底层原理）**：
  - 根因：步行段（`mode="walk"`）原地甩鼠标只转镜头不转身体箭头（`fix.heading` 恒定 78°），导致 `SteeringController` 连续无响应后触发 `steering_calibration_failed` 锁死 `yaw=0, forward=False` 12 秒，反复触发 3 级传送回起点死循环。
  - 修复：`engine/automation/core/navigator_v2.py` 接入 `steering_calibration_failed` 立即重置与移动探测，并引入 OK-AP 同款**步行 8 方向相机相对 `WASD` 平移**（`walk_wasd_translate`），大偏角时不再原地死等身体对齐，直接朝目标航点平移推进。
- **修复 Boss 战前核对后 `not_spawned` 240 秒假死**：`engine/automation/core/boss_combat_runtime.py` 在 `not_spawned` 状态补齐 360° 主动搜寻锁定与 12–15 秒超时退出，未见血条/未锁定时跳过 `_read_name` 与无效全灭 OCR。
- **Boss 队列单步异常隔离（永不因单个异常中断全队列）**：`engine/automation/core/boss_runtime.py` 为每个 Boss 的接近阶段与战斗阶段增加独立 `try / except Exception` 隔离，单目标异常立即松键记录并自动跳过执行队列下一个 Boss，确保整条队列顺利跑完。
- **自动刷闪与自动任务界面精简**：
  - 刷闪路线与普通自动跑图路线彻底隔离（`TaskConfigPanel.tsx` / `AutomationView.tsx`），并将 `xysg_butterfly_shiny` 更名为 **「蝴蝶灭族路线」** 直接放入刷闪选图列表，移除多余的「一键套用」按钮、「起始传送点」与「自动切人」控件。
  - 所有自动任务（自动跑图、自动刷闪、刷地图 Boss）次数输入框移除浏览器上下微调按钮，改为直接数字输入；刷地图 Boss 次数上限收紧为 **5 次**（`bossQueue.ts`）；自动刷闪循环次数新增 **「一直」** 选项。
- **验证**：`test_butterfly_shiny_clear.py`（6 passed）+ `test_boss_daily_count.py`（19 passed）+ `test_tasks_boss.py`（8 passed）+ `test_tasks_route_shiny.py`（9 passed）共 **42 passed**；前端 `npm run lint` 0 错误、`bossQueue.test.ts` 5/5 通过。

### 2026-12-24 从 0 构建「蝶族清图刷闪」完整流程（OK-AP 12 点路线 + 统一 23 角色自动战斗 + 每帧星彩护航）（源码试验，未发布）

- **全新野怪/蝶族清图战斗引擎**：新增 `engine/automation/core/shiny_combat.py`（`ShinyMobCombatEngine`），以非阻塞逐帧状态机复用「自动战斗」全部能力——统一 `slot_classes_raw` 配置、全 23 角色专属连招（涂山小玉折扇、末音双 E 爆发轴、源千代业火连斩、红宝石入场重击、米蒂/米砂/寒悠悠聚怪增幅等）、HUD 头像跨点位缓存自动识别、红/黄光闪避弹反、全分辨率全灭（`CHALLENGE FAILED` + 「复苏」按钮）自动点击复活、单角色阵亡记录与失焦暂停顺延计时。
- **每帧星彩护航 + 4 向清点 + 满圈自动回传刷新**：
  - `engine/automation/tasks/shiny_modes.py` 将原清怪占位按键替换为 `ShinyMobCombatEngine`，每帧战斗前优先执行星彩哨兵扫描，战斗中突发星彩立即松键停手并触发 `SHINY_FOUND` 告警，绝不误杀星彩；单方向支持最多 2 次补锁清完同堆蝴蝶，4 方向全清后自动步行至下一个蝶点。
  - `engine/automation/tasks/auto_shiny.py` 与 `engine/automation/runner.py` 补齐 `clear` 模式传参（`class_slots_raw`、`ocr`、`session`）及满圈 `round_complete` 自动传送回起点信标 `1001004` 刷新怪物续刷。
- **前端一键入口与路线入库**：
  - `src/modules/automation/TaskConfigPanel.tsx` 与 `AutomationView.tsx` 在「自动刷闪」页新增「蝶族清图刷闪（12点 + 自动战斗）」一键套用卡片，选中 `xysg_butterfly_shiny` 自动切至 `clear` 模式并联动「自动战斗」全局总开关与队伍配置。
  - 同步将 `xysg_butterfly_shiny`（12 段纯步行、114 航点、起点 `1001004`）写入用户路线库 `C:\Users\admin\AppData\Roaming\com.aptools.desktop\automation\routes.json`。
- **验证**：Python `test_butterfly_shiny_clear.py`（5 passed）+ `test_tasks_route_shiny.py`（9 passed）共 **14 passed**；前端 `npm run lint`（`tsc --noEmit`）0 错误。未发版、未更新安装包。

### 2026-12-24 自动刷 Boss 队列升级：单 Boss 原地连刷、次数钳制、单人阵亡复活、全灭点击「复苏」跳过与全链路失焦续跑（源码试验，未发布）

- **单 Boss 连续打满再换下一个（取消轮询）**：`engine/automation/core/boss_runtime.py` 将原 round-robin 轮询展开改为按队列顺序单 Boss 连续展开；击杀后若该 Boss 仍有目标次数、今日剩余次数 `> 0` 且未触发复活传送，则原地等待 `60s`（`respawn_wait_sec`）直接接战下一轮，打满或次数归零后再切换至下一个 Boss。
- **首次传送自动核对今日剩余次数并动态钳制**：`engine/automation/core/boss_follow.py` 补齐直传幻域兽（`柯瑞夏`/`阿玛尔蒂亚`）首次传送传入 `boss_name`，确保普通信标起点与直传目标均在首次传送即读取剩余次数；当设定次数大于剩余次数（如设定 5 次但仅剩 3/5）时自动提示并钳制为剩余次数，归零后立即跳过该 Boss 剩余设定轮次、不传送不开打也不空等 60 秒。
- **战后单角色阵亡自动传送任意传送点复活**：`engine/automation/core/boss_combat_runtime.py` 优化战后队伍槽位采样（过滤短暂全 HUD 隐藏过场，准确识别单槽位灰暗/空血条阵亡），`boss_runtime.py` 检测到 `dead_slots` 时调用 `_revive_via_waypoint()` 传送至任意可达传送点复活，同时清空 `in_place_target` 后重新传送继续剩余任务。
- **全分辨率全灭识别（`CHALLENGE FAILED` + 「复苏」按钮）与跳过当前 Boss**：
  - `engine/automation/perception/combat_hud.py` 新增全分辨率自适应 `detect_wipe_screen()`（OCR 识别「复苏」/「CHALLENGE FAILED」+ 底部居中白胶囊按钮 `[0.412, 0.725, 0.572, 0.760]` 与暗色渐变顶部双通道兜底，并防止 `loading_reason` 误判为 `bright_bar`），实机图 2 在 720p/1080p/1440p/2000×1123/4K 全部分辨率精准命中 `(0.492, 0.742)`。
  - `boss_combat_runtime.py` 新增 `_click_revive_and_wait()`，检测到全灭后自动按归一化坐标点击「复苏」并等待复活加载完成，返回 `party_wiped`；`boss_runtime.py` 收到全灭后不再原地死磕或排回队尾，而是直接跳过当前 Boss 所有剩余轮次，前往队列中的下一个 Boss。
- **全链路失焦自动暂停与无缝续跑 + 自动战斗总开关联动**：
  - `engine/automation/core/boss_io.py` 新增 `is_backend_foreground()` 与 `wait_for_focus()`，接入 `boss_runtime.py`（含 60 秒原地等待循环）、`boss_combat_runtime.py`（含战斗循环、全灭点击等待与战后采样）、`boss_follow.py`（落地等待与路线跟进）及 `teleport_v2.py`，失焦时立即松键静默暂停并顺延全部超时/冷却计时，切回游戏前台无缝续跑。
  - `src/modules/autotask/MapBossPanel.tsx` 同步监听并校验「自动战斗」全局总开关（`loadAutoCombatConfig().enabled`），关闭时展示提示并拦截启动。
- **验证**：Python `test_boss_daily_count.py`（17 passed，新增连续原地 60s 等待、3/5 次数钳制 5 次任务、单人阵亡复活、全灭点击「复苏」跳过当前 Boss、失焦顺延计时及多分辨率全灭检测测试）+ `test_boss_presets.py` + `test_tasks_boss.py` + `test_boss_r1_scene.py` + `test_team_portraits.py` + `test_combat_flash.py` + `test_route_combat.py` 共 **56 passed**；前端 `npm run lint`（`tsc --noEmit`）0 错误、`bossQueue.test.ts` 5/5 通过。未发版、未更新安装包。

### 2026-12-23 自动任务新增统一「自动战斗」模块、全 23 角色手法配队与跑图强制进战联动（源码试验，未发布）

- **统一自动战斗配置中心（置底 + 全局总开关）**：新增 `src/modules/autotask/autoCombatConfig.ts` 与 `AutoCombatPanel.tsx`，将「自动战斗」置于「自动任务」侧栏最下方，顶部提供全局总开关（关闭后自动跑图遇 Boss 不自动接战，刷地图 Boss 同步受控）。
- **全 23 角色 HUD 识别、主流配队一键套用与 OK-AP 专属连招移植**：
  - 同步补齐全部 **23 位角色**的 HUD 头像模板（`public/gacha-assets/avatars/hud-*.png`）并在 `engine/automation/perception/team_portraits.py` 全量注册自动识别。
  - 在 `boss_combat_runtime.py` 移植并接入 OK-AP 与社区主流主 C / 辅助专属连招：**末音**（`Q → A×3 → E → A×3 → R重置E → E → A×3`）、**涂山小玉**（折扇结缘连招）、**源千代**（业火拔刀连斩）、**红宝石**（入场重击爆发）、**夏儿**（聚怪核爆破韧）、**忒拉拉**（耗火印记重击）、**米蒂**（`E → Q → 长按重击1.4s叠雷印记 → R`）、**米砂**（`E/R/Q → 重击0.65s聚怪`）、**寒悠悠**（`R/E → 重击0.8s挂火聚怪 → Q`），其余辅助位速切 2 下普攻立刻把站场时间让给主 C；前端内置 6 套主流配队一键套用。
- **自动跑图遇 Boss 强制进战闭环**：新增 `engine/automation/core/route_combat.py`（`RouteCombatHandler`）并接入 `AutoRouteTask` 与 `runner.py`，遇 Boss 强制下坐骑后自动暂停跑图 → 360° 旋转视角锁定 Boss → 按统一连招击杀 → 重新召唤飞行坐骑无缝续跑。
- **星彩同屏多标识别与防同体重复截图**：`engine/automation/perception/star_service.py` 新增 `StarcolorMarker.all_peaks()`（NMS 同屏多星彩峰值检测）并在触发帧输出 `peaks`；`star_markers.py` 新增 `SHINY_RADAR_DEDUP_DISTANCE = 650.0`（覆盖飞过同一只星彩 `61m → 88m` 时的雷达可视半径）且在裁切证据图**前**先判重，避免对同一只星彩重复落盘截图；同屏同时出现 2 个及以上星彩（两个距离标）时按 `shiny:2:` 独立分槽，**两只都会立刻分别截图入库**、不误杀相邻星彩。
- **验证**：Python `test_team_portraits.py` + `test_route_combat.py` + `test_combat_flash.py` + `test_tasks_boss.py` + `test_auto_explorer_and_evidence.py` + `test_star_snapshot.py` 全部通过；前端 `npm run lint`（`tsc --noEmit`）0 错误。未发版、未更新安装包。

### 2026-12-23 零俯仰自动分段探索录制器、星彩局部证据小图与自定义快照目录（源码试验，未发布）

- **星彩局部证据小图 + 地图悬停展示 + 自定义快照目录**：
  - `engine/automation/core/star_snapshot.py` 新增 `save_shiny_evidence_crop()`，发现星彩时以检测点为中心自动裁切 `260×260` 局部小图（不截全屏），按游戏日归档到 `<快照目录>/<YYYY-MM-DD>/*_evidence.png`；`default_snapshot_dir()` 自动读取 SQLite `kv_settings['star_snapshot_dir']`。
  - `engine/automation/core/star_markers.py`、`runner.py`、`tasks/auto_shiny.py` 与 `src-tauri/src/{db,models,star_snapshots,lib}.rs` 幂等扩展 `star_map_markers.evidence_path`，发现星彩时自动将局部证据小图同时绑定到地图标记与星彩日历当天快照。
  - `src/modules/map/MapAssistantView.tsx` 鼠标悬停到星彩标记时自动异步加载并展示局部证据小图与置信度；`src/modules/kibo/StarCalendarSnapshotGallery.tsx` 新增「自定义目录」与「恢复默认」按钮（调用 Windows 原生目录选择器 `pick_star_snapshot_dir`），且保留对历史默认目录快照的兼容读取。
- **零俯仰自动分段探索录制器**：
  - 新增 `engine/automation/core/auto_explorer.py`（`AutoSegmentExplorer`、`split_polyline_into_nodes`）与 `tools/auto_record_segments.py`，可直接加载刚重绘的弗利斯 / 新芽山谷 3 段扫图折线，自动拆分为短子目标节点、传送起飞，**全程零垂直镜头俯仰（`dy == 0`）**，结合闭环面包屑回撤、有上限越障爬升、周期性低空 `CTRL` 试探与实时星彩证据截图，录完即产出标准 Route V2 JSON。
- **低空贴地控制、螺旋后退上升脱困与沿途传送点自动切小段**：
  - `engine/automation/core/auto_explorer.py` 与 `navigator_v2.py` 将原原地直上越障改为**螺旋后退上升脱困**（`S` + 交替 `A/D` + 水平转向 + 短 `SPACE`），有效脱离树冠/岩壁内凹；同时保持 `altitude_debt_sec` 100% 自动用 `CTRL` 偿还且单节点爬升上限 `1.35s`，配合每 18 单位 `0.60s CTRL` 低空探底与 `MountVision` 防落地护栏，确保全程低空可探测奇波。
  - 新增 `split_route_by_beacons()`、`--start-micro` / `--resume` 断点续录与 **`F8` 人机协同随时接管/交还**（按一次 `F8` 滴一声，AI 立刻松键且录屏持续记录你的真实脱困轨迹与 `SPACE`/`CTRL` 按住时长；过完障碍再按一次 `F8` 滴滴两声，自动快进跳过已绕过的障碍节点并交还 AI 无缝续录，全程无需中断传送）。
  - 正式自动跑图 `auto_route.py` 与探索录制 `auto_record_segments.py` 补齐**全链路失焦暂停与无缝续跑**（传送、切坐骑、飞行任意阶段失焦自动松键暂停，切回前台自动顺延计时并续跑）。
- **实机全图录通与星彩闭环验收**：
  - 使用顶部置顶穿透悬浮框（`RecordingHudOverlay`）+ `F8` 人机协同接管 + 螺旋后退上升 + 失焦无缝续跑完成**弗利斯（8 段，2329 航点，451 升降动作）**与**新芽山谷（9 段，自动入库）**两张故障杭州人全图自动录制，两条路线均已通过 `load_routes()` 架构校验并写入 `%APPDATA%\com.aptools.desktop\automation\routes.json`。
  - 新芽山谷第 8 小段实机中低空巡航中连续命中 **2 处真实星彩奇波（61m、88m，置信度 92.7% / 91.7%）**，自动裁切的 `260×260` 局部证据小图准确居中框出星彩图标，并同步落盘至 `star_snapshots/2026-12-23/`、绑定地图标记与星彩日历。
- **验证**：Python `test_auto_explorer_and_evidence.py`（含 `F8` 协同接管测试共 5 项）+ `test_rollback_and_flight.py` + `test_round2_route_v2_safety.py` 全部通过；Rust `cargo test --lib star_snapshots` 3 项通过；前端 `tsc --noEmit` 0 错误。未发版、未更新安装包。

### 2026-12-23 通用回撤与飞行纠偏升级、扫图底图高清重绘（源码试验，未发布）

- **回放根因定位与传送回撤修复**：核查上次弗利斯合并路线 `trial.log`（703.97s、`route_too_far`）：前 173s 沿线至 wp 88 期间仅回放了 `SPACE` 上升与 3 次 `clearance_lift`、未复现镜头低头下降导致高度抬升；失焦 7 分钟后重启并触发 3 级传送脱困时，因 `ctx.teleport_to_start` 为假且 `rejoin()` 仅搜索 `[s-3, s+6]`，传送回起点后进度滞留 wp 19（横偏 94.13）立即触发 `route_too_far`。现于 `engine/automation/core/route_progress.py` 新增 `rollback_to()` 与向后无歧义 `rejoin_after_teleport()`，并在 `flight_control.py` 新增 `rewind_actions()`，传送/回撤后同步重武装后续高度动作，杜绝进度滞留。
- **闭环航迹回撤与爬升封顶**：新增 `engine/automation/core/rollback.py`（`RouteRollbackController`），仅在低横偏正常飞行时记录有效面包屑；受阻时优先沿最近 4–10 单位有效轨迹做相机相对倒飞回撤（带距离收敛与发散熔断、单边限次），到达后原子回退进度与高度动作；`navigator_v2.py` 将单段非计划 `clearance_lift` 累计时长封顶为 `1.05s`，防止盲目越飞越高。
- **视觉对齐缓存加速、闭环熔断与俯仰采集**：重构 `engine/automation/core/view_track.py` 缓存参考帧特征并输出结构化拒绝诊断与耗时（`last_diag`、`elapsedMs`），新增闭环校验（纠偏后同号 `shiftY` 恶化超 4px 自动中止本段俯仰输入）；`route_recorder.py` 新增 `pitch_delta_provider` / `record_pitch_delta()`，在飞行段记录镜头垂直俯仰事件并随本地 `.views.json` 保存（不破坏 `routes.schema.json`）。
- **新增两张高清重绘扫图路线**：基于 8×8 离线高清瓦片底图重绘「新芽山谷·骑乘扫图（3段·故障杭州人）」与「弗利斯·骑乘扫图（3段·故障杭州人）」2048×2048 路线全图（`public/map-assets/route-maps/xysg-hzr-split3.jpg`、`fls-hzr-split3.jpg`），并作为交互矢量预设接入 `src/modules/map/efficiencyPresets.ts` 与跨区同档切换。
- **验证**：8 个 Python 自动化测试文件共 80 项通过（含新增 `test_rollback_and_flight.py` 5 项）；前端 `tsc --noEmit` 0 错误、`efficiencyTarget.test.ts` 6 项通过。待实机结合用户镜头俯仰示范（20–40 秒平飞/抬头/低头/恢复录制）完成俯仰灵敏度标定与低空奇波探测验收。未发布、未更新安装包。

### 2026-12-23 飞行视角参考与 AI 交接（源码试验，未发布）

- 交接文档见根目录 APTools_AI_HANDOFF_20261223.md。弗利斯两段已合并为 587 点，接缝距离约 1.93。此前回放最终 route_too_far，完成 0 圈。湖边五组 W 短飞未排除镜头升降，需按用户实际飞法复测。
- 新录制飞行段按有效定位周期保存本地视图参考，V2 按进度及两侧地标连续匹配，默认只记录 view_alignment。仅 APTOOLS_VIEW_PITCH=1 试验性发送限幅镜头输入。未实现绝对高度测量。旧路线无周期视图。
- 七个相关 Python 测试文件 75 项通过。湖面 8 对不同帧均无可靠匹配。待核实真实俯仰输入、回放命中率、误差和耗时、进度回退、实机低空飞行及特殊奇波探测结果。

### 2026-12-23 通用录制质量、回撤和飞行纠偏（源码试用，未发布）

- 现场录制按帧时间、地图、置信度和世界坐标跳变过滤异常位置。保护定位中断前后采样，结束时展示有效和剔除样本数、失锁次数及最长中断。仍需人工确认中断区间，不能由端点还原未观察到的真实轨迹。
- V2 失锁松键，局部回接要求连续两个相容位置和当前段候选。拒绝重叠分支及越过未执行的升降动作。回接后同步沿线进度、上次位置和有效进度。同一轮切段保留动作记录。纯移动路线失锁传回起点后须校验落点，最多重启一次，非移动任务停止以避免重复交互。回撤指进度回退，不在失锁时盲目倒飞。
- 修复未知坐骑状态重复起飞，补充 16:9 飞行快捷键识别。限制转弯补升、卡住爬升和横移，偏差恶化或超时退出侧移，严重偏航停机。飞行控制动作写入诊断。保留原始用户路线，未写入路线专用修正。
- 实测不同中间版本，新芽山谷 9 在山壁受阻，10 完成一次，11 发生飞行状态误判。误判历史帧 44/44 识别为飞行。弗利斯 10 原版曾升高和侧移发散，独立试验副本通过 105 附近，但第五段约 158 号航点失锁，返回起点后保护停机。没有证实全程低空或特殊奇波探测率。试验副本未合并。
- 当前源码 81 项 Python 测试通过，tsc --noEmit 无诊断，git diff --check 仅换行提示。待新录制路线回放、真机连续回接和传送后重启验证，未更新安装包。

### 2026-12-23 新芽山谷 11 实跑一轮（源码版，未发布）

- 独立检查点，前台模式。传送、落点校验、召唤坐骑和飞行段完成，耗时 41.625 秒。224 条跟线观测，221 次应用控制，2 次仅定位，1 次朝向识别后丢弃。无失锁或脱困，出现一次 skip_pixels 后小地图校验通过。
- 定位阶段耗时中位 13.02 ms，画面到控制应用中位 41.41 ms、P95 60.54 ms。最后定位距终点约 6.90 世界单位，处于飞行移动段 7 单位容差内，未验证精确停靠。
- 旧路线 CTRL 下降 3.19 秒，缺场景参考，未验证实际高度。需新录制段验证场景提前松键，9/10 和连续多轮稳定性尚未实测。

### 2026-12-23 普通路线飞行场景反馈与失锁回放（源码试验，未发布）

- 自动录制飞行升降松键时，持续至少 0.8 秒且有可用帧、场景配额时保存遮罩灰度图到 %APPDATA%/com.aptools.desktop/route-scenes-v1。路线只携带 endScene 摘要。缺图、旧路线或匹配失败均沿用原有时长和保护逻辑。迁移路线时参考图需另行保留。
- 普通爬升和下降执行至少 65% 后，起始画面未命中且两次不同帧序号的场景匹配满足间隔、视差、偏移和旋转限制时允许提前松键。结果标记 executed_unverified，不代表测得高度。保留原有爬升保护和 Boss 校验。
- 跟线记录最近 30 秒内最多 900 条观测和控制数据。失锁松键后触发黑匣子，同一任务限每 30 秒一次。画面沿用原环形缓存（默认约 5 秒）。python tools/replay_route_trace.py <黑匣子目录> --play 可离线查看。
- 完整项目目录导航、录制、脱困和场景等 64 项 Python 测试、6 项前端编解码测试通过。旧黑匣子清单读取 39 帧。未替换安装包。待实机复测新芽山谷 9/10/11 的失锁、山体净空、误松键和匹配延迟，旧路线需重新录制相关段才有场景。

### 2026-12-21 移动爬升限制（本机试用，未发布）

- 路线 10 日志显示四次定时爬升共 15.26 秒，无下降事件。普通路线超过 0.6 秒的移动爬升在停止前进、进入脱困、到达动作终点或半秒内未取得足够沿线进展时提前松键。爬升期间转向参考实际投影。旧动作缺少结束点时使用下一个航点作为保守上限。原地起飞、下降和场景校验的 Boss 动作不套用该限制。
- 新录制自动升降保留 endWaypoint，源码前端支持读写。当前精简版同步了引擎和路线架构，未替换旧界面，旧界面编辑保存可能丢失新字段。
- 46 项 Python 测试和 6 项路线编解码测试通过，精简版引擎导入通过。模拟沿线输入下路线 9 和 10 均完成，路线 10 爬升 3.60 秒。未直接测量离地高度，待实测山体净空、实际偏航和奇波识别。

### 2026-12-21 本机跑图 · 校准传送落点（未发布）

- 按本机 OK-AP 地图数据对照区域、名称、图标位置，分开 26 个设施的点击坐标与落点。夏露露村按 2048 底图居中换算。录制优先按落点选择起点，保留原有 3 世界单位阈值和双帧校验。偏离时记录预期与观测坐标。已同步到运行中的精简版目录。
- 复放路线 9、10 失败时的四组黑匣子画面，实际定位偏差从 12.87～13.36 降至 0.45～0.75，四组均通过落地校验。模拟坐骑、输入和沿线定位，两条路线分别完成 101、76 个航点的流程。传送、录制、导航与恢复相关测试 61 项通过。
- 尚需实机验证完整路线、坐骑和避障。未覆盖用户路线，未更新线上版本。

### 2026-12-21 本机精简版起点传送修复（未发布）

- 路线 9 在 0.672 和 0.688 秒因 unknown_beacon 停止。v0.2.13 精简包缺少外置传送表和大地图概览。修复本机当前运行副本并同步录制器，发布脚本加入四个资源及 ZIP 缺失检查。
- 便携 Python 修复前复现 unknown_beacon，修复后同一路线 tp_xysg_08 返回 ok，三张概览图可解码。打包脚本语法和 Git 文件过滤通过。待实测实际传送及跑图，新版打包和发布尚未执行。

### 2026-12-21 调试版 · 飞行升降触发点与弯道保真

- 自动升降改为记录按下时的定位与轨迹序号，松开时计算时长。保留起止航点，折返时按经过顺序绑定。支持相邻短按、反向切换和按住时结束录制。按下时无近期定位且 0.25 秒内仍未得到有效定位时跳过该动作，避免误绑旧位置。
- 简化后按原轨迹到有限线段的偏差补回连续弯道和短折返。未改导航配置、旧路线或公开版本。更新默认路线测试以覆盖分段路线及动作索引。
- 完整自动化测试 251 通过、1 项旧测试不支持分段路线，修正测试后重跑配置和录制 15 项通过。另跑导航、录制、进度和分段安全 47 项通过。读取本机新芽山谷 11、12、13 共 45 个旧动作成功。模拟 7.53 秒升降通过录制到回放计划校验。
- 待实测重录长爬升、折返和缓弯，核对触发时机、横向偏差及飞行状态。旧文件缺少按下坐标，无法自动还原。未发布。

### 2026-12-21 v0.2.13 · OK 管家任务与增量更新

- APtools.exe 支持 --task shiny / route 配合 --route、--rounds，--task boss 配合 --queue，--task homestead 执行家园派驻。仅在同一会话有唯一游戏窗口时绑定，任务结束返回退出码。无参数仍进入正常界面。
- 同步当前自动探索、地图首领、刷闪、图鉴和地图更新。打包纳入路线、配置架构和 Boss 预设，使用上一版精简包的 Python 环境。
- Rust 40 项通过、2 项忽略，前端 73 项通过，正式构建及便携 Python OCR 导入与任务入口帮助检查通过。0.2.10、0.2.11、0.2.12 直差及 0.2.12 整文件补丁回放均与正式包 1219 个文件逐项 SHA256 一致。
- 待实测 OK 管家子会话内的游戏绑定、任务退出和队列切换，以及真实旧客户端覆盖重启。家园派驻会改变已有安排。



### 2026-12-21 蝶族清图适配、传送提速、360°扫视修复、实时录制升级与水岩卫点位修复（未发布）

- **Boss 路线与队列稳定性（优先完成任务不轻停）**：
  - `engine/boss_presets/ap108_0009.json`（巨刺凶鸟）与 `ap46_0010.json`（火岩卫）恢复为 OK-AP 官方路线；巨刺凶鸟终点沿 Boss 方向顺延 30 单位至 `[4898.3, 3250.3]` 便于稳定接战。
  - `engine/automation/core/boss_follow.py`：步行起步 `s < 2.5` 暂不按 `SHIFT` 冲刺防止落地瞬间反冲，分段超时余量放宽至 `max(30.0, timeout_sec + 10.0)`；`steering.py` 放宽无响应等待至 `0.90s` / `5` 次，重标定提升至 3 次。
  - `engine/automation/core/flight_control.py` & `perception/heading.py`：`preset_recheck` 模式下放行 `timed_climb_no_scene_id`（修复火岩卫爬升首步中止）；跨源 `> 95°` 朝向突变需连续 3 帧一致才采信。
  - `engine/automation/core/boss_combat_runtime.py`：`identity_unknown` 未锁定时执行 360° 扫视并中键锁定，已标定路线检测到 Boss 血条后 1.5s 放行开打；移除未锁定时的盲目后退 `S`，改为轻步前压 `W` 拉怪。
  - `engine/automation/core/boss_runtime.py`：队列开头即拦截已知 `0/5` Boss 直接跳过（不传送不开打）；新增 `_revive_via_waypoint()`，检测到 `player_dead` 或战后 `dead_slots` 时自动传送至任意可达信标复活并继续执行队列，不再暂停。
  - `engine/automation/core/teleport_support.py` & `teleport_track.py`：加固跨区世界地图切换（重试点击、短关键词、紧裁放大与校准点击兜底、失败自动收图）；收紧三字 Boss 名称编辑距离匹配避免 `"岩卫"` 误匹配 `"火岩卫"`。
  - `src/modules/autotask/MapBossPanel.tsx`：移除右侧「自动识别与出场顺序」信息框，右侧整栏改为纯运行日志。
- **实时分段录制器升级**：
  - `engine/automation/core/route_recorder.py` & `runner_record.py`：新增分辨率无关 HUD/角色遮罩灰度 JPEG 场景帧（`encode_masked_scene`，仅在飞行升降关键帧抓拍，上限 48 张）、实时定位中断质量追踪（`lostCount / maxLostSec / lostDistance / distance`，不污染 `routes.schema.json`）、以及一键导出 Boss 预设 JSON（`export_boss_preset`）。
- **自动刷闪：蝶族清图适配 + 传送提速 + 扫视修复**：
  - 从 OK-AP 工坊包 `6b33915c...zip` 适配 **蝶族清图（v1.1.1，12 段纯步行，114 航点，起点 `1001004`）** 为 `xysg_butterfly_shiny`，同步写入 `engine/automation/config/routes.json`、`C:\Users\admin\AppData\Roaming\com.aptools.desktop\automation\routes.json` 与 `src-tauri/target/debug/engine/automation/config/routes.json`。
  - `src/modules/automation/AutomationView.tsx`：不再对自带 `segments` 的路线强制传 `mountMode: "fly"`，按录制模式（步行/坐骑/飞行）执行。
  - `engine/automation/core/teleport_v2.py`：非 Boss 传送跳过每日挑战次数 OCR（单次省 ~7s）；卡片按钮优先用 OpenCV 视觉检测“传送”按钮（~10ms），未命中再回退 OCR。
  - `engine/automation/core/sweep.py` & `tasks/shiny_modes.py`：修复 `confirm_turn` 将合法左转（`actual < 0`）误判为 `unexplained_view_jump` 清空已扫方向的缺陷；大角度转向按 `step_deg` 分步平滑扫完 360°；`turn_not_confirmed` 时仍执行星彩检测与中键锁定，单点扫视预算耗尽或无有效观测时继续下一蝶点不中断整条路线。
- **家园毕业奇波面板修复**：
  - `src/modules/autotask/HomesteadCapturePanel.tsx`：修复水岩卫家族 `id` 误写为 `"火岩卫系"` 导致 `水岩灵`（6 点位）/ `水岩卫`（2 点位）被过滤为空的问题。
- **验证**：
  - Python 回归：`test_boss_presets.py`（6 passed）、`test_route_v2_recorder.py`（8 passed）、`test_boss_daily_count.py` + `test_boss_r1_scene.py` + `test_tasks_boss.py` + `test_recovery_and_dual_channel.py`（48 passed）、`test_round005_core.py` + `test_recovery_and_dual_channel.py`（26 passed）；前端 `npm run lint`（`tsc --noEmit`）0 错误。
  - 待实机复验：蝶族清图 12 点完整清图与战斗连招、巨刺凶鸟顺延终点接战、角色阵亡自动传送复活。

### 2026-12-20 核对全地图 Boss 名单与实机试跑（未发布）

- 确认 25 条预设和柯瑞夏、阿玛尔蒂亚共 27 个地图 Boss，全部能解析信标 ID。巨刺凶鸟缺少图鉴条目，已在队列补充并支持全选。后端认可预设索引中的目标。
- 实机只测试传送与接近。雷冠牦、阿玛尔蒂亚、柯瑞夏、巨刺凶鸟均在打开地图阶段遇到共同阻塞。玩家手动打开地图后能正确识别弗利斯城邦，但雷冠牦重试时拖动和缩放未产生有效地图位移，尚未完成传送。已停止试跑，剩余 23 个目标仍待实机。
- Python 回归 68 项通过，Boss 队列前端测试 5 项通过，类型检查通过。

### 2026-12-20 修复雷冠牦选中后未传送（未发布）

- 14:21 日志显示，部分帧把雷冠牦标题读成「0 · 雷 冠 牦」，三字标题校验拒绝了卡片。现在可从带数字徽标的标题中核对完整名称。
- 点中重叠的「汐变圜影 7 层」等其他卡片时，收起卡片并在同一地图放大两档，重新定位和选中一次，核对卡片后才读取次数和点击传送。
- 地图、传送及次数回归共 45 项通过。已复现带数字徽标的 OCR 文本并模拟重选到传送点击，实际传送待游戏内复验。

### 2026-12-20 看到奇波蛋即记入底图（未发布）

- 特殊奇波监控、自动跑图和刷闪发现奇波蛋后自动写入「地区与路线」。高置信度图标单帧确认，其余用连续画面复核。前一颗刚记下时，画面里新增的第二颗也可记录。监控同帧发现的多颗蛋共用一次定位。
- 跑图和刷闪在坐骑切换期间也检测蛋图标。自动任务暂时没有地图坐标时保留发现结果两秒，定位恢复后补记。地图仍按发现时的玩家位置落点。
- 回放验证 77 米、28 米和同屏双蛋三张实拍图。Python 24 项通过，Rust 39 项通过、2 项忽略。待运行新版后复验实机监控。

### 2026-12-20 奇波蛋底图图标与发现位置跳转（未发布）

- 底图、地区按钮和详情统一使用识别模板同款金色奇波图标。增加金色描边、指向发现坐标的连线，详情框避让并排图标。顶部按地区显示奇波蛋数量，点击切到底图并定位，再点切换记录。地图重新获得焦点及可见时每 10 秒补读记录。
- 只读核对当前账号有一条弗利斯城邦蛋记录。开发服务图标与模板字节一致，前端类型检查与现有地图测试 6 项通过。未补写账号数据，待桌面实机核验跳转与多蛋显示。

### 2026-12-20 同屏双蛋分别记录（未发布）

- 自动跑图、刷闪和特殊奇波监控支持同屏多蛋。加入金色中心检测，补足蛋壳与亮色背景相连时的漏检。按图标逐一确认，底图按同屏序号独立去重、并排显示，悬停与点击同步。
- 44m / 46m 截图原尺寸及补边至 1440p、2160p 回放，使用模拟定位重复写入临时数据库均保留两条记录。Python 双蛋与跨日专项 2 项通过，Rust 39 项通过、2 项忽略，前端类型检查通过。
- 仍记录玩家发现位置，图标错开仅用于显示。未向实际账号补写模拟坐标。待实机验证移动场景、游戏内监控及地图交互。

### 2026-12-20 大地图拖动丢失定位恢复与 Boss 队尾补试（未发布）

- 针对阿玛尔蒂亚两次在第 5 次拖图后失去定位的问题，已确认地图拖动后匹配失败时先重采两帧，再最多两次逐档缩小地图并重新定位，记录 bigmap_recover。仅在重新匹配成功后使用新视图坐标，未降低定位阈值。
- Boss 队列遇到可恢复的传送、定位或接近失败时释放按键，重置相应信标重试额度，每个失败轮次移到队尾补试一次。仍失败则列入接近失败名单，不计入击杀，继续处理余项。保存重排顺序与补试状态，保留手动暂停、急停和其他安全停止。
- 8 组 Python 回归 106 项通过，追加断点恢复断言后两项专项复测通过。已模拟缩放恢复、阿玛尔蒂亚失败后先处理柯瑞夏及中途恢复。待游戏内复验实际拖图和传送落点。

### 2026-12-20 Boss 队列连续复核与传送复用（未发布）

- 战后复核同一 Boss 的剩余挑战次数，上限相同且恰好减 1 可确认击杀。次数不变时在原卡片再读一帧。仍未确认的轮次记入未确认并继续，取消读数缺失时本地推算扣次。缺读时保留战斗模块已有的明确胜利判定。队列结束分别显示本次确认、未确认、跳过数量。
- 下一项为不同 Boss 时，复核后只收起卡片，复用大地图切区及传送。直达预设从传送卡片读取次数，普通信标或其他 Boss 起点在同一地图先检查实际目标卡片，未读到且无缓存时到达后补查。重新传送读数优先于旧缓存。最后一项关图，不追加传送。
- 7 组 Python 回归共 94 项通过，含地图复用、剩余次数为零、未确认继续、路线与取消。待实机核验跨区连刷、侧栏收起、卡片可见性和实际开图次数。

### 2026-12-20 修复 77m 奇波蛋图标漏标（未发布）

- 根据实拍截图复现固定模板尺寸漏检。改用浅色蛋壳轮廓估算尺寸、金色中心过滤和局部模板匹配，检测间隔缩短至 0.2 秒，仍需两帧确认。特殊奇波监控、自动刷闪也接入蛋标记，单独写入地图，不计入星彩次数。
- 原截图及补边模拟 1080p、1440p、2160p 均通过，遮挡蛋图标的对照组均未触发。用截图和模拟定位回放自动跑图，已核对临时 SQLite 中的地区、坐标和蛋类型。Python 18 项通过，Rust 39 项通过、2 项忽略。
- 标记使用发现时玩家坐标，需要有效定位。待实机复核移动场景、监控定位和地图刷新。未从截图推算或写入实际账号位置。

### 2026-12-20 自动任务进度、评分筛选与扫图标记（未发布）

- 自动任务共用顶部提示，补充任务名称、步骤、轮次及路点。子会话启动等待工作进程 PID 回执，启动提示显示实际模式，日志记录回退原因。修复星彩通知重复传入消息参数。
- 刷奇波技能次数进入候选栏后直接点击左下角评分漏斗，确认弹窗再筛选，移除翻页找「所有小屋」步骤。保留游戏画面相对坐标换算。
- 小地图覆盖模式移至定位与游戏坐标同步下方，移除骑乘范围输入和实时圆圈。扫图连续两帧确认蛋标记后，按发现时的玩家位置记录到「地区与路线」，与星彩分开去重。两类标记均按北京时间 04:00 切换游戏日并清理旧记录。未改导航距离参数。
- 卡顿优化新增 NVIDIA Smooth Motion、Reflex 和 G-SYNC 手动设置建议，未改系统或驱动配置。
- 验证通过，前端 npm run lint、Python 23 项、Rust 39 项（另 2 项忽略，含 Python 命名管道联通测试通过）。模拟筛选首击为左下角，720p、1080p、1440p 合成蛋图标及 04:00 前后分类型去重已测。
- 待实机复验游戏内悬浮框、筛选、蛋识别和落点、跨日界面刷新及各显卡设置效果。本机 L3 普通及缩减权限探针均在 CreateWindowStationW 返回错误 5，未完成独立子会话内游戏跑图验证。

### 2026-12-20 自动任务合并、Boss 复核、星彩记录与资料更新（未发布）

- **任务导航**：主侧栏统一从「自动任务」进入。自动跑图、刷地图 Boss、自动刷闪、路线编辑与家园奇波派驻、抓取家园毕业奇波、刷奇波技能次数共用一列任务列表，复用各任务原有面板。首页快捷入口和旧探索页会话记录指向合并后的页面。移除「一键家园」页面和桌面端启动命令。
- **全局暂停**：移除两处总开关和持久禁用逻辑，在特殊奇波监控左侧增加一次性「强制暂停自动任务」按钮，样式与同排控件对齐。试报更名为「提示音试报」。
- **战斗与队列**：用队伍 HUD 模板区分源千代、红宝石和涂山小玉，拒绝近似平分及已被占用的匹配。丢锁后复检血条，目标重现时恢复战斗，技能演出预留 HUD 恢复时间。森彩灵蝶、怯影之翼默认轮换第二轮切至最后一位后追加 3 次 F。战后检查队伍血条并记录疑似阵亡槽位，取消额外恢复传送。地图 Boss 队列按所选次数执行一遍，结束显示已完成。移除「预设路线」「待标定位置」标签。
- **Boss 传送和击杀核验**：柯瑞夏、阿玛尔蒂亚按区域与信标 ID 直传，校验落地后按坐标接近。预设路线首次抵达后读目标挑战次数，战后只查看卡片，次数未变时复读。用次数减少 1 复核击杀，解决菜鸡首次战斗缺少战前读数的问题。
- **星彩与覆盖**：特殊奇波监控联动定位，按游戏窗口和定位时间核对区域，在底图记录发现位置，顶部显示「有星彩提示」及区域入口。北京时间每天 04:00 切换今日计数、清除旧覆盖及旧星彩标记，保留历史日历和覆盖半径。启动和休眠恢复后补查。
- **家园毕业奇波**：按木兜兜、水岩卫、蓝宝刺、竖耳蝠、小星喵和雷冠牦家族选择有地图点位的形态，每家族一只，按账号记录。手动到点并锁定后，核对名称和提示再按 G，识别到成功才记录。
- **资料更新**：角色养成、装备图鉴、奇波图鉴助手新增「更新数据」。优先星原档案室，图片缺失时尝试详情页和 BWIKI。角色与灵子图片共享给抽卡分析，奇波目录供图志扫描及相关模块读取。保留既有图鉴 ID 和点位，新地图精确坐标仍需可靠点位来源。
- **本次导航合并验证**：前端类型检查通过，Rust 库测试 39 项通过，2 项在线更新测试按项目设置跳过。
- **前序验证**：Boss 相关回归 58 项通过，家园星结 3 项通过，游戏日 6 项通过。资料抓取 4 项、图鉴和队列 8 项通过。联网试跑获取 24 名角色、80 枚灵子、147 件装备及 216 种奇波，补入 5 种奇波，核对原 211 条点位数据一致。
- **待实机复验**：游戏内 Boss 传送、击杀和连招，近距离星结，星彩定位与跨日刷新，资料更新按钮及合并导航的桌面交互。

### 2026-12-20 Boss 全预设适配、自动战斗升级（OK-AP 移植）、韩服 6 板块概率公示与奇波图鉴整理（未发布）

- **类型**：新功能 / Bug 修复 / 数据更新 / 体验优化。
- **改动范围**：
  - **Boss 路线补全（19 → 25 条预设）**：
    - 从 `D:\ok-ap-win32-China-portable-v0.9.6\ok-ap\data\apps\ok-ap\working\AP-46-1.0.0.zip` 与 `AP-47-1.0.0.zip` 按 `round005_convert_presets.py` 同一投影公式与 `map.json` 锚点转换并接入 6 条红名 Boss 路线：`ap46_0002.json`（铁鬃霸主，`xysg`/`1001002`）、`ap46_0004.json`（怯影之翼，`xysg`/`1001005`）、`ap46_0005.json`（森彩灵蝶，`xysg`/`1001004`，替代原临时两点近似）、`ap46_0010.json`（巨刺凶鸟，`xysg`/`1001001`）、`ap47_0006.json`（雷冠牦，`fls`/`1011001`）、`ap47_0009.json`（炎鬃霸主，`fls`/`1011004`），同步更新 `engine/boss_presets/index.json`。
    - 在 `engine/automation/core/boss_engagement.py` 与 `anchor_catalog.py` 中移除森彩灵蝶 `pending_two_point` 硬编码，并为直传幻域兽 `柯瑞夏`（`fls`/`1011002`）、`阿玛尔蒂亚`（`fls`/`1011003`）注册区域与精确坐标。
  - **Boss 每日剩余次数校验、防假死与轮询队列**：
    - `engine/automation/core/teleport_track.py`：新增 `parse_daily_remaining()`、`read_daily_remaining()`、`probe_boss_daily_remaining()`，支持中心区域优先扫图、编辑距离 ≤ 1 名称容错（修复 `"Lv、45怯“之翼"` 漏字）、右侧数字紧裁放大兜底（`[0.87, 0.40, 0.985, 0.515]`，`scale=2.5`）、双 `ESC` 关闭卡片+大地图、以及 `_open_map_any()` 跨区域 `open_other` 直接调 `_switch_region_via_world_map()`（禁止按 `M` 误关地图）。
    - `engine/automation/core/teleport_v2.py` & `boss_follow.py`：维护 `last_remaining_challenges` / `last_daily_limit` 并透传 `daily_limit_reached`。
    - `engine/automation/core/boss_runtime.py`：队列改为 **轮询制（Round-Robin）**（每轮各 Boss 各打 1 次再进下一轮）；战斗结束后统一通过地图剩余次数校验是否 `-1`（`target_vanished` 但次数 `-1` 判为已击杀，`victory` 但次数未减报 `daily_count_not_decreased`）；次数为 `0` 时跳过战斗与 `60s` 等待。
    - `engine/automation/core/boss_combat_runtime.py`：收紧 `death_evidence`（`min_hp <= 0.08` 且消失 `>= 5.5s`，或 `min_hp <= 0.25` 且消失 `>= 8.0s`），解决残血动画/丢锁误判击败。
  - **自动战斗升级（移植 OK-AP 核心 + 角色专属连招 + 头像自动识别）**：
    - 新增 `engine/automation/perception/combat_flash.py`：移植 OK-AP 红/黄光十字检测（`960×540` 自适应缩放），战斗中优先抢占 `SHIFT` 闪避（红光）与右键弹反（黄光）。
    - 新增 `engine/automation/perception/xiaoyu_fan.py`：移植 OK-AP 涂山小玉折扇状态检测（分辨率自适应），未结缘重击攒缘结值、结缘后持续普攻。
    - 新增 `engine/automation/perception/team_portraits.py`：复用 `public/gacha-assets/avatars/` 头像与 OK-AP 队伍 HUD 几何比例自动识别 `红宝石` / `源千代` / `涂山小玉`（多尺度匹配阈值 `0.60`，带 `exclude_specs` 同队去重）。
    - `engine/automation/core/boss_combat_runtime.py` & `src/modules/autotask/MapBossPanel.tsx`：默认 `3 → 2 → 1` 轮换，`E` 优先于 `R` 防大招吞键；`红宝石` 入场重击 → `E` → `R` → `Q` → 平 A；`源千代` `E` → `R` → `Q` → 重击 → `32/24` 下平 A（第 16 下补 `E`）；UI 下拉框补充 3 位角色选项并新增「主 C 放 1 号位，辅助放 2/3 号位」提示。
  - **韩服概率公示更新（5 → 6 板块，含装备制作总表）**：
    - `tools/fetch_probability.py`：改为按标题关键词映射 `sectionId`（不再硬编码 `threads[:5]`），抓取全部 6 板块 14 个明细页（`2,740` 行）。
    - 解析官方附件 `직조설계도장비등급획득확률261217.xlsx` 为 `equip` 内联明细页 4 张中文表（`241` 行）并移除附件下载项；补齐剩余韩文表标题与单元格翻译（除 132 件装备原名外 **0 残留韩文**），同步覆盖 `dist/probability.json`。
  - **奇波图鉴整理（5 项）**：
    - `public/kibo-assets/kibo-catalog.json` & `src/modules/kibo/KiboCodexView.tsx`：严格按 `codexNo` 升序排列（`NO.159A 薄金鬼` 归位，移除已完成排后的逻辑）；筛选精简为 `星结未完成`（默认）/ `星结已完成` / `专属奇波` / `重点刷取` / `全部图鉴`；照片放回第一格内部最右边缘对齐（`flex-1 min-w-0` + `ml-auto`）。
    - 从 `C:\Users\admin\AppData\Roaming\com.aptools.desktop\aptools.db` 的 `kibo_progress_v4` 删除 OCR 乱码记录 `codex:NO.157`（`屮`）。
    - 补齐 4 张缺失图标（现 **211/211 齐全，0 缺失**）：`partner-049a.png`（小火球）、`partner-057a.png`（木钉）自 `promilia.wiki`；`kibo-037.png`（库库尔）、`kibo-038.png`（库库尔克）自 `azurpromiliawiki.net`。已同步 `dist/kibo-assets/`。
  - **新增临时脚本（按需清理）**：`engine/tmp_test_all_26_bosses.py`、`engine/tmp_boss_approach_report.json`。
- **测试情况**：
  - Python：`test_boss_daily_count.py` + `test_team_portraits.py` + `test_combat_flash.py` + `test_boss_r1_scene.py` + `test_tasks_boss.py` + `test_recovery_and_dual_channel.py`：`48 passed`；`test_boss_presets.py` + `test_round005_core.py`（全部 25 条预设端到端）：通过。
  - 前端：`npm run lint`（`tsc --noEmit`）通过；`vitest run src/utils/kiboStats.test.ts` `3 passed`；`vitest run src/utils/probabilityTable.test.ts` `8 passed`。
  - 实机日志验证：`怯影之翼`（`ap46_0004`）已成功跑通、自动识别 1 号位红宝石（`0.68`）、完成击杀并正确点开卡片命中 `L№：丷8怯影之翼`。
- **后续待办**：
  - 实机复验刚刚修复的 `daily_probe` 右侧 `X/5` 数字紧裁放大识别、双 `ESC` 关图、跨区域 `xysg ↔ fls` 切换（如 `怯影之翼 → 柯瑞夏`）。
  - 逐个实测其余预设 Boss 与 `源千代` `32` 下平 A 实战节奏，必要时微调 `红宝石`/`源千代` 技能后摇或 `combat_flash` 冷却。
  - 清理临时文件 `engine/tmp_test_all_26_bosses.py`、`engine/tmp_boss_approach_report.json`（若不再需要）。

### 2026-12-19 跑图飞行闭环修复、分段独立传送点与自动高度时长录制（未发布）

- **类型**：Bug 修复 / 体验简化 / 新功能。
- **背景 / 根因**：
  1. `MountController._next_snapshot()` 在 `vision.detect()` 之前同步执行星彩扫描 `frame_hook`，耗时超过 `0.13s` 帧租约导致二次 `validate_frame()` 丢弃有效帧，误报 `mount_not_confirmed (no_frame)`。
  2. `start_align` 跨图传送耗时略超 `30.0s` 时，下一拍 HFSM `start_align_timeout()` 未检查 `ctx.teleport_ok`，直接覆盖为 `alignment_failed` 并报 `teleport_failed`。
  3. `MountVision.inspect()` 的 `flying_hint` 仅凭右侧单一白像素条带比例判定飞行，未要求 `exit_text` 与 `not walk_attack`；且 `MountController._act("fly")` 在 `state="unknown"` 时直接 `wait_for_hud` 不按 `T`/空格，造成空等超时。
  4. 录制阶段未自动采集 `SPACE`/`CTRL` 按住时长，回放时 `route_plan.py` 又把 `climb`/`descend` 设为 `mode="hover"`（松开 `W` 原地悬停），叠加 `no_progress_sec=6.0` 误触发传回起点；`FlightController` 按 tick 释放 `SPACE` 会产生 `+0.4~0.5s` 过冲导致越飞越高；`flight_control.pause()` 在无活跃升降动作时仍刷屏 `altitude_pause`。
  5. 多锚点整图跑图原先只能拆成多条独立路线，且 `routes.schema.json` 未放行 `teleportId` 与 `altitudeEvents[].duration`。
  6. 传送面板点击前串联多次固定死等与高分辨率放大 OCR（`bigmap_locked → card_actions` 达 `6.9~9.2s`）。
- **改动范围**：
  - `engine/automation/core/mount_controller.py`：`frame_hook` 移到 `vision.detect()` 与二次 freshness 校验之后并补 `_check_abort()`；`target="fly"` 遇到 `unknown` 时仍按 `T` 召唤并双跳空格；双跳后按住 `SPACE` 拉升 `ascend_hold_sec`；`initial=true` 改为连续 2 帧确认；`mount_failed` 记录 `ratios`。
  - `engine/automation/perception/mount_vision.py`：`flying_hint` 要求 `fly_box and exit_text and not walk_attack`；记录 `last_ratios`。
  - `engine/automation/runner.py`：接入 `MountController(on_event=...)` 日志与 `beacon_teleport_handler`。
  - `engine/automation/tasks/route_safety.py`：`start_align_timeout()` 已 `ctx.teleport_ok` 时不再覆盖为失败；Level 1 脱困在飞行段改为 `climb_over`（按住 `SPACE` 越墙）；`lost_lock_tick()` 重锁后调用 `progress.rejoin()` 向前吸附。
  - `engine/automation/tasks/auto_route.py` & `route_v2.py`：新增 `beacon_teleport_handler` 支持每个分段 `teleportId` 自动传送并按 `(round, segment.index)` 去重（首轮第 0 段与 `start_align` 同点不重复传送）；`trigger_altitude()` 优先使用录制的 `event.duration`。
  - `engine/automation/core/route_plan.py`：`climb` / `descend` 改为 `mode="move"`，边飞边升降不再松开 `W` 原地悬停。
  - `engine/automation/core/flight_control.py`：仅在有活跃动作或实际松键时发送 `altitude_pause`；实时时钟模式下为升降按键增加带 token 校验的精确定时释放定时器，消除 tick 过冲。
  - `engine/automation/core/navigator.py` & `route_recorder.py`：`RouteSegment` 新增 `teleport_id`、`AltitudeEvent` 新增 `duration`；录制循环自动通过 `GetAsyncKeyState` 监听 `SPACE`/`CTRL` 按住时长写入 `altitudeEvents`。
  - `engine/automation/config/navigation.json`、`tasks.json` & `schemas/routes.schema.json`：`start_align_timeout_sec` 提至 `60.0`、`ascend_hold_sec` 提至 `1.0`、`frame_max_age_sec` 设为 `0.35`、`no_progress_sec` 提至 `12.0`、`corner_angle_deg=35.0`、`corner_min_distance=28.0`；schema 放行 `segments[].teleportId` 与 `altitudeEvents[].duration`。
  - `engine/automation/core/teleport_v2.py`：缩短默认固定等待，紧框 OCR 未命中时优先走 `detect_transport_button()` 视觉兜底；帧宽 `≥ 1920` 时 OCR `effective_scale` 封顶 `1.0`（通用分辨率自适应，低分辨率保留放大）。
  - `src/types/automation.ts`、`src/modules/automation/routeV2Codec.ts`、`RouteV2Panel.tsx`、`TaskConfigPanel.tsx`、`AutomationView.tsx`：移除其他跑图模式选项并统一默认固定飞行（`mountMode = "fly"`）；分段列表新增「段前传送」下拉框；前端类型与序列化保留 `teleportId` 与 `duration`。
  - `engine/markers/egg-marker.png`（新建）：从用户提供的大地图截图提取蛋图标透明模板（`54×64 BGRA`），13 张无蛋实机帧误报基线最高 `0.674`（原图 `1.000`）。
  - `engine/automation/tests/test_recovery_and_dual_channel.py` & `test_mount_and_encounter.py`：新增慢 `frame_hook` 不导致帧过期、`start_align_timeout` 不覆盖成功、`segment.teleportId` 往返与去重、`bright_walk` 不误报飞行等回归用例。
- **测试情况**：
  - `npm run lint`（`tsc --noEmit`）：通过（0 错误）。
  - `node_modules\.bin\vitest.cmd run src/modules/automation/routeV2Codec.test.ts`：`6 passed`（exit code 0）。
  - `python -B -X utf8 -m pytest -q -k "mount or flight or altitude or teleport or recovery or dual_channel or route_v2 or recorder" engine/automation/tests`：`57 passed`（exit code 0）。
  - 后续精准释放定时器与 `rejoin` / 抽稀回归：`test_navigator.py` + `test_route_v2_recorder.py` `19 passed`；`flight/altitude/route_plan/recovery` `23 passed`（exit code 0）。
  - 本机实机 `routes.json` 经 `load_routes()` 校验通过；日志 19→21 实测从 `69 ticks / wp14` 提升至 `274 ticks / wp62`，零 `lost_lock`、零误传回起点、零 `altitude_pause` 刷屏，点传送耗时从 `9.24s` 降至 `3.91~5.67s`。
- **后续待办**：
  - 实机复验 `FlightController` 定时释放后「越飞越高」是否消除及分段 `teleportId` 自动切锚点体验。
  - 补充大世界视角带距离文字的蛋图标截图以接入实时标蛋与整图 PNG 合成。
  - 后续通用兼容性加固：非 16:9 安全区换算、HDR/偏色下的坐骑图标模板识别、自定义键位设置。

### 2026-12-19 对标 OK-AP 双通道兜底/跨地图切换/熔断恢复 + 新增「卡顿优化」模块（未发布）

- **类型**：架构加固 / Bug 修复 / 新功能。
- **背景 / 根因**：
  1. 实机 `11_bigmap_boss_teleport.jpg` 上 OCR 将「炎鬃霸主」误识为「各炎素霸主」（`score=0.62`）、「传送」仅 `0.57`，旧 `teleport_v2.py` 使用严格全等 `==` 且未接入 `detect_transport_button()` 视觉兜底，导致误报 `card_mismatch` 或按钮未确认。
  2. 2560×1440 黑盒帧 `20261219_063204_teleport_region_mismatch_052/ring_0000.jpg` 确认跨区域时「世界地图」按钮位于右下角 `(0.9386, 0.9582)` 而非顶部正中标题，且旧流程遇到 `open_other` 会直接停止。
  3. 缺少全局熔断与分级恢复机制，连续异常易重复操作或卡死。
  4. 用户需要独立的「卡顿优化」页面集中管理蓝原 PC 性能调优项与不可自动改写项说明。
- **改动范围**：
  - `engine/automation/core/recovery_guard.py`（新建）：实现失败三分型（`deterministic` 0 重试、`recoverable_ui` 先 `ESC` 复位最多重试 2 次、`recoverable_nav` 回锚点重试）及连续 3 次全局熔断。
  - `engine/automation/core/teleport_v2.py`：新增 `_title_matches()` 容忍 1 个图标融合字或单字 OCR 误识并拒绝无关名称；「传送」按钮接入 `detect_transport_button()` 视觉兜底；接入 `RecoveryGuard` 与跨地图切换入口。
  - `engine/automation/core/teleport_support.py`：新增 `_switch_region_via_world_map()`（按实机黑盒校准右下角 `(0.85, 0.84, 0.995, 0.995)`「世界地图」按钮，识别目标区域、检测未解锁并二次确认切图结果）与 `_zoom_map()`（拖图连续 2 次无效后自动滚轮缩远）。
  - `engine/automation/perception/bigmap_locator.py`：`identify()` 在 SIFT 特征不足时新增高阈值多尺度模板兜底（`score ≥ 0.88` 且领先次优区域 `≥ 0.12`）。
  - `engine/automation/backends/input_backend.py` & `core/exploration_session.py`：新增受焦点与会话锁保护的 `mouse_wheel(delta)` 统一滚轮接口。
  - `engine/automation/tests/test_recovery_and_dual_channel.py`（新建）：覆盖熔断分型、标题容错/拒错、实机大地图/非地图帧双通道验证、跨地图切换与未解锁拦截、拖图无效缩远。
  - `src-tauri/src/perf_optimizer.rs`（新建）& `lib.rs`：提供只读系统/游戏/启动器/缓存检测及 6 项可逆用户态一键优化命令（高性能电源、游戏模式、关闭后台录制、独显优先、禁用全屏优化、清理着色器缓存）。
  - `src/modules/optimizer/PerfOptimizerView.tsx`（新建）、`src/components/Sidebar.tsx`、`src/App.tsx`、`src/types/app.ts`：侧边栏新增「卡顿优化」模块，区分「可一键优化项（含恢复默认）」与「需手动设置/无法自动修改说明（含游戏内 DLSS/FSR 建议、驱动 Smooth Motion/缓存上限、长时间游玩重启策略、启动器/悬浮窗提示与 HAGS）」。
- **测试情况**：
  - `python -B -X utf8 -m pytest -q engine/automation/tests tools/replay_tests`：200 passed（exit code 0），后续校准黑盒右下角按钮后 `test_recovery_and_dual_channel.py` 5 passed（exit code 0）。
  - `round005_audit --offline --seed 505`：101 PASS / 0 FAIL / 1 NOT_RUN（exit code 0）。
  - `ring_0000.jpg` 实机黑盒帧 OCR 验证：命中 `世界地图 score=0.80 (0.9386, 0.9582)`。
  - `npm run lint`：exit code 0；`vite build`：exit code 0（`PerfOptimizerView` 已打包）。
- **后续待办**：待用户在实机验证跨地图自动切换（弗利斯 → 新芽山谷路线 9）、单轮菜鸡及「卡顿优化」页各按钮实际反馈。

### 2026-12-18 ROUND-004 星彩地图标记、带日期快照与星彩日历（未发布）

- **类型**：新功能 / 自动化与数据可视化。
- **背景 / 根因**：跑图遇闪时只保留屏幕检测框与告警，没有把 8192 地图定位坐标持久化；任务结束后缺少可回看的日期地图快照，星彩日历也只能看到次数。
- **改动范围**：
  - `engine/automation/core/star_markers.py`：新增星彩坐标采集、04:00 游戏日计算、事件载荷补全、SQLite 镜像写入（120 单位 / 60 秒去重）与单轮收集器。
  - `engine/automation/runner.py`、`runner_support.py`、`tasks/auto_shiny.py`：`_star_hook`、`_mount_star_hook` 与刷闪任务接入定位坐标（`ctx.pose` / `locator.last_fix()`），任务结束按条件生成快照并通过管道发送 `star_snapshot`。
  - `engine/automation/core/star_snapshot.py`：使用真实离线底图合成路线轨迹、紫金星标、日期与生成时间水印 PNG；缺少中文字体时回退英文，缺少底图时回退网格画布。
  - `src-tauri/src/db.rs`、`models.rs`、`star_snapshots.rs`、`session_commands.rs`、`lib.rs`：幂等迁移 `star_map_markers` / `star_calendar_snapshots`，新增五个 Tauri 命令、告警/快照事件落库与广播，以及快照读取的目录穿越校验。
  - `src/modules/map/MapAssistantView.tsx`、`mapCanvasRenderer.ts`：当前地区绘制紫金星彩标记、淡紫金光环与悬浮/点击提示，提供「显示星彩标记」开关和「清空今日标记」。
  - `src/modules/kibo/StarCalendarView.tsx` 及子组件：日期行显示「含地图」徽标，下方展示当天快照缩略图、高清放大弹窗和打开本地快照文件夹入口。
  - `engine/automation/tests/test_star_snapshot.py`：覆盖真实底图合成、0/多标记边界、04:00 游戏日、去重落库与钩子定位载荷。
- **关键决策 / 复用**：复用现有 `public/map-assets/overview/*.webp` 底图、`engine/markers/rare-starcolor-lavender.png` 与 `/icons/starcolor-marker.png`；感知目录保持无键鼠输入调用；未引入新依赖。
- **影响与风险**：Rust 数据库结构升级为 schema_version 10，旧表与既有单测保持兼容；星彩地图快照仅在桌面端写入真实目录，浏览器预览模式返回空列表。
- **测试情况**：
  - `python -X utf8 -m pytest engine/automation/tests tools/replay_tests -q`：122 passed（exit code 0）。
  - `npm run lint`：exit code 0，`tsc --noEmit` 无错误。
  - `node_modules\.bin\vitest.cmd run --maxWorkers=3 --minWorkers=1`：16 files / 68 tests passed（exit code 0）。
  - `cargo test --offline --locked --manifest-path src-tauri/Cargo.toml --lib`：32 passed / 0 failed / 2 ignored，编译阶段 0 warnings（exit code 0）。
- **后续待办**：在目标机实跑一轮路线/刷闪任务，确认星彩标记落点、本地快照文件及星彩日历缩略图展示符合预期。

### 2026-12-18 ROUND-003 真实游戏帧标定与回归（未发布）

- **类型**：感知标定 / 自动化测试。
- **背景 / 根因**：旧 mount / collect / loading 感知几何与阈值来自旧引擎合成画面，在真实 1920×1080 HUD 下 mount 与 encounter 失效，真实传送加载画面（深青横幅）也未识别。
- **改动范围**：
  - `engine/automation/config/navigation.json`：按 13 张真实帧重标 mount 右侧快捷键/右下技能栏 ROI 与白字比例阈值、collect 白色胶囊+`[F]` 键区 ROI，并收紧 skip 白块误报区间。
  - `engine/automation/config/combat.json`：新增真实加载深青横幅/无图标特征、精英横向红血条搜索区、近怪铭牌目标特征及阈值。
  - `engine/automation/perception/`：`mount_vision.py` 新增 `inspect` 与多特征分类；`combat_hud.py` 新增真实加载、精英血条、目标铭牌与 `detect_combat_target`；`encounter_vision.py` 接入 `combat_target`；`nav_vision.py` 扩展交互提示胶囊+键区；新增 `map_button_vision.py`。
  - `engine/automation/config/tasks.json` / `core/map_teleport.py`：标定右侧传送按钮 ROI、默认坐标并加入视觉兜底，保留追踪+确认弹窗分支。
  - `engine/automation/tests/` 与 `tools/replay_tests/`：同步旧合成帧到真实 HUD 几何，新增 `test_real_game_frames.py` 覆盖 13 张真实帧。
  - `docs/AUTOMATION_UPGRADE_HANDOFF.md`：补充 `bg_probe_game.json` 实机探针结论与真实帧标定记录。
- **关键决策 / 复用**：沿用配置驱动、纯 OpenCV 与共享帧总线，感知目录不导入任何输入/抓屏模块；保留 legacy 血条与追踪弹窗路径，不引入新依赖。
- **影响与风险**：真机判据基于当前 16:9 1920×1080 HUD；其他分辨率/UI 缩放仍需实机复测。真实抓屏探针确认遮挡下 WGC 满帧，但真实输入/独立桌面游戏渲染与完整跑图 KPI 尚未实测。
- **测试情况**：
  - `python -X utf8 -m pytest engine/automation/tests tools/replay_tests -q`：114 passed（exit code 0）；其中 `test_real_game_frames.py` 7 passed。
  - `npm run lint`：exit code 0，`tsc --noEmit` 无错误。
  - `node_modules\.bin\vitest.cmd run --maxWorkers=3 --minWorkers=1`：16 files / 68 tests passed（exit code 0）。
  - `cargo test --offline --locked --manifest-path src-tauri/Cargo.toml --lib`：29 passed / 0 failed / 2 ignored，编译阶段 0 warnings（exit code 0）。
- **后续待办**：在目标机用真实游戏复跑 15 分钟路线 10 轮、Boss 20 轮与失焦窗口输入/隔离桌面渲染 KPI。

### 2026-12-13 家园派驻：从主菜单自动进入家园中枢并修正误导报错（未发布）

- **类型**：Bug 修复 / 可用性。
- **背景 / 根因**：用户在 Esc 主菜单点「一键派驻」，旧 `Session.enter()` 只在左上角 OCR 读到「家园中枢」时才点「奇波管理」；主菜单不满足这个条件，于是直接去读人数，读不到就抛 `劳作管理人数校验失败（预期 None，读到 None）`，既没导航也没告诉用户该停在哪。
- **改动范围**：
  - `engine/homestead_dispatch.py`：`Reader` 新增 `lines/find_text`（区域 OCR + 全屏回退）；`enter()` 改为用「奇波管理」入口判断页面，找不到就自动点底部「家园中枢」并等待入口出现，再点入口；等待「劳作管理」最多约 3 秒，超时报当前界面；`verify()` 初次读不到人数时给出可操作提示，不再输出 `预期 None`。
  - `src/modules/autotask/DispatchPanel.tsx`：提示改为「停在主菜单或家园中枢即可启动，任务会自动进入奇波管理」。
- **关键决策 / 复用**：入口定位改用 OCR 文本 + 点击文字上方 32px（图标区），保留全屏回退以兼容 UI 改版；未改变派驻/撤回/选人的业务逻辑。
- **影响与风险**：只影响进入阶段；若游戏停在大世界或其它菜单，会明确提示先回主菜单/家园中枢，而不是静默失败。OCR 在极低分辨率或非 16:9 下仍可能定位失败，会给出当前界面标题。
- **测试情况**：
  - `python -m py_compile engine/homestead_dispatch.py` 通过。
  - 用 2560×1440 的真实主菜单截图离线验证：`find_text("家园中枢")` 命中 `(686,1326,172,35) score 0.94`；主菜单上不会误命中「奇波管理」。
  - 0.2.12 安装目录与 0.2.13 测试包的 `engine/homestead_dispatch.py` 已热替换并验证可导入。
- **后续待办**：实机从 Esc 主菜单点「仅扫描预览」，确认自动进入家园中枢 → 奇波管理 → 读到人数；若仍失败，按新错误里的“当前界面”继续定位。

### 2026-12-13 抽卡通道 1 一键从小助手获取（未发布）

- **类型**：新功能 / 流程集成。
- **背景 / 根因**：通道 1 原先只在检测到 `%LOCALAPPDATA%\BlueStarHelper\Backups` 里的 JSON 后给一个导入按钮，用户仍要手动打开小助手、采集、导出、再回来点。用户希望把「从小助手拿 JSON」这一步直接接进通道 1。
- **改动范围**：
  - `src-tauri/src/lib.rs`：新增 `find_gacha_helper` / `launch_gacha_helper`。只从 `%LOCALAPPDATA%\蓝色星原小助手\blue-star-helper.exe` 等固定位置查找，不接受前端传路径；`spawn` 遇到 740 时用 `ShellExecuteW("runas")` 触发 UAC。
  - `src-tauri/src/models.rs`、`src/types/gacha.ts`、`src/services/gachaBridge.ts`：`GachaHelperInfo` 与两个桥接方法。
  - `src/modules/gacha/GachaAnalyzerView.tsx`：新增「从小助手获取」按钮；启动后每 2 秒扫描备份目录，检测到新文件或同文件改写即自动导入，10 分钟超时，可取消。
  - `src/utils/helperBackup.ts`（+ 3 项测试）：备份快照与「新增/改写」判定。
  - `README.md`：抽卡通道 1 补充一键获取；隐私段落改为「识别基于截图；一键获取由已安装小助手完成游戏会话中继，APtools 自身只读 JSON、不抓包」。
- **关键决策 / 复用**：不在 APtools 内复刻 WinDivert + KCP 中继（要带内核驱动、管理员权限和官方会话密钥协商，且与现有隐私承诺冲突），改为复用本机已安装的小助手，APtools 只做编排和导入。
- **影响与风险**：未安装小助手时按钮只给出提示；小助手若只采集不自动落盘，需要用户在小助手里点一次保存；UAC 取消时返回明确错误。
- **测试情况**：
  - `npm run lint` 通过；`vitest run` 14 个文件 54 项通过（新增 3 项备份判定用例）。
  - `cargo test --offline --locked --manifest-path src-tauri/Cargo.toml --lib` 18 项通过、2 项联网忽略。
  - 实机待验证：启动小助手 → 游戏内采集 → 自动导入。
- **后续待办**：确认小助手采集完成后是否自动写 `Backups`；如需彻底免开小助手，需单独立项复刻会话中继。

### 2026-12-13 大地图叠层逐帧 3-DOF 跟踪与位姿锁定（未发布）

- **类型**：稳定性优化。
- **背景 / 根因**：按 M 打开大地图后，叠加路线随缩放漂移。旧链路只对相邻帧做 `phaseCorrelate` 平移；缩放仅在 ORB 对齐失败时用 `0.72–1.35` 七档模板倍率兜底，span 只能跳档；跟踪循环 20Hz（`TRACK_PERIOD=0.05`），overlay 再做约 29ms 指数平滑，缩放时线和地图不同步。
- **改动范围**：
  - `engine/live_tracker.py`：新增 `BigMapAligner.track_motion()`——中央地图 ROI 稀疏 LK + 前后向校验 + `estimateAffinePartial2D`，逐帧求缩放/平移，失败时回退原平移与模板路径；新增 `BigMapStabilizer`——静止 1.2px 死区锁定、连续同向趋势提前解锁、移动 1:1 直通、停手 9 帧重锁；大地图打开时采样周期 50ms → 33ms（`BIGMAP_TRACK_PERIOD`）。
  - `src/modules/map/MapOverlayView.tsx`：前端插值时间常数 29ms → 16ms，避免叠层慢半拍。
  - `tools/bigmap_track_test.py`：用离线 d8 地图合成视口的回归脚本。
  - `package.json` / `Cargo.toml` / `tauri.conf.json`：0.2.13。
- **关键决策 / 复用**：保留原 `track_pan_delta`、`track_zoom_local`、ORB `align` 作为兜底，不删除旧路径；路线仍存 8192 原生坐标，未改数据格式。
- **影响与风险**：LK 在低纹理或大量动画图标处可能失败，此时回退旧链路；静止锁定会在慢速拖动时产生 ≤1.2px 的吸附感。实机需验证 16:9/超宽屏、UI 缩放和边缘地形。
- **测试情况**：
  - `python -B tools/bigmap_track_test.py`：34/34 帧跟踪成功，缩放误差 0.128%、中心误差 0.643%；静止锁定 1 个位姿；移动 12/12 直通；停手后重锁。
  - `npm run lint` 通过；`vitest run` 13 个文件 51 项通过。
  - `npm run tauri build -- --no-bundle` 通过；0.2.13 测试包结构自检通过，仅 `APtools.exe` 与 `engine/live_tracker.py` 相对 0.2.12 变化。
- **后续待办**：实机按 M 拖动/滚轮缩放对照路线贴合度；确认无小地图定位回归后再决定是否发版。

### v0.2.12 · 2026-12-13

- 奇波图鉴会回查漏扫卡位。技能和星结读数不确定时保留已有进度。
- 抽卡每页使用不同缩放比例复核。补历史记录请选择「全池完整重扫补漏」，程序会从末页往回扫描，耗时较长。
- 修复家园派驻启动时的 RapidOCR 接口报错，增强技能筛选和入场提示识别。刷技能前请先打开奇波候选列表。
- 改进低分辨率、偏色和卡顿时的画面识别。原生超宽屏布局仍建议使用 16:9 窗口。

已安装用户请在「设置 → 更新设置」检查更新。首次使用请下载 win64-lite.zip，完整解压后打开 APtools.exe。包内含 Python 和 OCR，界面使用系统 WebView2。请勿手动解压 apdelta.zip。

### 2026-12-13 发布 v0.2.12 精简包与增量更新

- **类型**：发布 / 更新器修复。
- **背景 / 根因**：主程序从 v0.2.11 起超过 32 MiB，MSDelta 默认拒绝更大的源/目标缓冲，`tools/update_delta.py` 创建差分直接抛 `WinError 13`，发布脚本只能退回 32 MB 的整文件补丁。
- **改动范围**：
  - `tools/update_delta.py`：创建差分时传入 `DELTA_FLAG_IGNORE_FILE_SIZE_LIMIT (0x20000)`；应用端仍传 0，旧客户端无需改动即可还原。
  - `tools/test_update_delta.py`：新增 33 MiB 用例，覆盖阈值回归。
  - `version.json`：0.2.12 清单，含 `patch`（0.2.11 → 0.2.12）与 `deltas`（同源直差）。
- **发布资产**：
  - 全量 `APtools-v0.2.12-win64-lite.zip`，164,710,985 字节，SHA256 `eb4ad851888c79a4fd13f26dabccb6c4736b37e78e796978127de1fd9926b9a5`。
  - 整文件补丁 `APtools-v0.2.12-patch-from-v0.2.11.zip`，32,395,438 字节，SHA256 `dc7c0fd241dd2b69b1642cb5845bfeee2d60c4643ab915440b160f7311b7b26b`。
  - 直差 `APtools-v0.2.12-from-v0.2.11.apdelta.zip`，725,441 字节，SHA256 `1d638c358799f05dadec1c594d626854cb925a0671764ee42495e58d85662bde`。
- **关键决策 / 复用**：包体沿用 0.2.11 精简版（系统 WebView2 + 内置 Python/OCR），只替换 exe、9 个引擎脚本与新增 `engine/ocr_core.py`，无文件删除。
- **影响与风险**：0.2.11 客户端装了内置 Python，会优先命中 725 KB 直差；未支持直差的旧版退回 32 MB 整文件补丁；更低版本仍下载全量包。
- **测试情况**：
  - `npm run lint` 通过；`node_modules\.bin\vitest run --maxWorkers=3 --minWorkers=1` 13 个文件 51 项通过。
  - `cargo test --offline --locked --manifest-path src-tauri/Cargo.toml --lib` 18 项通过、2 项联网用例忽略。
  - `python -B tools/test_update_delta.py -v` 5 项通过（含 33 MiB 阈值用例）。
  - `tools/verify_package.ps1 -ZipPath release_portable\APtools-v0.2.12-win64-lite.zip -SkipHash` 通过：扁平结构、必需文件齐全。
  - 回放：0.2.11 基线 + 整文件补丁 → 1069 个文件与目标逐一 SHA256 一致；0.2.11 基线 + 直差还原 → 1069 个文件一致；重新下载线上直差再回放，同样 1069 个文件一致。
- **发布结果**：GitHub Release `v0.2.12` 已发布并上传 3 个资产，API 返回的 size / sha256 digest 与本地一致；GitHub raw 与 CNB raw 的 `version.json` 均已读到 0.2.12。CNB 的 main 与 tag 已推送，但 CNB Release API 返回 403（令牌缺少 `repo-release:rw`），镜像 zip 未上传，清单里的下载地址仍指向 GitHub。
- **后续待办**：在真实 0.2.11 安装目录走一次「检查更新 → 增量下载 → 退出覆盖 → 重启」实机验证；CNB 令牌补 `repo-release:rw` 后可重跑 `tools\publish_cnb.ps1` 补镜像资产。


### v0.2.11 · 2026-12-12

- 地图助手已选奇波的刷新点会同步到游戏的小地图覆盖层，并在按 M 打开的游戏大地图上显示。多选和移除即时生效。
- 恢复顶栏左上角的全局主侧栏按钮。点击可收起或展开，切换页面时保留本次的状态。

已安装用户可在「设置 → 更新设置」检查更新。首次使用请完整解压精简 ZIP 后打开 APtools.exe。Python、OCR 和识别资源已包含在包中，界面使用系统 WebView2。

### 2026-12-12 恢复主导航栏收起和展开

- 在 APtools 顶栏左侧恢复主导航栏按钮。收起后内容区使用空出的 206 像素，切换模块及进入或退出地图小窗时保留本次运行中的侧栏状态。
- 执行 npm.cmd run build 和 node_modules/.bin/vitest.cmd run --maxWorkers=3 --minWorkers=1，51 项前端测试通过。浏览器验证收起、键盘展开、切页和地图小窗往返。回归测试覆盖已选奇波点位的同步和绘制。

### 2026-12-12 小地图覆盖显示已选奇波

- 地图助手按地区发送已选奇波的刷新点。游戏小地图覆盖显示扩展视野内的奇波图标，按 M 打开游戏大地图时同样显示当前地区的点位。
- 奇波图鉴已有的地图选择和地图助手的移除操作会实时同步到覆盖层。两处使用相同图标缓存，图标缺失时显示金色标记。
- 执行 npm.cmd run build 及 node_modules/.bin/vitest.cmd run --maxWorkers=3 --minWorkers=1，前端 51 项测试通过。用模拟定位验证画布初始显示、实时增删、区域过滤和大地图切换。游戏内覆盖位置待实测。

### APtools v0.2.10 精简便携版 · 2026-12-12

解压到新的可写目录，双击 APtools.exe 即可启动。请保留同级 engine、python、public 文件夹。不要直接在压缩包中运行，也不要覆盖正在使用的旧目录。

本次更新
- 默认下载改为约 168 MB 的精简包，保留所有功能。缺少 WebView2 时，运行「启动APtools.bat」可查看微软官方下载地址。
- 家园派驻先核对撤回数量，再按建筑和奇波技能分配。区分牧场、投食点、孵化桩、林果园、采矿场和耕作小屋岗位，加入派驻结果复核。
- 家园任务增加多排建筑定位、磨坊和小铺滚动查找。移除旧的奇波小屋助手。
- 自动刷地图 Boss 只保留柯瑞夏、阿玛尔蒂亚、怯影之翼和森彩灵蝶。刷奇波技能次数请先进入日渡尘影，选好三人队伍再启动。
- 调整星彩提醒与任务悬浮窗间距，优化全局快捷键处理、地图定位恢复、路线和当前位置标识。
- 保留角色攻略界面，更新角色配装、毕业奇波和游戏资料。优化资源识别、图鉴和抽卡记录扫描。
- 抽卡、图鉴、资源及体力识别支持检测居中黑边，家园点击按有效画面换算。加入本地中文 OCR 备用引擎。

运行说明
- Windows 10/11 x64，内置 Python、OCR 模型、视觉库。使用系统 WebView2，启动失败可运行「检查运行环境.bat」。在线更新及在线资料仍需网络。请保持游戏窗口可见并使用默认界面缩放。
- 优先使用 16:9 游戏窗口。原生超宽、非标准 UI 缩放和低清文字的识别准确率可能不同。家园无法确认画面边界时会停止点击。
- 首次使用请核对识别结果，尤其是派驻、出售、孵化等会改变游戏状态的操作。

### 2026-12-12 家园任务按实际布局查找

- home_quick.py 和 homestead_buildings.py 先扫描生产建筑列表，再按列和滚动偏移去重、重新定位孵化桩及磨坊。派驻保持 15 只总上限，优先分配后按现有岗位补足。
- mill_runner.py 和 home_loop/mill.npz 匹配磨坊图案、产物名和生产按钮，多座磨坊共用清单。home_task.rs 从 home_quick.py 启动磨坊。收菜扩大图标搜索范围，背包与小铺支持滚动查找。
- tools/home_layout_replay.py 使用孵化和磨坊两段录像模拟多排、换位及滚动。家园、出售回放和派驻自测通过。仍按 16:9 四列生产建筑布局设计。真实滚动、生产结果和其他账号未实测。


### 2026-12-12 自动任务悬浮提示与默认出售

- auto_task.rs 统一显示任务悬浮框，home_task.rs 接入启动、日志和结束事件，lib.rs 阻止家园运行时另起自动任务。
- sell_runner.py 保留菜名、同卡 ↑35% 和待售栏位检查，点击采用游戏默认数量，取消最大模式、数量、单价和收入识别。HomeQuickSection 已同步说明。
- cargo check 通过。tools/home_sale_replay.py 遮挡数量、单价、收入和模式后离线回放通过。尚未实机验证悬浮窗及交易。


### [2026-12-12 17:37] 一键家园收菜与涨价出售

- 收菜处理收获物品弹窗。HomeQuickSection 与 home_task.rs 将出售排在收菜后，使用 home_quick.py 的前台和暂停检查。
- sell_runner.py 使用 home_loop/price35.npy 校验同一卡片的上箭头与 35%，仅选择名称含腿扒千层或暖洋洋炖菜的全品质料理。最大模式下每次补位后重扫完整四行，核对栏位和预计收入，尝试开启涨幅排序再扫。
- 两张用户截图、tools/home_sale_replay.py 的 17:28:39 录像、原家园回放、npm run build 和 cargo check --offline 通过。回放模拟输入，排序后沿用原帧，未验证实际排序和实机交易。无新增依赖。


### [2026-12-12 17:14] 一键家园收菜、收蛋孵蛋和栗栗花采购

- **类型**：功能完善。旧流程先点建筑管理、未处理已完成的蛋，缺少采购流程。
- **改动**：HomeQuickSection 与 AutoTaskView 新增采购清单及暂停提示。home_task.rs 与 lib.rs 支持取消任务及接收种子数量。engine/home_quick.py 复用家园窗口、输入与 WinRT OCR，按 16:9 画面分别校验双篮子、孵化桩和小铺。engine/home_loop/quick.npz 保存识别特征，已同步 tauri.conf.json 和 bundle_portable_release.ps1。无新增依赖。
- **边界**：采购默认关闭，需自行打开栗栗花小铺，按名称及价格核对后才点击。孵化可能消耗星结卡。未自动寻路，未实机点击或付款，未发布。
- **测试**：npm run lint 通过，npm test 55 项通过。cargo test --manifest-path src-tauri/Cargo.toml --lib --locked --offline 18 项通过，2 项联网用例跳过。python -B tools/home_quick_replay.py <双篮子截图> <12月11日13-56-43录像> <12月12日04-01-07录像> 通过，模拟篮子消失、孵化队列变化、货架重排和总价不符。实际 Esc 入口、奖励弹窗、多个孵化桩循环及游戏前台暂停待实测。


### [2026-12-12 16:54] 常驻显示全局暂停键

- 侧栏、设置、任务 HUD 和地图覆盖层显示当前按键。保存后通过 pause-key-changed 同步。
- npm run lint 通过，npm test 55 项通过，cargo test --offline --locked --manifest-path src-tauri/Cargo.toml --lib hotkeys 1 项通过。未实机核对悬浮窗。

### [2026-12-12 16:12] 自定义快捷键

- 设置支持修改全局暂停、地图小窗和跟随，检查重复与部分保留键。Rust 启动及保存时加载暂停键，受管 Python 任务由主程序统一暂停。独立运行保留 F12。
- npm run lint 通过，npm test 55 项通过，cargo test --offline --locked --manifest-path src-tauri/Cargo.toml --lib 18 项通过、2 项在线测试跳过。Python 两文件 AST 检查通过。未实机验证前后台按键，未发布。

### [2026-12-12 15:50] 装备图鉴独立导航

- 侧栏养成组在角色养成下方增加装备图鉴。App 独立加载原页面，导航类型与恢复列表同步，角色养成移除重复标签，保留配装推荐。
- npm run lint 通过，npm test 53 项通过。未发版，未实机点击验证。

### [2026-12-12 15:33] 直达差分补丁、更新包续传和缓存复用

- **类型**：性能优化，尚未发布。
- **背景**：旧增量按整个文件比较，v0.2.8 → v0.2.9 即使只更新主程序仍要下载 30,224,614 字节。原下载器重试前会丢弃半包。
- **改动范围**：`tools/publish_release.ps1`、`tools/update_delta.py`、`tools/test_update_delta.py`、`src-tauri/src/updater.rs`、`src-tauri/src/download_update.ps1`。已同步 README 和架构交接文档。
- **实现与兼容**：保留原补丁和完整包。对最近 3 个较旧的正式版便携 ZIP 分别生成直达差分。客户端按版本与体积选择，合并校验后复用现有安装方式。下载器支持校验缓存、Range 续传与重试，服务端返回 200 时重新写入。失效缓存仅在新包验证成功后移除。
- **依赖与风险**：复用便携 Python 3.12、Windows MSDelta 和 .NET，无新增第三方依赖。差分生成增加发布端耗时。旧客户端首次升级仍需原包。已改用 .NET SHA-256 避免子进程找不到 Get-FileHash。
- **测试情况**：
  - `cargo test --offline --locked --manifest-path src-tauri/Cargo.toml --lib` 17 项通过，另 2 项通过 `cargo test --offline --locked --manifest-path src-tauri/Cargo.toml --lib updater::tests::live_ -- --ignored --nocapture` 单独验证。已有 home_task.rs 未使用方法警告。
  - `python -B tools/test_update_delta.py -v` 4 项通过。历史包 v0.2.6 → v0.2.9 直达包 680,870 字节，还原程序与目标一致。
  - 隔离样本项目运行 `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File work/fixture/tools/publish_release.ps1 -Version 0.3.0 -SkipBuild -SkipPortable -SkipPush -SkipGithubRelease -SkipCnbRelease`，3 份差分和 1 份普通补丁应用后各 41 个文件与目标相同。
  - `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File src-tauri/src/download_update.ps1 <URL> <临时文件> <SHA256> <大小>` 实测 GitHub 续传末尾 64 KiB，校验及离线缓存复用通过。
- **后续验收**：正式发版前在独立便携副本验证两代新版客户端的下载、退出、覆盖与重启。未改动线上发布或用户安装。

### [2026-12-12] 地图奇波点位改图标 + 多选叠加；夏儿毕业奇波恢复「黄羽阿尔比」

- **类型**：新功能 / 数据修正
- **背景**：
  1. 用户要求地图的奇波点位不要再画成一个金点，改成**该奇波自己的图标**，并且支持**多选叠加**：先点小浮蝶显示点位，再从图鉴点幻蝶，两种奇波同时显示、各用各的图标。
  2. 用户明确夏儿的毕业奇波要保留「黄羽阿尔比」；其余角色按 azurpromiliawiki 的推荐奇波。
- **改动**：
  - `src/stores/useAppStore.ts`：新增 `mapHighlightKibos: MapKiboHighlight[]`，`focusKiboOnMap()` 改为按 `kiboId` 叠加/替换并提示「共 N 种奇波」；新增 `removeMapHighlightKibo(kiboId)`；`clearMapHighlightKibo()` 清空全部，同时维护最后点击的 `mapHighlightKibo` 供自动取景。
  - `src/modules/map/MapAssistantView.tsx`：本区高亮点位改为遍历全部高亮奇波；顶部横幅从单条改成可多选的奇波 chips（图标 + 名称 + 本区/全图数量 + 单个移除 + 全部清除）。
  - `src/modules/map/mapCanvasRenderer.ts`：`TileCache` 增加 `kiboIcons` 缓存，新增 `ensureKiboIcon()` 读 `/kibo-assets/icons/{kiboId}.png`；Layer 5B 从金点改为 26px 圆形图标徽章（金边 + 深色底），图标未加载时先用金点兜底。
  - `src/modules/character/CharacterGuideView.tsx`：恢复 `COMMUNITY_KIBO = { "109002": "黄羽阿尔比" }`，夏儿毕业主推显示黄羽，wiki 的水灵偶 / 晶晶萤作为优质替代；其余角色仍用 wiki 推荐。
- **验证**：
  - 浏览器实测：图鉴搜索「小浮蝶」→ 点位，地图横幅 `小浮蝶 8/8`；再搜索「幻蝶」→ 点位，横幅变成 `小浮蝶 8/8` + `幻蝶 5/5`，地图上同时出现两种不同图标（截图 `map-multi.png`）。
  - `npm run lint` ✅；`npm test` 47 项 ✅。
- **影响与风险**：多选状态只存在内存里（切换模块保留，重启应用清空）；同一格若有多个奇波点位，图标会重叠，后绘制的盖在上面。

### [2026-12-12] 星彩监控回退到 ShinyHelper 同款算法与阈值（修乱报）

- **类型**：缺陷修复 / 算法对齐
- **背景**：用户反馈特殊奇波（星彩）监控会乱报，同时嫌慢；要求对齐本机 `ShinyHelper` 的监控（速度、准确率都还可以）。
- **根因**：上一版为了提速做了两件事，代价是误报：
  1. 把报警阈值降到 `0.84` 立即报、`0.76` 两帧弱确认；
  2. 在 2560×1440 全分辨率上做 12 点粗排 + 前 64 名完整评分。
  ShinyHelper 的做法是**先把画面缩到 641 高**再跑原始 96 点颜色评分，阈值 `0.79`、`0.92` 立即报，其余必须连续两帧落在同一位置 ±48px 才报。
- **改动**（`engine/star_watcher.py`）：
  - 恢复 ShinyHelper 的原始 `StarcolorMarker` 算法与 26 个尺度（10~75px），去掉粗排/步长/提前返回；
  - 检测前把整帧缩到 **641 高**，命中中心按比例换回 2560×1440 坐标；
  - 阈值改为 `0.84` 上限（设置滑杆 0.80~0.90 会被夹到 0.79~0.84）、`0.92` 立即报；非立即报必须连续两帧中心距 <48px；删除 0.76 弱阈值；
  - 主循环 0.07s、采样节流 0.05s，日志记录识别耗时与分数。
- **验证**：
  - 实机 2560×1440 → 识别 1140×641，单帧平均 **48.75ms**（max 53ms）；当前画面最高分 0.659（低于 0.84，不报）。
  - 合成标记：24px / 40px / 60px 得分 0.983 / 0.926 / 0.866，位置误差 ≤1px；无标记画面最高 0.73/0.68，不触发。
- **影响与风险**：识别分辨率降到 641p 后，极小/极远图标可能漏报；这是 ShinyHelper 已验证的取舍。设置里的阈值滑杆仍可调，但最高只到 0.84，避免再出现宽松误报。
- **测试情况**：`python -m py_compile` ✅；实机 `tools/live_verify.py` ✅（定位 6 秒 50 次更新、星彩单帧 48.75ms/0.659）。

### [2026-12-12] 角色页毕业奇波改为全部以 azurpromiliawiki 为准（22 角色）

- **类型**：数据同步
- **背景**：用户要求「毕业奇波改成 azurpromiliawiki 的推荐，所有角色都改一遍，UI 不改」。
- **排查**：逐角色抓 `https://azurpromiliawiki.net/zh-cn/c/{id}/` 的「推荐奇波」与本地 `characterRecommendations.ts` 对比，22 个角色里 **21 个原本已一致**；真正的差异只有两处：
  1. **星临者**：wiki 有 10 只推荐（小芽狐 / 炎晶甲 / 音霸蛙 / 加杜 / 菜鸡 / 霜灵偶 / 水灵偶 / 电音花 / 晶晶萤 / 星云伊欧），本地只存了前 3 只；
  2. **夏儿**：旧版 UI 有一段社区黄鸭修正，把「黄羽阿尔比」插到毕业主推，压掉了 wiki 的水灵偶 / 晶晶萤。
- **改动**：
  - 新增 `tools/fetch_character_recommendations.py`：只更新 `src/data/characterRecommendations.ts` 的 `kibos` 字段，队伍 / 灵子 / 定弦等其它数据保持不动。
  - `CharacterGuideView.tsx` 删除 `COMMUNITY_KIBO` 修正，毕业奇波一律来自 wiki。
  - 星临者补全 10 只；夏儿回到 wiki 的 水灵偶 / 晶晶萤。
- **UI**：不改布局与文案，仍是「推荐毕业奇波与因子方向」+ 毕业主推 / 优质替代卡片，只是数据换成 wiki。
- **测试情况**：`npm run lint` ✅；`npm test` 47 项 ✅；`npm run build` ✅；Vite 预览核对星临者 10 只、夏儿 2 只，卡片来源均标「azurpromiliawiki 推荐」。

### [2026-12-12] 角色图鉴改回上一版（去掉 promilia 技能页）

- **类型**：界面回退
- **背景**：用户明确表示 promilia 版角色页「完全错误」，不需要角色的技能。
- **改动**：
  - 从 `d9b63f2^` 恢复 `src/modules/character/CharacterGuideView.tsx`（832 行）：角色图鉴 / 装备图鉴双 tab，左侧角色列表 + 右侧材料汇总、毕业奇波与因子、套装掉落、武器、灵子、队友；没有角色技能栏。
  - `src/App.tsx` 的「角色养成」改回渲染 `CharacterGuideView`。
  - `CharacterWikiView.tsx` 与 `src/data/characterWiki.ts` 保留但不再被引用（后续要切回 promilia 版可以直接改 import）。
- **影响与风险**：角色页回到手写攻略版（B站 / BWIKI / NGA 口径）；promilia 的 23 角色技能与配队数据不再展示。装备图鉴 tab 随旧版一起恢复。
- **测试情况**：`npm run lint` ✅；`npm test` 47 项 ✅；Vite 预览截图确认「角色养成助手 / 角色图鉴 / 装备图鉴」、材料汇总、毕业奇波、套装与武器均正常，无技能栏。

### [2026-12-12] 坐骑板块重做：50 个可骑乘形态全量 + 去掉速度柱状图，换成可展开的坐骑资料表

- **类型**：数据源替换 / 界面重做
- **背景**：用户实测后指出两件事——①坐骑还是不全；②坐骑页那张 30 档速度分布柱状图“意义不明，不如把位置留给坐骑数据”。
- **排查**：
  - 官方概率公示「坐骑奇波速度」只有 52 行，而且是旧译名（炎豹 / 野猪王 / 风暴鹰 / 夜幕 / 哈罗 / 霸王鲨…），既和客户端叫法对不上，也漏了客户端里确实可骑的森彩灵蝶、绒绒云、雷雷云等。
  - 用户点名的 azurpromiliawiki.net 逐页检查过：207 只奇波详情页里 `骑` / `坐骑` / `速度` 出现次数均为 0，站点本身没有骑乘字段，无法作为坐骑名单来源。
  - promilia.wiki（星原档案室）的奇波图鉴 RSC 载荷里带 `骑乘类型`，详情 JSON 的 `petEcology.mount` 给出骑乘方式、固定速度标记、各模式速度区间与骑乘技能；客户端 3217420 共 **215 只奇波 → 50 个可骑乘形态 / 48 只奇波**，与官方公示的速度数值一致（星鳐游泳 872.7、洛伊莱 850/750.04）。
- **改动范围**：
  - `tools/fetch_mounts.py` 重写：抓 `https://promilia.wiki/pet` 图鉴页（RSC 解析）→ 只对可骑乘形态抓详情（`tools/.cache/promilia/pets/`）→ 生成 `public/mounts.json`（50 条 / 76KB）。每只坐骑含：图鉴编号、属性、种族、阶段、体型、定位、身高、家园工种、特性、骑乘方式、各模式「基准 + 抓到区间」、固定速度、骑乘技能、进化链、获取方式（来源 / 地图 / 进化前置）。
  - `src/data/mounts.ts`：类型改为 `modes` / `traits` / `skill` / `acquisition` / `evolution` / `aliases`，新增属性配色 `elementColor` 与「滑翔」移动方式。
  - `src/modules/gamedata/MountPanel.tsx`：删除 30 档柱状图与相关计算；表格改为「坐骑 / 分类 / 移动方式 / 速度（基准 · 抓到区间）/ 峰值 / 骑乘技能 / 获取」7 列；点任意一行展开图鉴资料、特性、骑乘技能描述、进化链与获取方式；搜索支持旧名（如搜「炎豹」命中「烈豹」）与属性；新增「滑翔」筛选和「图鉴」排序。
- **口径**：速度取 Lv.1 / 饱腹充足的面板基准，抓到后 = 基准 × 0.92~1.10（30 档），不计骑术加成；「固定速度」6 个（乌尔 / 帕莫拉 / 洛伊莱 / 盖娅 / 苗鸡 / 菜鸡的剧情或牵绊形态）。表内「旧称」列出进化前形态（幻蝶 / 夜蝠 / 炎豹 / 野猪王…），这些旧名也能直接搜索；官方概率公示把森彩灵蝶写作「幻蝶」、把怯影之翼写作「夜幕」，已补进别名。
- **依赖变更**：无。
- **影响与风险**：坐骑页不再展示 30 档概率分布；`run/fly/swim` 基础速度字段保留，`tools/fetch_mechanics.py` 的理论极速排行不受影响。苗鸡 / 菜鸡的滑翔形态没有分模式速度，按「滑翔」单模式展示，同时给 `fly` 一个可比基础值。
- **测试情况**：`npm run lint` ✅；`npm test` 10 文件 / 47 项 ✅；`npm run build` ✅；Vite 预览实测：50 行、森彩灵蝶在列、搜「炎豹」命中「烈豹」、滑翔筛选出 4 个形态、展开行正常显示特性与进化链。

### [2026-12-12] 地图定位/朝向/大地图/星彩监控：位移朝向、坏匹配冻结、M 叠层提速与星彩检测 1.4s→0.13s

- **类型**：实机问题修复 / 性能优化
- **背景**：用户跑图后反馈四件事——定位还是会飘到地图外；指针不跟方向、乱指（但实际移动方向是对的）；按 M 的路线叠层延迟明显；星彩监控要等好几秒。
- **根因**：
  1. **乱指**：朝向原本取小地图中心的金色箭头轮廓。实测把实机小地图裁出来跑 `minimap_heading()` 直接返回 `None`（箭头太小 / 颜色偏白，轮廓面积不在 45~330 区间）；拿不到时只能沿用上一帧，偶尔又会锁到旁边的金色 UI，于是“乱指”。位置本身经过多级校验，是准的。
  2. **飘**：跟随时视口直接以 `livePos` 为中心，没有做地图边界夹取；进入夏露露村时前端还把 `xll` 硬映射成 `xysg`，坐标落在 xysg 图上就会跑到岛外。另外单帧坏匹配会把视口一把拉走。
  3. **M 延迟**：大地图 ORB 对齐和每帧的小地图全局搜索共用 2 线程池，按 M 时互相抢线程；对齐图还是 840px / 1500 特征点。
  4. **星彩慢**：`StarcolorMarker.best()` 对 28 个尺度、每个尺度上万个候选逐像素做 96 点颜色相关，2560×1440 实测 **1394ms/帧**，再加 0.25s sleep 和两帧弱确认，告警自然要好几秒。
- **改动范围**：
  - `engine/live_tracker.py`：新增位移朝向（最近 0.55s 位移 ≥6 画布像素且 ≥6px/s 时取 `atan2(dx,-dy)`，0.6 系数平滑）；有位移历史后站着不动冻结最后朝向，不再被箭头带偏；刚锁定尚无位移时才用箭头估计。新增 420px 跳变守卫（坏匹配先冻结显示位置，下一帧落在 120px 内才认）。大地图 ORB 对齐改用独立单线程 `big_pool`，ORB 1500/10 → 1000/8，对齐图 840 → 720px，成功后的复检间隔 0.06 → 0.10s，未锁定时 0.45 → 0.25s。
  - `engine/star_watcher.py`：改成两段式评分（12 点粗排全部候选 → 前 64 名做完整 96 点评分）、候选像素 2px 步长、命中阈值即返回；采样节流 0.12 → 0.08s，主循环 sleep 0.25 → 0.08s。
  - `src/modules/map/MapAssistantView.tsx`：新增 `base:xll` 夏露露村底图，跟随不再把 xll 映射成 xysg；视口中心按**地区有效范围**夹取（xysg / fls 用 8192 全图，xll 只认 3072~5120 的 2048 原生区），`fitFullMap` 也按地区范围取景；区域切换按钮/跨区提示支持 xll。
- **验证**：
  - 实机 `tools/live_verify.py`：6 秒 64 次定位更新；星彩单帧 1080p 平均 **127.55ms**（原 1080p 约 560ms、1440p 约 1390ms）。
  - 实机 8 秒朝向对照：115 次 fix，位移方向 vs 输出朝向 **平均误差 3.8°、中位数 3.4°、100% 在 30° 内**（修复前箭头检测大量返回 None）。
  - 合成样本：把星彩模板贴到实机 1440p 画面 5 个位置，位置误差 ≤1.5px；无模板画面最高分 0.72（低于 0.76 弱阈值），无误报。
- **依赖变更**：无。
- **影响与风险**：站着原地转身时箭头保持最后移动方向（不再追随箭头噪声）；大地图叠层依赖相位相关做帧间平移，ORB 复检频率降低后若某次缩放未被 `track_zoom_local` 接住，可能短暂重锁。`release_portable/APtools/engine/` 已同步两份脚本，便携包不用重新打包就能生效。
- **测试情况**：`npm run lint` ✅；`npm test` 47 项 ✅；`npm run build` ✅；`python -m py_compile` ✅；实机 `live_verify.py` 与朝向对照脚本通过。

### [2026-12-12] 文档：会话交接重写为「第二版」，收全本轮 12 项改动

- **类型**：文档
- **背景**：本轮改动量大（游戏数据 4 个 tab、角色攻略换源、自动任务拆分），旧的交接文档是会话开头写的，已与实际不符；用户要求「把这些改动都写入文档，给后面的新会话看」。
- **改动范围**：`docs/SESSION-HANDOFF-2026-12-12.md` 整体重写（10 节）：
  1. 当前状态（21 个未发布提交、HEAD `d9b63f2`、别自己发版）；
  2. 工程与入口路径表（工程根 / `预览游戏数据.bat` / `预览最新改动.bat` / 交接 / 日志 / 脚本 / 数据产物）；
  3. 已发布版本 v0.2.6~v0.2.9；
  4. 21 个提交一览；
  5. 本轮改动全量清单：游戏数据 4 个 tab（家园奇波 / 坐骑 / 数值底座 / 概率公示，含数据源、脚本、界面、口径、踩过的坑）、角色攻略换 promilia、自动任务三页、角色页栏位顺序；
  6. 数据管线表（脚本 → 产物 → 依赖 → 命令 + 执行顺序 + 外部数据源速查）；
  7. 已知坑 10 条（编码、韩网接口、宽表切段、星彩术语、NGA 折叠、promilia 图标、客户端加密、表格滚动、dev server、CNB 403）；
  8. 验证命令与界面自查清单；
  9. 待办 6 条；
  10. 下个会话开场白。
- **依赖变更**：无。
- **影响与风险**：纯文档。新会话按 §5 能直接定位到每个板块的前端文件、数据 JSON 与抓取脚本。
- **测试情况**：文档改动，无单测；已按 `git log`、`Get-ChildItem` 实测数据核对文中所有提交号、文件路径与数据体积。

### [2026-12-12] 角色攻略改为全量采用 promilia.wiki（23 个角色）

- **类型**：数据源替换
- **背景**：用户确认 promilia.wiki（星原档案室）的角色攻略最准确，要求「全权按照他们上面的来」。
- **数据**：`tools/fetch_characters.py` 抓 `https://promilia.wiki/hero` 的 23 个角色 → `public/character-guides.json`（165KB）。每个角色含：
  - 技能 6 条（标题 + 正文，正文保留官方写法）；
  - 专武奇波（fixedPet）+ 四人配队（formation：槽位、定位标签、奇波名）；
  - 灵子推荐（core 核心 + alternatives 备选，带 职业·SSR/SR）；
  - 三阶段装备（新手 Lv15 / 中期 Lv30 / 高级 Lv45，各 5 个部位）；
  - 装备词条星级区间（按等级段）；属性（英文名 / 阵营 / 种族等）与标签。
- **改动范围**：
  - 新增 `src/data/characterWiki.ts`（类型 + 运行时加载）。
  - 新增 `src/modules/character/CharacterWikiView.tsx`：左角色列表（搜索 / 职业筛选）、右侧概览 + 可展开技能 + 推荐奇波与配队 + 灵子 + 三阶段装备 + 词条区间 + 材料汇总；配队与专武奇波都带「地图 / 图鉴」跳转。
  - `App.tsx` 的「角色养成」改为渲染新页面；删除旧的 `CharacterGuideView.tsx`（830 行手写攻略，数据已被取代）。旧的手写数据文件与单测暂时保留（仅测试用，页面不再引用）。
  - 装备图鉴 tab 原样保留（复用 `EquipmentCodexView`）。
- **依赖变更**：无。
- **影响与风险**：角色攻略内容完全以 promilia.wiki 为准，首次进入需读取 165KB JSON；材料汇总仍来自 azurpromiliawiki（promilia 没有该字段），界面上标注了来源。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅；`npm run build` ✅；抓取日志 23/23 全部成功（技能 6 / 配队 4 / 灵子 1~3 / 装备 3 阶段）；截图核对列表、概览、技能折叠、配队与灵子。

### [2026-12-12] 游戏数据新增「数值底座」板块（移速公式 + 理论极速排行，霆羽兽登顶）

- **类型**：新功能 / 底座数据
- **来源**：NGA《蓝原数据机制导论》v2.17（tid=47985685）§6.6.2 移速模型 / §6.6.3 冲刺动力学 / §6.6.4 饱腹惩罚。该帖正文默认折叠（65 个「点击显示隐藏的内容」块），用 CDP 点开 `button[name=collapseSwitchButton]` 后才拿到 17.2 万字符全文。
- **底座数据**（`tools/fetch_mechanics.py` → `public/mechanics-core.json`）：
  - 面板移速 = ⌊物种基础 × K_个体 × (1 + B_骑术) × K_饱腹⌋，100 点 = 1 m/s；
  - 骑术训练 I / II 各 +5%（满级 +10%）；个体随机 0.92~1.10×（慢 2.76% / 标准 68.37% / 卓越 24.70% / 极限 4.17%，6 只固定 1.00×）；
  - 冲刺基准全游统一 1200（12 m/s），面板不显示；冲刺冷却多数 5.5s；
  - 饱腹惩罚：≥30% ×1.00、10~29% ×0.80、<10% ×0.50；
  - 霆羽兽专属：3.02× 瞬态爆发 + 4.0s 最短冷却。
- **算法结论**：理论极速按「面板极速 → 冲刺峰值 → 冷却」排序，**霆羽兽第一**（900×1.10×1.10 = 1089，冲刺 1200×3.02 = 3624 ≈36.24 m/s，4.0s），同样 900 基础的炎豹只能排第二（1089 / 1200 / 5.5s）。
- **改动范围**：`tools/fetch_mechanics.py`（新）、`public/mechanics-core.json`（新）、`src/data/mechanics.ts`（新）、`src/modules/gamedata/MechanicsPanel.tsx`（新：结论卡 + 公式 + 三个乘区 + 极速排行）、`GameDataView` 顶部 tab 再加一个「数值底座」。
- **依赖变更**：无。
- **影响与风险**：底座数据是「机制帖 + 官方概率公示」的蒸馏口径（个体与骑术按上限计算）；坐骑页仍显示官方基础值，两者不冲突，页面都有口径说明。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅；`npm run build` ✅；脚本自检「理论第一：霆羽兽 900 → 1089（冲刺 3624，冷却 4.0s）」，前 5 名 霆羽兽 / 炎豹 / 利牙虎 / 洛伊莱 / 炽煌龙；截图核对公式、乘区、排行与顶栏。

### [2026-12-12] 概率公示：术语统一为「星彩」+ 11 页按段拆成 32 段（表头与内容对齐）

- **类型**：术语修正 / 结构修复
- **术语**：游戏里是**星彩**，不是星光。`별빛` 全量改成「星彩」：星彩赋予概率、星彩列表、星彩保底、星彩恩赞奇波蛋、星彩的加杜 / 星彩的浮云。概率数据与坐骑数据里「星光」残留 0。
- **表头与内容对不上的根因**：官方一页里叠了多段结构不同的表，段头多种多样——
  1. 整行合并的标题行（星链的「星彩列表 / 各分类异色列表」）；
  2. 两格合并的段头（恒常观测的「基础概率 | 四星以上保底」）；
  3. 表头 rowspan 延续到第一行数据（家园工作能力值里「孵化奇波 / 工作种类 / 工作数量」在数据行又出现一遍）。
  之前只按「第一个百分比行」定表头，于是段头被当成数据行、表头延续被当成数据，表格自然错位。
- **修复**：
  - `split_into_blocks()` 三重切段规则：整行标题 / 上一行还是百分比而这一行像表头 / 标题只有没内容则丢弃；标题单独存 `title` 渲染成标题条。
  - 表头 rowspan 延续：紧跟表头的那一行若重复表头 ≥2 列标签，就并进表头（表头行数 +1 并清掉重复格）。
  - 页面内多张表全量渲染（之前只渲染第一张），并给表格加 `title` 标题条与 `embedded` 模式（外层统一滚动）。
- **结果**：11 个明细页 → **32 段**（观测 8 / 星链 5 / 能力值 15 / 蛋 2 / 回声 2），2513 行；恒常观测 3 段、星链 5 段、家园工作能力值 7 段都各自成表，表头与内容一一对应。
- **依赖变更**：无。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅；`npm run build` ✅；逐页截图核对（奇波因子获取 / 家园工作能力值 / 蛋孵化 / 恒常观测）。

### [2026-12-12] 坐骑：补「基础数据」口径说明 + 修名单切分（50 → 52 只）

- **类型**：数据修正 / 说明补充
- **问题 1**：用户指出坐骑速度要标清是**基础数据**，没有计入骑术等级加成。
  - 修复：坐骑页顶部加说明条——「速度均为基础值，没有计入骑术等级带来的加成；抓到手的速度 = 基础速度 × 30 档随机修正」。
- **问题 2**：用户问为什么没有森彩灵蝶（圣彩灵蝶），怀疑数据不全。
  - 排查：官方概率公示「坐骑奇波速度」原文只列了一组坐骑奇波，`나비`（蝶）在原文里只出现「幻蝶」一只；图鉴里的小浮蝶 / 浮蝶 / 森彩灵蝶都不在列，说明官方没给它们移动速度。**不是漏抓**。界面上已写明这条口径。
  - 同时发现真正的解析 bug：官方名单里有些名字之间**没有逗号**（如「둥실딩 가두（旅程任务）」「별빛의 가두（初始场景）」），按逗号切会连成一条。改成用奇波图鉴名做最长匹配扫描，并保留括号备注（序章 / 旅程任务 / 初始场景 / 活动奖励）与「星光的」前缀。
  - 结果：坐骑 50 → 52 只（补回被连写的 浮浮丁、加杜、星光的加杜、星光的浮云），备注不再被「固定」覆盖。
- **改动范围**：`tools/fetch_mounts.py`（名单扫描 + 跨表拼接）、`public/mounts.json`、`MountPanel.tsx`（口径说明条 + 获取列显示备注）。
- **依赖变更**：无。
- **影响与风险**：速度数值不变，仅名单与说明修正；概率页拆表后速度档位与奇波名单分属两张表，脚本改为拼起来扫，避免只读到第一张表。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅；`npm run build` ✅；脚本自检 52 只、30 档概率合计 100.00%；截图核对说明条与表格。

### [2026-12-12] 星链概率表按段拆分 + 家园/坐骑加「地图 / 图鉴」跳转

- **类型**：缺陷修复 / 交互增强
- **问题 1（排版/结构）**：星链捕获概率页看着很怪。根因是官方那张表把 **5 段结构不同的内容叠在一个 `<table>` 里**（分类异色/星光概率、星光列表、各分类异色数量、奇波分类 1/2/3 三份名单），我当成一张表渲染，于是名单被塞进「异色赋予概率」列下。
- **修复 1**：抓取脚本新增 `split_into_blocks()`——在「一格撑满整行」的标题行处切段，标题单独存成 `title`（不参与表头），其余行按「有没有百分比 / 首行像不像表头」决定表头行数；`ProbabilityTableView` 支持 `title` 标题条与 `embedded` 模式；页面内多张表一次全渲染（之前只渲染第 1 张）。星链页现在是 5 段：概率 / 星辉列表 / 分类 1 名单 / 分类 2 名单 / 分类 3 名单。
- **问题 2（交互）**：家园奇波与坐骑里的奇波名没法跳到地图或图鉴。
- **修复 2**：新增 `src/modules/gamedata/KiboJump.tsx`：按 `kibo-catalog.json` 查点位——有点位的显示「📍N」直接 `focusKiboOnMap()` 跳地图并高亮；没有点位的显示「图鉴」按钮，跳 `奇波图鉴助手` 并定位到该奇波（新增 store 字段 `kiboCodexFocus` + `focusKiboInCodex`；图鉴页消费后把搜索框设成该名字并绕过筛选，保证一定能看到；手动改搜索框即退出定位）。
- **依赖变更**：无。
- **影响与风险**：家园 216 行里 155 只有地图点位、61 只走图鉴；坐骑 50 条里 24 只走地图、26 只走图鉴。概率数据总行数 2543 → 2513（标题行从表体挪到 `title`）。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅；`npm run build` ✅。CDP 实测：星链页渲染 5 张表；点「图鉴」→ 奇波图鉴助手搜索框为「鹰嘴兽」且当前显示 1 项；点「📍」→ 切到地图并提示「已在地图高亮「小星喵」的 5 个刷新点」。

### [2026-12-12] 游戏数据新增「坐骑」板块（速度档位分布 + 各奇波基础速度）+ 一键预览 bat

- **类型**：新功能 / 数据汇总
- **数据来源**：官方概率公示「坐骑奇波速度」（azurpromilia.nexon.com/support/probability 明细页 7970），已在 `public/probability.json` 里，脚本 `tools/fetch_mounts.py` 抽成 `public/mounts.json`。
  - 30 档速度修正区间（0.920~1.100 倍）+ 每档抽取概率（合计 100%）+ 基础速度 800 的实际速度区间（736.0~880.0）；
  - 50 条各奇波基础速度：移动方式（陆行 / 飞行 / 游泳）+ 奔跑 / 飞行 / 游泳速度，固定获取来源单独标注。
- **改动范围**：
  - `tools/fetch_mounts.py`（新）：解析概率数据 → `public/mounts.json`（12KB，含去重：同名但速度不同的「序章固定」与「常规」两条都保留）。
  - `src/data/mounts.ts`（新）：类型、加载器、速度配色（900+ 金 / 800+ 绿 / 700+ 蓝）。
  - `src/modules/gamedata/MountPanel.tsx`（新）：三大类最快卡（陆行 900 炎豹 / 飞行 850 炽煌龙 / 游泳 910 霸王鲨）、30 档速度分布柱状图（覆盖基准 800 的那档高亮）、搜索 + 移动方式 + 只看固定获取筛选、按最快/奔跑/飞行/游泳排序的坐骑表。
  - `GameDataView`：模块顶部 tab 变成「家园奇波 / 坐骑 / 概率公示」。
  - `预览游戏数据.bat`（新）：双击起 Vite dev server 并自动打开浏览器到 127.0.0.1:1420（不用重新编译 Rust，纯看界面用）。
- **口径说明**：wiki 的奇波详情页没有移速字段（只有体型/身高/工种/技能），所以速度数值取自官方概率公示；抓到的坐骑速度 = 基础速度 × 随机速度修正档位。
- **依赖变更**：无。
- **影响与风险**：新增板块；数据随官方概率公示更新，重跑 `tools/fetch_mounts.py` 即可。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅；`npm run build` ✅；脚本自检：30 档概率合计 100.00%、50 条奇波、奔跑 500~900 / 飞行 350~850 / 游泳 650~910；截图核对坐骑页与「飞行」筛选；bat 实跑成功（HTTP 200，自动开浏览器）。

### [2026-12-12] 游戏数据新增「家园奇波」板块（216 只 × 9 工种热力表 + 世界等级加成）

- **类型**：新功能 / 数据汇总
- **来源**：NGA 帖《公测版本全奇波家园能力值评分与天赋细则》（tid=48013187），正文第三节九工种梯队 + 附件 `全奇波家园能力值评分与天赋总表_216只.xlsx`；世界等级加成按用户实测与客户端配置推断补充（帖内该段作者自己也说是错的）。
- **改动范围**：
  - `tools/fetch_homestead_kibos.py`（新）：下载/缓存 NGA 附件 → 解析 xlsx 两个 sheet（216 只奇波 + 1~100 分曲线）→ `public/homestead-kibos.json`（178KB）。
  - `src/data/homesteadKibos.ts`（新）：类型、加载器、体型规则、分数档位配色。
  - `src/modules/gamedata/HomesteadPanel.tsx`（新）：家园奇波页——9 个工种速查卡（最高分 + T0 名单）、搜索/体型/只看正式图鉴筛选、9 工种热力表（点表头切换排序）、右侧「评分实际效果」「世界等级加成」「体型派驻限制」「怎么看这张表」。
  - `GameDataView`：模块顶部加「家园奇波 / 概率公示」两个 tab，家园奇波为默认页。
- **世界等级加成**（本轮补充）：已解锁世界 1 / 2 / 3 / 4~7 对应评分上限 +0/+3/+11/+18、下限 +0/+2/+9/+15，最终封顶 100；降级后保留已解锁最大世界等级的加成。界面上可选世界档位，表格与工种卡按该档位显示实际上限（悬停看基础上限），右栏有换算示例。
- **实现思路**：帖子只给 T0 梯队与附件总表，直接把附件当数据源，避免手抄；热力色按分数档位（75 金 / 70 浅金 / 60 绿 / 50 蓝）渲染，一眼看出谁该派去哪个工位。
- **依赖变更**：前端无新依赖；脚本依赖已装的 `openpyxl`。
- **影响与风险**：新增板块，不改概率公示逻辑；家园数据是"公测版本"快照，官方改动后重跑脚本即可。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅；`npm run build` ✅。数据核对：216 条奇波、9 个工种最高分 75/70 与帖子一致；截图核对默认页、按燃火排序、按大型筛选、切到世界 4~7 后分数 75→93 / 70→88。

### [2026-12-12] 游戏数据：4 个「韩服原表」板块也全部中文化（391 条奇波名对照）

- **类型**：数据对照 / 可读性
- **背景**：上一轮只有观测板块能对上国服官方名，另外 4 个板块（星链捕获 / 奇波能力值 / 蛋孵化 / 回声）仍是韩文奇波名。用户指出「奇波名字都是有含义的，按语义能对上」。
- **做法**：新建 `tools/kibo-name-map.json`（391 条），按语义把韩服名对到 wiki 的 208 个国服奇波名，例如：
  - 同族按形态阶数：`워터링/워터령/워터킹 → 水灵仔/水灵偶/汐灵偶`、`파이링/파이령/파이어킹 → 火灵仔/火灵偶/焰灵偶`；
  - 直译同名：`싹이닭 → 苗鸡`、`고추닭 → 椒鸡`、`배추닭 → 菜鸡`、`구름이 → 浮云`、`뚜루 → 嘟噜`、`가돌리 → 加多利`；
  - 蛋与回声按后缀组合：`별빛 엔잔 키보 알 → 星光恩赞奇波蛋`、`X 에코 → X回声`；
  - 地区与表格文案：`새싹 골짜기 5 구역 그림자 계곡 → 新芽山谷 5 区 影之谷`、`정예 키보 → 精锐奇波`、`해당 대상 없음 → 无对应对象`。
- **实现**：`translate_cell` 改为「最长匹配分词 → 整格对照 → 术语」，短语（如「새싹 골짜기 5 구역 …」）整串都能翻译才输出，不会译一半。
- **结果**：全部 5 个板块 / 11 张表 / 2543 行 / **18599 个单元格，含韩文 0 个**；左栏的「韩服原表」角标与说明条随之自动消失；附件按钮改成「官方附件 N」（原名进 tooltip），界面不再出现韩文。
- **依赖变更**：无。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅；`npm run build` ✅；脚本重跑后用正则统计全部单元格，`剩余韩文格 0`；截图核对星链 / 能力值 / 回声三个板块。

### [2026-12-12] 游戏数据：修好表格滚动，观测板块换成国服官方中文名

- **类型**：缺陷修复 / 数据对照
- **背景**：用户反馈「看不到下面的数据」且「韩文太挤」。
- **根因**：
  1. 数据表外层容器没有高度约束——表格 1800~2885px 直接把 233~546px 的父容器撑破，而父容器是 `overflow:hidden` 且不滚动，所以下面几十行看不到也滚不到；
  2. 板块头部叠了「板块速览表 + 说明条 + 页签 + 附件」，在 900px 高的窗口里吃掉一半以上高度，表格只剩一小条；
  3. 观测板块的表体是韩服原文（角色/灵子名 + 表内标签）。
- **改动范围**：
  - `ProbabilityTableView`：外层改 `h-full min-h-0 overflow-auto`，表格自己滚；单元格内边距 `px-2.5 py-1.5 → px-3 py-2`（不再挤）。
  - `GameDataView`：去掉与页签重复的「板块速览」表；板块标题与明细页标题去掉韩文副标题；说明条只在该板块仍有韩文名时出现。
  - `tools/fetch_probability.py`：新增 79 条「韩服名 → 国服官方名」对照——21 个角色、20 个四星灵子、23 个三星灵子、5 个五星灵子标题、5 个卡池名（弦定 / 羁点 / 恒常 / 恒序 / 始源观测）以及表内固定文案。对照来源是国服官网《概率公示》的 5 张官方图；三星 / 四星灵子按「集合 1:1 对应」处理（先语义对上确定项，剩余项唯一配对）。
- **结果**：观测板块（5 个卡池 / 322 行）**全文 0 韩文**；其余 4 个板块（星链 / 能力值 / 蛋孵化 / 回声）在左栏标「韩服原表」，进入时顶部提示名字为韩服原文——国服没有这 4 个板块的中文公示，也没有可用的中韩对照。
- **已知偏差**：涂山小玉的 2 个灵子标题（折纸寄心 / 花之舞步）与 5 个五星灵子标题（月下之谜等）国服公示图未单列，是按语义直译的，若之后拿到官方名可直接改 `NAME_MAP`。
- **依赖变更**：无。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅；`npm run build` ✅。CDP 量测：表格内容 1800px、容器 544px、`scrollHeight 1800 > clientHeight 544`，滚到底 `1256/1256`；表内 `hangul=false`。

### [2026-12-12] 游戏数据：概率表内文字全部中文化（实体名保留韩服原名）

- **类型**：体验优化 / 数据可读性
- **背景**：概率表抓自韩网官方公示，只有表头做了中文对照，表体的 `미적용`、`일반형`、`보라색`、`연속 5 회 미획득 후 확정 획득`、`1 개`、`40~60 점` 等标签仍是韩文，整屏看不懂；页尾还有一整段韩文规则说明。
- **改动范围**：
  - `tools/fetch_probability.py`：`translate_cell()` 逐格翻译表体（术语词典扩充约 50 条：不适用 / 普通型 / 保底型 / 紫色·金色·蓝色 / 连续 5 次未获得后必定获得 / 点火·耕种·伐木·采矿 / 新芽山谷·呼啸平原 等），并统一处理 `N 개 → N 个`、`a~b 점 → a~b 分`、`a~b 배 → a~b 倍`、`4 성 → 4星`；韩文规则原文不再写入 JSON。
  - `src/modules/gamedata/ProbabilityTableView.tsx`：表头不再做「中文 + 韩文小字」双行（数据已逐格翻译），只渲染一行中文。
  - `src/modules/gamedata/GameDataView.tsx`：删掉折叠的韩文说明块；在每个板块顶部加一条说明——表内实体名（角色 / 灵子 / 奇波 / 回声 / 蛋）仍是韩服原名，原因是国服只公示观测卡池的图片、没有可抓取的中文表，客户端数据加密，为避免编造译名（音译与游戏内叫法对不上）暂不翻译。
- **实现思路**：翻译只对「确定的术语」生效，翻不出来的（实体名）原样保留；用 `translate_cell` 兜住带数字的格式串，避免逐条写死。
- **关键决策**：名字不做音译。名字要改必须有一份官方中韩对照；目前只有观测板块的角色/灵子能从国服官方图核对，其余 4 个板块（星链 / 能力值 / 蛋孵化 / 回声）没有中文公示源。
- **依赖变更**：无。
- **影响与风险**：数据体积 610KB → 581KB；表内文字变中文但实体名仍是韩文，属于已知限制并在界面上标注。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅；`npm run build` ✅；抓取脚本重跑（11 页 / 2543 行），表体含韩文的格子从 100% 降到 24.7%（剩下的全是实体名）；截图核对观测/奇波能力值/蛋孵化三张表。

### [2026-12-12] 自动任务拆成三个独立任务页（地图 Boss / 刷银币 不再共用界面）

- **类型**：重构 / 体验优化
- **背景**：自动任务原来是一个「共用工作台」：两个任务卡片并排，下面的控制区随选中任务左右换列、右上日志两边共用。结果地图 Boss 和刷银币的参数、启动按钮、日志全挤在同一屏，看不出当前在操作哪个任务，也容易在错误的页面上点启动。
- **改动范围**：
  - `src/modules/autotask/AutoTaskView.tsx`：只保留任务列表（一键家园 / 地图 Boss / 刷银币）与运行状态订阅、暂停、断点刷新，按选中任务渲染对应页面。
  - `src/modules/autotask/MapBossPanel.tsx`（新）：地图 Boss 独立页——自己的标题与「已选 N/M 个首领 · 共 N 次」、继续/启动队列、筛选与批量选择、次数与开关、Boss 列表、职业策略、执行顺序预览，右侧是本任务日志 + 录屏标定清单 + 清除断点。
  - `src/modules/autotask/SilverFarmPanel.tsx`（新）：刷银币独立页——自己的标题、每只施放次数、图鉴筛选开关与进度摘要、五个启动动作（开始/继续、从头开始、测试点击、试跑两场、试跑换批），右侧是本任务日志，有断点时提示「第 N/M 步」并可清除。
  - `src/modules/autotask/autoTaskShared.tsx`（新）：状态徽章与暂停按钮、运行日志面板、开关行等两个页面共用的基础件。
- **实现思路**：壳只做路由与状态；Boss 队列/职业配置留在 Boss 页、奇波循环参数留在银币页，各页卸载后配置从 localStorage 读回，互不干扰。
- **行为保持**：`startTask` 的 payload（`map_boss:...|classes=...`、`silver_farm:mode:次数[:nocodex]`）、`emergencyStop`、断点清理、localStorage 键（`aptools_boss_queue_v1` / `aptools_boss_slot_classes_v1`）全部沿用，只是入口拆到各自页面。
- **依赖变更**：无。
- **影响与风险**：纯前端结构拆分，不改后台任务协议；同一时间仍然只能跑一个任务（后台限制不变），界面上每个任务页各自显示「待机/运行中」状态。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅；`npm run build` ✅。headless Edge 截图核对：地图 Boss 页、刷银币页、一键家园页各自独立；切到刷银币再切回地图 Boss，队列（16/23 · 80 次）与执行顺序完整保留。

### [2026-12-12] 角色图鉴栏位重排：材料 → 毕业奇波 → 套装副本 → 队友

- **类型**：体验优化 / 版面调整
- **背景**：右栏原来的顺序是「总览（材料塞在卡里）→ 培养推荐 → 队友 → 左栏（套装 + 武器 + 毕业奇波）/ 右栏（灵子）」。材料不是独立块，看完材料要跨过队友才能看到奇波和套装，视线来回跳；「培养推荐」那张卡把队伍/奇波/灵子/定弦又列了一遍，和下面各块重复。
- **改动范围**：`src/modules/character/CharacterGuideView.tsx`
  - 「数据汇总（周本素材 + 升满 12 阶总计）」从角色总览卡里拆出来，成为紧跟总览的独立卡片。
  - 左栏（7 列）：**推荐毕业奇波与因子方向 → 推荐套装与所属掉落副本**。
  - 右栏（5 列）：**灵子（毕业与下位）→ 武器（毕业与过渡）**，两格装备放一起。
  - 「推荐队友与队友携带奇波」从中间挪到整页最底部，恢复通栏三列布局。
  - 删除重复的「培养推荐（队伍 / 奇波 / 灵子 / 定弦）」卡片——这四项在总览的「主流配队参考」与下面各块里都有，删掉不丢信息。
- **实现思路**：只做整块搬移与一处卡片的删除，块内内容、样式、交互（看养成 / 去地图抓捕 / 材料图标）全部不动；搬移后左右栏各两张卡，列宽仍是 7 / 5。
- **依赖变更**：无。
- **影响与风险**：纯版面调整，不改数据结构与交互；`CHARACTER_RECOMMENDATIONS` 仍被「推荐毕业奇波 / 主流配队」使用，只是不再单独成卡展示。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅；`npm run build` ✅。headless Edge 截图核对滚动全流程：总览 → 材料 → 左栏奇波 / 右栏灵子+武器 → 左栏套装副本 → 底部通栏队友，最后一块完整可见。

### [2026-12-12] 新增「游戏数据」模块：韩网概率公示 5 板块

- **类型**：新功能
- **背景**：韩网 `azurpromilia.nexon.com/support/probability` 是官方的概率公示页，5 个板块（观测 / 星链 / 能力值 / 蛋孵化 / 回声）分散在 5 条公告 + 11 个明细页里，查一次要跳十几个页面。侧边栏「其他」下新建「游戏数据」承载这些表。
- **改动范围**：
  - 导航壳：`src/types/app.ts`（`NavModuleId` 增加 `gamedata`）、`src/stores/useAppStore.ts`（`VALID_MODULES` 同步，避免会话恢复时被判为非法模块）、`src/components/Sidebar.tsx`（「其他」组首位，`Database` 图标）、`src/App.tsx`（渲染分支）。
  - 模块主体：`src/modules/gamedata/GameDataView.tsx` + `ProbabilityTableView.tsx`。打开即概率表：左侧 5 个板块，右侧板块内的明细页 tab、官方附件、官方说明折叠区；宽表统一「多行表头 + 表体 + 分组标题行」渲染，>40 行时出现行过滤器。
  - 数据：`tools/fetch_probability.py`（新增抓取脚本）、`public/probability.json`（610KB，2026-12-12 抓取）、`src/data/probability.ts`（类型 + 运行时 fetch 加载，带模块级缓存）、`src/utils/probabilityTable.ts`（表格判读纯函数）、`src/utils/probabilityTable.test.ts`（7 项用例）。
- **实现思路**：
  - 概率页是 Next.js 客户端渲染，初始 HTML 里没有表。排查出真正的数据链：`/api/community/board/8067/threads` 拿 5 条公告 → 用 headless Edge + CDP 渲染 `/support/probability/{threadId}`（正文由前端渲染，正文表格、`a.thread_files__link` 附件、`m.nexon.com/probability/{id}` 明细链接都在 DOM 里）→ 明细页是**静态 HTML**，直接 HTTP 抓。
  - 官方表格是 Excel 粘进 HTML 的宽表，留了大量 `colspan/rowspan`：解析时展开成二维网格，相邻同文格子合并回 `colSpan`；`headerRowCount` 取「第一个出现百分比的行」，并夹在 3 行以内（合并单元格会把表头堆到上百行）；「一格撑满整行」的行记为 `dividerRows`，渲染成分组标题条。
  - 韩文只对照确定的术语（板块名、表头、星级/类型），角色与物品名保留韩文原文，界面同时显示中文标题 + 韩文小字，不做机器翻译。
  - 数据放 `public/probability.json` 运行时读取，不打进 bundle（610KB），与 `kibo-assets` / `map-assets` 的既有做法一致。
- **关键决策**：星链捕获概率与奇波综合/详细能力值概率的「表」只在官方 xlsx 附件里（交互式计算表，输入剩余 HP、连接力等才有结果），不做解析，界面给出附件直链 + 板块说明，不硬造表。属性克制图不做（用户明确不要这个入口）。
- **依赖变更**：无（前端零新依赖）。抓取脚本依赖 Python 侧已安装的 `websockets` / `beautifulsoup4` / `lxml`。
- **影响与风险**：新增模块，不改既有模块逻辑；`NavModuleId` 增加枚举值，`VALID_MODULES` 同步后老会话里被记住的模块名不受影响。概率数据是快照，官网更新后需重跑 `python tools/fetch_probability.py`。
- **测试情况**：`npm run lint` ✅；`npm test` 10 files / 47 tests ✅（新增 `probabilityTable.test.ts` 7 项）；`npm run build` ✅。另用 headless Edge 打开 `127.0.0.1:1420` 截图核对：5 个板块切换、宽表表头与分组行、594 行蛋表行过滤，均正常。

### [2026-12-12] 新增「启动时自动检查更新」开关

- **类型**：新功能
- **背景**：更新一直是手动点「检查更新」，想第一时间拿到新版本的人容易忘记。
- **改动**：设置 → 更新新增开关，默认开启。启动 APtools 后 2.5 秒静默检查一次本体更新，只有发现新版本才提示；已是最新或检查失败都不打扰。
- **实现**：`AppSettings` 新增 `autoCheckUpdate`（Rust 端 `#[serde(default = "default_true")]`，老配置自动视为开启）；`checkUpdates(silent)` 支持静默模式。
- **测试**：`npm run lint` ✅；`npm test` 9 files / 39 tests ✅；`cargo test --lib` 15 passed / 2 ignored ✅；`npm run build` ✅。

### [2026-12-12] 角色图鉴：升级/突破材料汇总替换旧规划面板

- **类型**：内容完善 / 体验优化
- **背景 / 根因**：原「升级与突破材料规划（银币/灵子）」整块只有 4 条泛泛文案（“风属性微粒与结晶”“对应首领掉落”），既不能照着刷，又占了角色页一大块版面；且 BWIKI 已停更，数据源改到 azurpromiliawiki.net。
- **改动范围**：
  - `tools/fetch_character_materials.ps1`：按角色 id 抓 `azurpromiliawiki.net/zh-cn/c/{id}/`，解析「往厄残影（周本）素材」与「升满 12 阶所需素材总计」，总计中排除元素微粒；带本地缓存。
  - `public/character-materials.json` + `src/data/characterMaterials.ts`：22 个角色的周本素材（如佩佩：悖论的利爪 ×24，暗焰兽）与升满总计（尤尼 ×584,000 + 周本素材 ×24）。
  - `src/modules/character/CharacterGuideView.tsx`：删除旧规划面板与阶段/打勾状态（含 localStorage 键），在角色头部卡片「主流配队参考」下方新增材料汇总：周本素材一行 + 升满 12 阶总计 chips，标注来源与日期。
- **实现思路**：数据离线生成、随包发布，不在运行时请求 wiki；UI 只读静态数据，保持离线可用。
- **关键决策**：周本素材按角色不同（暗焰兽 / 双翼之舞 / 灾陨者三只，各 24 个）；总计只保留尤尼与周本素材，元素微粒、天赋书与角色经验不入表。
- **依赖变更**：无。
- **影响与风险**：删除的是纯展示面板与其本地进度数据，不影响角色攻略、装备图鉴与抽卡；旧 localstorage 键不再读取（残留可忽略）。
- **测试情况**：`npm run lint` ✅；`npm test` 9 files / 39 tests ✅；`npm run build` ✅。

### [2026-12-11] 关闭窗口行为改为「直接退出 / 最小化到托盘」二选一

- **类型**：体验优化
- **背景 / 根因**：原先只有一个「关闭时最小化到托盘」开关且默认开启，新用户点右上角 X 后以为程序已经退出，实际还在托盘里跑监控；想彻底退出的人也只能去托盘菜单里找，设置页没有显式选项。
- **改动范围**：`src/modules/SettingsView.tsx` 常规页把该开关换成两个互斥按钮：
  - **直接退出**：关闭窗口即结束程序，后台监控、自动任务与画面识别一并停止；
  - **最小化到托盘**：体力倒计时、闹钟提醒与特殊奇波监控继续驻留，点托盘图标恢复窗口。
  - 按当前选择实时切换说明文案，并补充托盘位置（可能收在 `^` 里）与「托盘菜单的完全退出不受此设置影响」的提示。
- **实现思路**：沿用现有 `settings.closeToTray` 布尔值（`true` = 最小化到托盘，`false` = 直接退出），不新增字段、不改 Rust 的 `CloseRequested` 分支与托盘菜单，老配置无需迁移；右上角 X 的悬浮提示仍按该值显示。
- **依赖变更**：无。
- **影响与风险**：只影响设置页展示与文案，真正的关闭行为仍在 Rust 端按同一布尔值执行；切换后立即写库生效。
- **测试情况**：`npm run lint` 通过；`npm test` 9 个文件 / 39 项通过；`npm run build` 通过。

### [2026-12-11] README 重写为面向用户的手册式说明（v0.2.7）

- **类型**：文档
- **背景 / 根因**：原 README 只讲架构与发版命令，新用户拿到 zip 后仍不知道解压到哪、先跑哪个 bat、各模块怎么用；发版细节又把真正需要的信息挤到了后面。
- **改动范围**：`README.md` 整体重写。
  - 结构：下载入口 → 解压目录约定 → 快速开始 → 功能总览 → 九个模块使用手册 → 快捷键 → 数据与隐私 → 常见问题 → 从源码运行 → 维护者发版。
  - 发版相关（便携包约定、增量更新、CNB）收进 `<details>` 折叠块，不再占据首屏。
  - 版式对齐 `shiny-helper` 的 README：居中图标 + 徽章 CTA + 锚点导航 + 表格 + 折叠 FAQ。
- **实现思路**：所有数字与路径都对着仓库现状核对（图鉴 210 种、传送信标 26 个、内置路线 5 套、武器 20 把 / 套装 10 套、头像 44 张、数据目录 `%APPDATA%\com.aptools.desktop`），不写未经验证的能力。
- **依赖变更**：无。
- **影响与风险**：纯文档，无代码影响；GitHub 首屏会直接显示下载与快速开始。
- **测试情况**：文档改动，无单测；逐条对照 `src/`、`public/`、`tools/` 与版本清单核对，相对图片路径 `public/app-icon.png` 在仓库内存在。

### [2026-12-11] 抽卡期望校准为 58.3 抽/金（v0.2.7）

- **类型**：数据校准 / 体验修复
- **背景 / 根因**：卡池期望此前用基础出金率 1.6% 直接取倒数得到 62.5 抽，没有计入 80 抽保底带来的提前出金。实际综合出货率约 1.72%，对应期望 58.3 抽；沿用 62.5 会让正常水平的玩家被判成“略非 / 非酋”，综合概率一栏也和这件事对不上。
- **改动范围**：
  - `src/types/gacha.ts`：四个 80 抽保底卡池（弦定观测 / 羁点观测 / 角色常驻 / 灵子常驻）`expectedPity` 62.5 → 58.3；新手池仍按 50 抽保底、期望 25。
  - `src/utils/gachaAnalyzer.ts`：无五星数据时 `overallExpectedFiveStarPity` 的兜底值同步改为 58.3。
  - `src/modules/gacha/GachaAnalyzerView.tsx`：分池图表的兜底值同步；「五星总数 / 综合概率」不再写死 `1.60%`，改为按期望换算（58.3 抽 → 1.72%），避免同一屏出现两套口径。
  - `src/utils/gachaAnalyzer.test.ts`：运势档位断言改用 58.3，并新增「所有 80 抽卡池期望均为 58.3」的回归用例。
- **实现思路**：只改期望基准与展示文案，运势分档比例（0.48 / 0.68 / 0.90 / 1.06 / 1.15 / 1.23）保持不变，历史记录的 `pityUsed` 与平均出金算法不动。
- **依赖变更**：无。
- **影响与风险**：只影响期望线、运势称号与综合概率展示，不改已入库数据；旧截图里的「期望 62.5 抽」属于修复前口径。
- **测试情况**：`npm test` 9 个文件 / 39 项通过（新增 1 项）。

### [2026-12-11] 增量更新：变更文件补丁 + 全量回退（v0.2.6）

- **类型**：新功能 / 更新体验
- **背景**：全量便携包 110.5MB，其中 `python\` 占 77.2MB（1683 个文件，极少变）、`APtools.exe` 28.8MB、`engine\` 4.2MB。每次发版都重下 Python 运行时没有必要。
- **方案**：变更文件补丁（A 方案）。
  - `version.json` 新增 `patch: { fromVersion, url, size, sha256 }`。
  - 发布脚本保留上一版基线，逐文件 SHA256 比较，只打包变化/新增文件，并写 `_delete.txt` 记录删除项。
  - 更新器仅在「补丁 fromVersion == 当前版本」时提供增量；否则回退全量。
  - 安装脚本分全量/补丁两种模式：补丁先按 `_delete.txt` 删除旧文件，再 `robocopy /E` 覆盖；失败自动重开旧版。
- **改动范围**：
  - `src-tauri/src/models.rs`：`UpdateCheckResult` 增加 `patchAvailable/patchFromVersion/patchUrl/patchSize/patchSha256`。
  - `src-tauri/src/updater.rs`：解析 `patch`、检查版本匹配、补丁安装脚本、`install_update(is_patch)`；新增 patch 清单单测。
  - `src/types/app.ts` / `nativeBridge.ts` / `SettingsView.tsx`：增量/完整两个下载按钮、增量进度、安装提示与「改下完整包」。
  - `tools/publish_release.ps1`：基线提取/更新、逐文件 diff、补丁 zip、`patch` 清单字段、补丁资产上传；CNB 推送改为直连。
- **测试情况**：
  - `cargo test --lib` ✅ 15 passed / 2 ignored（新增 patch 清单解析与补丁安装脚本断言）。
  - `npm run lint` ✅；`npm test` ✅ 9 files / 38 tests。
  - 发布时生成 0.2.5→0.2.6 补丁：**1 个变化文件、0 个删除、30,224,481 字节（28.8 MB）**，比全量 110.5MB 省 74%。
  - 沙盒实测：解压 v0.2.5 全量包 → 覆盖补丁 → `APtools.exe` 从 0.2.5 变为 **0.2.6**，`检查运行环境.bat` 三项全 `[OK]`。
  - CNB 清单实测：v0.2.6，`patch.fromVersion=0.2.5`、`patch.size=30224481` 正常；应用 `live_manifest_check` 仍以 CNB 为主源。
  - 前端 bundle 已包含 `patchAvailable` / `增量更新` / `安装增量补丁` / `改下完整包`。
- **发布**：v0.2.6 GitHub Release 已上传两个资产：
  - 全量 `APtools-v0.2.6-win64-portable.zip`，115,899,323 字节，SHA256 `027cd8f2c118470f30ce1985e19c32f0d760050122f8a75617e169a4c6d8b992`
  - 补丁 `APtools-v0.2.6-patch-from-v0.2.5.zip`，30,224,481 字节，SHA256 `1adf1f3d52d9d532e9f455fda7235976effa227bd04178bb08428ab84a650ea1`
  - CNB `main` / `v0.2.6` 已同步，CNB 清单包含 patch 字段；CNB Release 附件仍因令牌缺 `repo-release:rw` 未上传。
- **说明**：0.2.6 是第一个支持增量的版本，0.2.5 旧版不认 patch 会走全量；真正的日常增量从 0.2.7 开始。

### [2026-12-11] 修复 CNB 更新源直链与推送卡死（v0.2.5）

- **类型**：Bug 修复 / CNB 接入
- **背景**：用户存好 CNB 令牌后执行 `set_cnb_token.ps1 -Publish`，进程卡住；同时 CNB 地址一直返回 HTML 404。
- **根因 / 排查**：
  1. `git push cnb` 走了 `HTTPS_PROXY=127.0.0.1:7890`，`git-remote-https` 连接停在 `CloseWait`；清空代理后直连 12 秒推送成功。
  2. CNB 文件直链格式是 `/-/git/raw/main/...`，不是 `/-/raw/...`；旧地址对任何文件都返回 HTML 404。
  3. CNB 访问令牌缺少 `repo-release:rw`，创建 CNB Release 时返回 `errcode 10023`。Git 推送与清单读取不受影响。
- **改动范围**：
  - `src-tauri/src/updater.rs`：CNB 清单地址改为 `/-/git/raw/main/{version.json}`。
  - `tools/publish_cnb.ps1`：git push 前清空 `HTTPS_PROXY/HTTP_PROXY/ALL_PROXY` 并加低速超时；Release 创建失败时不再中断，跳过附件上传但继续校验 CNB 清单。
  - `README.md`：CNB 直链改为 `/-/git/raw/main/version.json`。
- **实测**：
  - `git push cnb main` ✅ 直连 12.2 秒；`main` + `v0.2.4`、`v0.2.5` 均已上 CNB。
  - `https://cnb.cool/ao1sora/APtools/-/git/raw/main/version.json` ✅ 200，`version=0.2.5`，匿名可读。
  - 应用真实检查 ✅ `source=CNB（国内直连） current=0.2.5 latest=0.2.5`，0.43 秒；CNB 已成为主源，GitHub 作为回退。
  - CNB Release 创建仍 ❌ 403（token 缺 `repo-release:rw`）；CNB 侧的 zip 镜像暂未上传，`version.json` 的下载地址仍指向 GitHub。
- **发布**：v0.2.5 GitHub Release，资产 SHA256 `6061948e5114c5716c72d785b1355afd8a39cfee08d9818a08d6c14ccfc6e3ed`；CNB `main` 清单同步为 0.2.5。
- **后续待办**：如需 CNB 侧 zip 镜像，给令牌补 `repo-release:rw` 后重跑 `tools\publish_cnb.ps1`；不加权限也不影响双源检查与更新下载。

### [2026-12-11] 精简便携包：移除旧 bat，更新器安装时清理残留（v0.2.4）

- **类型**：打包清理 / 体验
- **背景**：用户要求把可删的 bat 都删掉再发 GitHub 包。这些手动执行器在「自动任务 → 一键家园」上线后已被 UI 覆盖，留在包里只会造成入口混乱。
- **删除的文件**（`release_portable\APtools`）：
  - `一键收菜.bat`、`自动出售.bat`、`自动孵化.bat`、`自动孵化（演练·不点击）.bat`、`自动磨坊.bat`、`查看图鉴技能进度.bat`
  - `更新并启动.bat`（发布包内没有 `.new`，旧升级方式已被内置更新器取代）
  - `验证说明-定位重写.txt`
- **保留**：`APtools.exe`、`engine\`、`python\`、`启动APtools.bat`、`检查运行环境.bat`、`使用说明.txt`。
- **更新器联动**：`src-tauri/src/updater.rs` 的覆盖安装脚本新增旧文件清理，老用户从 0.2.3 升级到 0.2.4 时 `robocopy` 之前会先删掉上述 bat/说明，不会残留。
- **文档**：`tools/packaging/使用说明.txt` 删除旧 bat 与 `更新并启动.bat` 的描述，改为「内置更新器 / 解压新 zip 到新文件夹」，并注明数据目录 `%APPDATA%\com.aptools.desktop` 不变。
- **测试情况**：
  - `cargo test --lib` ✅ 14 passed / 2 ignored；安装脚本单测新增「一键收菜.bat / 更新并启动.bat」清理断言。
  - `verify_package.ps1` 对 v0.2.4 ✅ PASS：1752 条目，根目录只剩 `APtools.exe` / `engine` / `python` / `启动APtools.bat` / `检查运行环境.bat` / `使用说明.txt`。
  - `npm run lint` / `npm test` 本次未改前端，沿用 v0.2.3 的 38 passed。
- **发布**：v0.2.4 GitHub Release 已上传，资产 `APtools-v0.2.4-win64-portable.zip`，110.5 MB，SHA256 `efd7134181a1639e3ba67caf3eb53bacec06883d8ebae54fe9cf7033184f6217`；`version.json` 已更新为 0.2.4。

### [2026-12-11] 修复更新器在「仅环境变量代理」下的检查失败（v0.2.3）

- **类型**：Bug 修复 / 网络兼容
- **背景 / 根因**：真实网络测试暴露三段问题：
  1. `Invoke-WebRequest` 只走系统/IE 代理，不走 `HTTPS_PROXY` / `ALL_PROXY`。本机属于「环境变量有代理、系统代理没设」，GitHub 直连被拦成 HTML、CNB 超时，检查更新整体失败。
  2. PowerShell 5.1 把含中文的 JSON 写到**重定向 stdout** 时会输出空字符串（脚本本身 200、772 字节）。
  3. Rust 把多行脚本作为 `-Command` 参数传给 PowerShell 时，会出现 `exit 0` 但脚本未执行的情况。
- **改动范围**（`src-tauri/src/updater.rs`）：
  - 清单请求：先试 `$env:HTTPS_PROXY`（其次 `ALL_PROXY`），失败再直连；结果由 PowerShell 写入临时 JSON，Rust 读取，不再依赖 stdout。
  - PowerShell 执行改为写临时 `.ps1` + `-File`，避免 `-Command` 空跑；临时文件用 Drop guard 清理。
  - 下载：同样代理优先、失败清半包后直连；保留原有进度事件与 SHA256 校验。
  - 新增 `#[ignore]` 的真实网络测试 `live_manifest_check` / `live_http_get`，发布前可手动跑。
- **实测结果**：
  - 发布前 `live_manifest_check` ✅ `source=GitHub current=0.2.2 latest=0.2.2`（CNB 失败后成功回退 GitHub）。
  - 发布后 `live_manifest_check` ✅ `source=GitHub current=0.2.3 latest=0.2.3 url=https://github.com/.../APtools-v0.2.3-win64-portable.zip data_pack=2026.12.11`。
  - `live_http_get` ✅ 读到 1160 字节清单。
  - `cargo test --lib` ✅ 14 passed / 2 ignored；`npm test` ✅ 38 passed；`npm run lint` ✅。
  - 代理下载 115,900,813 字节，SHA256 与 `version.json` 一致。
  - `verify_package.ps1` 对 v0.2.3 ✅ PASS：1760 条目、根目录齐全、无嵌套、SHA256 匹配。
- **发布**：v0.2.3 GitHub Release 已上传，资产 `APtools-v0.2.3-win64-portable.zip`，SHA256 `9f2a039be320d7c2841347eaeacb31ad6529386c91755cacca59420f2feecfb5`；`version.json` 已更新为 0.2.3。
- **后续待办**：CNB 令牌到位后完成 CNB Release（`tools\set_cnb_token.ps1 -Publish`）。

### [2026-12-11] 新增便携包自检脚本，实测下载与安装复制链路

- **类型**：测试 / 发布工具
- **背景**：v0.2.2 修了扁平包，但需要可重复的校验手段，避免以后打包回归；同时要用更新器实际使用的下载命令验证 GitHub 资产可用。
- **改动范围**：
  - 新增 `tools/verify_package.ps1`：检查根目录必需文件、是否出现嵌套 `APtools/`、SHA256/大小是否与 `version.json` 一致；失败返回非 0。
  - `README.md`：补自检用法。
- **实测结果**：
  - `verify_package.ps1` 对 v0.2.2 zip ✅ PASS：1760 条目、根目录齐全、无嵌套 `APtools/`、SHA256 与清单一致。
  - 用 PS 5.1 `Invoke-WebRequest -UseBasicParsing -OutFile`（与更新器同一条命令）下载 115,900,813 字节 ✅，SHA256 `01632558...` 与 `version.json` 一致。
  - 模拟安装脚本的根目录检测：扁平包没有 `APtools/` 子目录时正确回退到解压根目录；`robocopy` 复制 1760 个文件成功，`APtools.exe` / `engine` / `python` / 启动与自检 bat 全部到位。
- **后续待办**：CNB 令牌到位后跑 `publish_cnb.ps1`，完成 CNB Release 与 CNB `version.json`。

### [2026-12-11] 补 CNB 一键发布脚本

- **类型**：发布工具
- **背景**：CNB 仓库仍未初始化；此前只有 `set_cnb_token.ps1`，存完令牌后还需要手工推送、建 Release、上传 zip。用户不在时无法完成 CNB 侧发布。
- **改动范围**：
  - 新增 `tools/publish_cnb.ps1`：读取 `version.json` 的版本/说明 → `git push cnb main` + tag → 创建/复用 CNB Release → 上传便携 zip（curl 直连）→ 轮询 CNB `version.json` 校验版本。
  - 新增 `tools/发布CNB.bat`（双击入口）。
  - `tools/set_cnb_token.ps1` 增加 `-Publish`：存完令牌直接调用发布脚本。
  - `README.md`：补 CNB 发布流程。
- **关键决策**：CNB 只作为镜像与国内清单源；`version.json` 的下载地址仍指向 GitHub Release。CNB 失败不阻塞 GitHub 更新。
- **测试情况**：
  - PowerShell 5.1 语法解析 ✅ 两个脚本均 0 错误。
  - 无 token 路径 ✅ 1.7 秒内明确提示并退出，不再挂起等待凭据。
  - 实际 CNB 推送/上传未执行（本机没有 CNB 访问令牌）。
- **后续待办**：运行 `tools\set_cnb_token.ps1 -Publish`（或双击 `发布CNB.bat`）完成首次 CNB 发布，并确认 `https://cnb.cool/ao1sora/APtools/-/raw/main/version.json` 返回 v0.2.2。

### [2026-12-11] 便携包改为扁平结构，修复解压后目录分离（v0.2.2）

- **类型**：打包修复
- **背景**：用户反馈下载 zip 解压后出现两个文件夹不在同一目录，`APtools.exe` 与 `engine` / `python` 分离，导致地图、图鉴、自动任务等功能全部失效。
- **改动范围**：
  - `tools/publish_release.ps1`：打包改为 `includeBaseDirectory=false`，zip 根目录直接是 `APtools.exe`、`engine/`、`python/` 与启动脚本；上传前校验必需根条目，并拒绝任何嵌套 `APtools/` 根目录。
  - 新增 `tools/packaging/启动APtools.bat`、`检查运行环境.bat`、`使用说明.txt`；打包时固定复制到包根目录。
  - `README.md`：补充便携包目录约定。
- **目录约定**：解压后同一目录内必须直接看到 `APtools.exe`、`engine\`、`python\`、`启动APtools.bat`；不允许 `engine` / `python` 落在上一级或子目录。
- **兼容性**：内置更新器的安装脚本同时兼容扁平包（根目录即 exe）与旧版 `APtools/` 子目录包。
- **测试情况**：
  - 独立扁平 zip 验证 ✅ 1758 条目，根条目含 `APtools.exe` / `engine/live_tracker.py` / `python/python.exe` / `启动APtools.bat` / `检查运行环境.bat`，无嵌套 `APtools/`。
  - `检查运行环境.bat` 实测 ✅ 三项全 `[OK]`。
  - `npm run lint` ✅；`npm test` ✅ 9 files / 38 tests；`npm run tauri build -- --no-bundle` ✅（v0.2.2）。
- **后续待办**：让用户用 v0.2.2 的包重新解压验证一次；CNB 推送仍等访问令牌。

### [2026-12-11] 角色装备攻略按 B 站/Wiki/NGA 频率重做（v0.2.1）

- **类型**：数据修订 / 功能改版
- **背景**：v0.2.0 把「武器」和「灵子」误当成同一件装备，并据此推出错误的 2+2+1 公式；角色数据里也把 `圣辉恩祝`、`古木之谕`、`归律之诗` 这些装备散件当成了套装。用户要求以 B 站、Wiki、NGA 的出现频率为准，逐个角色给出**套装 / 武器 / 灵子**三类推荐。
- **改动范围**：
  - `src/data/characterGuides.ts`：新增 `WeaponRecommendation`、`popularity`、`gearSource` 字段；补 `藏锋破势`、`愈伤的慈悲`、`隙间锐影`、`摧锋`、`行旅磨锋`、`陷阵勇志` 六个套装到 `SET_LIBRARY`；重写涂山小玉/红宝石/夏儿/末音/璐璐卡/阿比/米砂/星临者/枫糖的套装、武器、灵子与来源；撤回末音旧的 `gearing` 2+2+1 数据。
  - `src/modules/character/CharacterGuideView.tsx`：移除错误的「装备公式与部位词条（2+2+1）」卡片，改为「武器（毕业与过渡）」独立卡片；灵子区改名并加说明；角色标题显示「B站出场 N 票」；配装公式改为「1 武器 + 4 件套 + 1 灵子，2+2 仅过渡」。
  - `src/data/characterGuides.test.ts`：gearing 测试改为武器/票数/来源结构校验。
  - `docs/角色配装汇总.md`：改为套装/武器/灵子三类口径，附 B 站 157 条去重视频的角色出场榜、前 8 名推荐表、来源冲突与副本速查。
- **数据来源**：B 站搜索接口（5 组关键词 × 2 页，去重 157 条）；游侠网 2026-11-26 系列；BWIKI 装备/灵子图鉴（套装效果与部件归属逐件核对）；第一手游网；NGA 仅用搜索摘要（游客直连 403）。
- **关键结论**：出场票数前 8 = 涂山小玉 33 / 红宝石 18 / 米砂 13 / 夏儿 13 / 末音 12 / 璐璐卡 12 / 阿比 11 / 星临者 8；涂山小玉的「四件散件」经 Wiki 核对正好是长空协奏 4 件套；阿比/璐璐卡/米砂没有可靠武器来源，标待确认。
- **依赖变更**：无。
- **测试情况**：
  - `npm run lint`（tsc --noEmit）✅
  - `npm test` ✅ 9 files / 38 tests（含新的武器/票数结构校验）
  - `npm run tauri build -- --no-bundle` ✅（v0.2.1 release）
- **后续待办**：实机核验红宝石灵子争议与三个辅助的武器位；补兰香子/源千代/姬瑟贝露等角色。

### [2026-12-11] 更新器端到端落地 + 角色装备公式改版（v0.2.0）

- **类型**：新功能 / 发布
- **背景**：CNB 仓库未初始化、GitHub 无仓库、仓库没有 `version.json`，应用内「检查更新」必然失败；设置页写的是 GitHub/Gitee，后端只认 CNB/GitHub，`giteeMirrorUrl` 与 `updateChannel` 完全未生效。角色装备页只有 4 件套模型，没有游戏实际的「1 武器（灵子）+ 4 个防具部位」口径。
- **改动范围**：
  - 新增 `src-tauri/src/updater.rs`：CNB / GitHub / 自定义三源清单、HTML 404 识别、版本比较、下载（`update-download-progress` 事件 + 大小/SHA256 校验）、生成 PowerShell 替换脚本并自动重启。
  - `src-tauri/src/models.rs`：`UpdateCheckResult` 增加 `channel/downloadUrl/downloadSize/sha256/publishedAt/minVersion`；新增 `UpdateDownloadResult`。
  - `src-tauri/src/lib.rs`：`check_for_updates` 改为异步 `spawn_blocking` 并委托 `updater`；注册 `download_update` / `install_update` / `open_update_folder` / `get_app_version`。
  - `src/types/app.ts`、`src/services/nativeBridge.ts`、`src/stores/useAppStore.ts`、`src/modules/SettingsView.tsx`：显示真实版本、安装包大小/发布日期/SHA256、下载进度条与「下载 → 安装 → 重启」；更新源改为 自动 / CNB / GitHub / 自定义清单；检查失败不再误报「已是最新」。
  - `src/data/characterGuides.ts`：新增 `GearingGuidance`（公式 / 部位词条 / 2+2 过渡 / 来源），末音补专属词条；`CharacterGuideView.tsx` 新增「装备公式与部位词条（2+2+1）」卡片，武器区改名「武器 / 灵子」。
  - `docs/角色配装汇总.md`：更正「武器=灵子」口径，列出 7 人已入应用数据、7 组来源冲突与副本速查。
  - 新增 `version.json`、`tools/publish_release.ps1`、`tools/set_cnb_token.ps1`；版本号 0.1.0 → 0.2.0。
- **实现思路**：清单保持静态 JSON，更新包沿用便携 zip；下载用 PowerShell `Invoke-WebRequest`（不新增 Rust HTTP 依赖），下载中轮询文件大小发进度；安装脚本等进程退出后 `Expand-Archive` + `robocopy` 覆盖再启动，失败自动拉起旧版。打包改为复制到 `release_portable\_staging\APtools`，避免锁住正在运行的 exe，并强校验 `python\python.exe` 等必需文件。
- **依赖变更**：无（未新增 crate / npm 包）。
- **测试情况**：
  - `cargo test --lib` ✅ 13 passed（含 updater 4 项：版本比较 / HTML 清单拒绝 / 清单字段解析 / 下载域名白名单）
  - `npm run lint`（tsc --noEmit）✅
  - `npm test` ✅ 9 files / 37 tests（新增 gearing 结构校验 1 项）
  - `npm run tauri build -- --no-bundle` ✅ release profile 3m24s，产物 `src-tauri\target\release\aptools.exe`
  - 便携包：`release_portable\APtools-v0.2.0-win64-portable.zip`（大小与 SHA256 见 `version.json`）
- **后续待办**：CNB 首次推送需把访问令牌写入 Git 凭据（`tools\set_cnb_token.ps1`）；实机走一遍「检查 → 下载 → 安装重启」。

### [2026-12-11] 移除图鉴悬停地图浮窗

- **类型**：界面精简
- **背景**：图鉴行内「点位」悬停弹出的 256px 地图浮窗被反馈"意义不明、没用"，且遮挡列表。
- **改动范围**：`src/modules/kibo/KiboCodexView.tsx` 删除 `mapPreview` 状态、`onMouseEnter/onMouseLeave` 与浮窗 JSX；「点位」按钮恢复为纯点击行为（跳到大地图并高亮该奇波刷新点）。
- **依赖变更**：无。
- **测试情况**：`npm run lint` 通过；`npm run tauri build -- --no-bundle` 通过；产物暂存 `APtools.exe.new`。
- **后续待办**：无。

### [2026-12-11] 抽卡通道问号提示 / 自动任务三项导航 / 关于页补来源

- **类型**：界面完善
- **改动范围**：
  - `src/modules/gacha/GachaAnalyzerView.tsx`：通道 1 左侧新增「?」图标，悬停提示「获取方式可参考『蓝色星源小助手』等微信小程序」，与自动任务里的小问号同款交互。
  - `src/modules/autotask/AutoTaskView.tsx`：左侧导航去掉「队列」，只留「一键家园 / 地图 Boss / 刷银币」三项。
  - `src/modules/AboutView.tsx`：补充「地图路线图来源：B站 up 主『故障杭州人』；攻略与配装数据综合自 B站、抖音等公开内容，仅供参考」。
- **依赖变更**：无。
- **测试情况**：`npm run lint` 通过；`npm run tauri build -- --no-bundle` 通过；产物暂存 `APtools.exe.new`。
- **后续待办**：角色养成的材料区只保留零阶升阶/突破；套装推荐补武器（2+2+1）及武器副本；按多来源交叉校验配装数据。

### [2026-12-11] 自动任务改为「左列表 + 右内容」布局

- **类型**：界面重构
- **背景**：自动任务页把一键家园、Boss 卡片、队列、设置全堆在同一屏，层次混乱；用户要求参照「角色养成」的左侧导航 + 右侧详情。
- **改动范围**：`src/modules/autotask/AutoTaskView.tsx`
  - 根容器改为左右两栏：左侧 44 宽（w-44）导航，含「一键家园 / 地图 Boss / 队列 / 刷银币」四项，选中项高亮并显示副标题。
  - 右侧保留原有头部状态条、Boss 队列卡片与双栏驾驶舱；点「一键家园」时整块换成 HomeQuickSection。
  - 点「地图 Boss」「队列」都会切到 Boss 视图（队列即其左栏内容），点「刷银币」切到奇波循环视图。
- **实现思路**：导航只切换 `navSection`，内容区复用原有渲染，避免重写 47KB 的驾驶舱逻辑；非家园项时家园区块 `hidden`，状态不丢。
- **依赖变更**：无。
- **影响与风险**：窄窗口（<lg）下左侧导航占 176px，内容区变窄；后续可加折叠。
- **测试情况**：`npm run lint` 通过；`npm run tauri build -- --no-bundle` 通过；产物暂存 `APtools.exe.new`。
- **后续待办**：「队列」项做成定位滚动到队列区，而不是与「地图 Boss」同一视图。

### [2026-12-11] 一键家园改成与 Boss 队列同款卡片；地图支持 Shift 直线

- **类型**：界面统一 / 交互增强
- **背景**：一键家园之前是独立面板（标题 + 网格 + 日志三块），与自动任务里 Boss 队列的卡片式布局不一致；地图画线无法画直线。
- **改动范围**：
  - `src/modules/autotask/HomeQuickSection.tsx`：改成和「地图 Boss 队列」同一套卡片：左侧图标 + 标题 + `已选 X / 4 项 · 顺序：收菜 → 孵蛋 → 磨坊 → 出售`，右侧主按钮「执行已开启」，运行时显示「正在执行：xxx」；开关与日志放在卡片下方。
  - `src/modules/map/MapAssistantView.tsx`：按住 Shift 画线时，从起点吸附到 0/45/90 度，生成两点直线，行为与常见画图工具一致。
- **实现思路**：卡片复用 `az-card` 与现有按钮样式；Shift 用 `keydown/keyup` 维护 ref，绘制分支里按 45° 取整计算终点。
- **依赖变更**：无。
- **影响与风险**：松手后 Shift 状态复位；画直线时会在起点处截断原有折线（按 Shift 期间只保留起点和终点）。
- **测试情况**：`npm run lint` 通过；`npm run tauri build -- --no-bundle` 通过；产物暂存 `APtools.exe.new`。
- **后续待办**：奇波循环回写技能次数。

### [2026-12-11] 家园助手并入「自动任务·一键家园」；图鉴立绘放大并加悬停点位图

- **类型**：界面调整 / 功能整合
- **背景**：独立的「家园小屋助手」模块与自动任务割裂；用户要求收菜/孵化/磨坊/出售并成自动任务里的四个开关，不要演练步骤。图鉴立绘偏小且有边框，出没点需要悬停即见的地图浮窗。
- **改动范围**：
  - 新增 `src/modules/autotask/HomeQuickSection.tsx`：四个可开关动作（勾选状态存 localStorage），「执行已开启」按顺序串行调用 `start_home_task`，等待 `home-task-done` 再执行下一项，日志内联展示。
  - `AutoTaskView.tsx`：在「Two Core Tasks」上方插入该区块。
  - 删除 `src/modules/home/HomeHelperView.tsx`，并从侧栏、路由、`types/app.ts`、`useAppStore` 移除 `home_helper`。
  - `KiboCodexView.tsx`：立绘 56→80px 且去掉边框；「点位」按钮悬停时弹出 256px 小地图浮窗，按 `spawns` 坐标打点，随鼠标定位并贴边收拢。
- **实现思路**：复用已有 `start_home_task` 命令与事件流；浮窗用 `overview/{region}.webp` 叠加百分比坐标，不需要额外地图请求。
- **依赖变更**：无。
- **影响与风险**：执行仍会把游戏切前台（游戏不吃后台消息）；浮窗仅显示首个区域的点位，多区域需在图上跳转查看。
- **测试情况**：`npm run lint` 通过；`npm run tauri build -- --no-bundle` 通过；产物暂存 `APtools.exe.new`。
- **后续待办**：奇波循环每轮结束回写技能次数（+N×3 只）。

### [2026-12-11] 新增「家园小屋助手」模块（软件内按钮，不再依赖 bat）

- **类型**：新功能
- **背景**：收菜 / 孵化 / 磨坊 / 出售 四个执行器只能靠 `release_portable/APtools/*.bat` 双击运行，用户要求直接在软件里点。
- **改动范围**：
  - `src-tauri/src/home_task.rs`：新增 `HomeTaskManager`，按 action 启动对应执行器（`home_runner.py --collect` / `egg_runner.py` / `mill_runner.py` / `sell_runner.py`），逐行转发 stdout 为 `home-task-log` 事件，结束发 `home-task-done`；暴露 `start_home_task` / `home_task_status` 两个命令。
  - `src-tauri/src/lib.rs`：注册模块、AppState 字段与命令。
  - `src/modules/home/HomeHelperView.tsx`：四个动作卡片 + 「演练模式」开关 + 实时日志面板。
  - `Sidebar.tsx` / `App.tsx` / `types/app.ts` / `useAppStore.ts`：注册 `home_helper` 模块。
- **实现思路**：复用现有 `runtime_paths` 解析 Python 与 engine 路径，子进程带 `CREATE_NO_WINDOW`，前端订阅事件增量渲染。
- **依赖变更**：无。
- **影响与风险**：执行器仍是前台点击（该游戏吞窗口消息）；演练模式不点击，可先验证识别。原有 bat 保留作为备用。
- **测试情况**：`cargo check --release` 通过（仅 dead_code 警告）；`npm run lint` 通过；`npm run tauri build -- --no-bundle` 通过，产物已暂存为 `APtools.exe.new`。
- **后续待办**：实机点四个按钮验证；把「哪 3 只奇波 + 每轮多少次」接进技能回写。

### [2026-12-11] 奇波图鉴：主动技能改为只读四等分，新增奇波立绘

- **类型**：界面调整
- **背景 / 根因**：图鉴每行右侧的「主动技能」是独立一块（`lg:w-[248px]`），带输入框和 +1/+10/满50 三个按钮，跟左边三块不等宽、也不等高；同时奇波没有图片，辨识度低。
- **改动范围**：`src/modules/kibo/KiboCodexView.tsx`
  - 中间统计区由 `sm:grid-cols-3` 改为 `sm:grid-cols-4`，把「主动技能」并进去，去掉输入框与 +1/+10/满50 按钮，改成和「等级」「六维潜能」同款：标题 + 数值 + 进度条 + 一行说明（当前阶段 / 还差 N 次 / 已达标）。
  - 左侧身份区加 56×56 立绘：`/kibo-assets/icons/{id}.png`（206 只已有本地图，缺图时自动隐藏）。
  - 身份区宽度 232/252 → 300/322，给立绘留位。
- **实现思路**：完全复用现有卡片样式变量，不新增颜色/字号；立绘走 `public/` 静态资源，离线可用，不发网络请求。
- **依赖变更**：无。
- **影响与风险**：技能次数仍可通过顶部「增量更新 / 扫描」写入，只是不再支持手动 +1；若之后需要手动补录，再加回一个弹层即可。缺图的 4 只（小火球、木钉、库库尔、库库尔克）显示为空位。
- **测试情况**：`npm run lint`（tsc --noEmit）通过；`npm test` 9 个文件 37 项通过；`npm run tauri build -- --no-bundle` 通过，产物已暂存为 `APtools.exe.new`。
- **后续待办**：实机看图鉴列表四等分与立绘效果；补 4 张缺图。

### [2026-12-11] 家园助手：一键收取（第一版）

- **类型**：新功能（实验）
- **背景**：家园中枢/建筑管理里要手动点「一键收取」和两个收菜篮子，想一键完成。
- **改动范围**：新增 ngine/home_runner.py、ngine/home_loop/*.png（basket / home_hub / home_title / build_title / collect_all）、
elease_portable/APtools/一键收菜.bat。
- **实现思路**：WGC 抓帧 → 模板匹配找界面元素 → 点击。先用 uild_title 判断是否在建筑管理页（点「一键收取」），否则判断是否在家园中枢（点两个篮子），都不在就按 ESC 回上一层。
- **关键决策 / 风险**：实测该游戏**吞掉所有合成窗口消息**（PostMessage/SendMessage/WM_ACTIVATE+点击均无效），因此点击默认走「提前台 → SendInput → 还原焦点与鼠标」；--mode bg 保留纯后台尝试。若游戏以管理员启动，本脚本也需管理员运行。
- **依赖变更**：无（cv2 + numpy + windows_capture）。
- **测试情况**：--dry-run 在实时画面上识别到建筑管理页；实测点击「一键收取」后磨坊由「待收取」变为「工作中」，判定为生效；离线模板校验 asket/home_title/home_hub 命中 1.000。
- **后续待办**：孵化桩、磨坊配置、自动出售三个流程；UI 按钮接入主界面。

### [2026-12-11] 修复奇波图鉴「出没地点」与地图标注整体消失

- **类型**：数据回归修复
- **背景 / 根因**：`tools/extract_kibo_catalog.py` 从 `D:\APbetterMap-v1.7.0-win64-full\APbetterMap\maps\poi` 读「可捕捉奇波」点位；12-09 那次重新生成时该目录不可用，脚本对读不到 POI 的情况**直接跳过**，于是 210 条全部写成 `spawns: []` / `spawnCount: 0`。前端 `KiboCodexView` 只在 `spawns.length > 0` 时渲染「区域 · N 点」与「点位」按钮，地图侧的 `mapHighlightKibo.spawns` 也依赖同一份数据，所以文字和地图标注**一起消失**——不是 UI 改坏了，是数据被清空了。
- **改动范围**：
  - 新增 `tools/merge_kibo_spawns.py`：只补 `regions` / `spawnCount` / `spawns` 三个字段，保留 `version`、`codexNo`、`elements`、`conditions`、`maxStarLevel`，不重建整个目录。POI 源支持多候选（本机 APbetterMap → ShinyHelper 依赖目录）。
  - `public/kibo-assets/kibo-catalog.json`：重新合并，155/210 条恢复出没点，共 1547 个坐标点（另 55 条是星临图志/进化专属，本身没有大世界刷新点，UI 显示「图志档案」）。
  - `tools/extract_kibo_catalog.py`：POI 路径改多候选；找不到 POI、解析不到任何点位时**直接报错退出**，不再静默覆盖成空数据。
  - 重新执行 `npm run tauri build -- --no-bundle`：前端资源与 `kibo_codex_ocr.rs` 的 `include_str!` 都会刷新，产物 33,313,792 B。
- **实现思路**：先用 `--dry-run` 核对匹配率与样例坐标，确认无误再写盘；坐标换算沿用 `x = lng + offset`、`y = height - lat + offset`（xll 为 2048 原生图，偏移 3072）。
- **关键决策 / 复用**：不重跑整条抽取脚本（它输出的是旧 schema，会丢 `codexNo`），改用定点合并，风险最小。
- **依赖变更**：无。
- **影响与风险**：只影响图鉴数据；`merge_kibo_spawns.py` 可重复执行（幂等）。旧 exe 仍内嵌空数据，需要换新 exe 才生效。
- **测试情况**：`merge_kibo_spawns.py --dry-run` → 153 个奇波名 / 1510 个点位，匹配 155/210；写盘后 `dist/kibo-assets/kibo-catalog.json` 校验 `210 条 / 155 条有 spawnCount>0`；新旧 exe 二进制检索对比：新 exe 含 `"spawns":[{"region":"xysg"` 与样例坐标 `3482.9`，旧 exe 不含。
- **后续待办**：换 exe 后实机看图鉴列表与地图跳转；`extract_kibo_catalog.py` 的 schema 应与现有 v2 对齐再启用。

### [2026-12-11] 自研小地图定位器：几何固定 ROI + 归一化相关 + 多级校验

- **类型**：算法重建（替换原 `TerrainTracker`，不依赖任何第三方定位引擎）
- **背景 / 根因**：原实现的匹配用**手写未归一化的 `TM_CCORR`**，分母是方差但峰值不受唯一性约束，分数也跨场景不可比；掩膜只挡了红色 boss，没挡金色任务线与白色 HUD；没有"画面里到底有没有小地图"的判断，也没有雾区拒绝。结果是只能靠放宽门槛（0.58/0.60、margin 0.005）逼它出数，一遇复杂地形就锁偏、逐帧继承误差，表现为"图飘 / 人定位不出来"。
- **改动范围**：
  - 新增 `engine/geo_locator.py`（约 520 行）：几何常量、可见性判定、雾区判定、掩膜模板、归一化相关匹配、峰唯一性、亚像素峰值、时间一致性确认。
  - `engine/live_tracker.py`：删除旧 `TerrainMatch`/`TerrainTracker`（−408 行），改为 `from geo_locator import TerrainMatch, TerrainTracker`；`REGIONS` 补 `xll`；`worldRadius` 由 `scale*4` 改为 `scale*123`（尺度含义变了）；无小地图时状态改为「小地图不可见」；模块 docstring 重写。
  - `release_portable/APtools/engine/` 同步两份文件（打包脚本按 `engine\*.py` 复制，无需改构建脚本）。
- **实现思路**（对齐公开资料里的做法，但代码全部自写）：
  1. 几何：ROI 固定 310×290、圆心 (153,145)、半径 123，按 `min(h, w*9/16)` 等比换算，不再每帧猜圆；
  2. 匹配：`cv2.matchTemplate(..., cv2.TM_CCOEFF_NORMED, mask=...)`，对亮度/对比度免疫，分数可比；
  3. 掩膜：圆环内挖掉中心箭头、左上罗盘、左下任务标记；排除高亮 HUD 字形（min 通道 > 210）与金色任务点（R>215,G>160,B<140）；
  4. 可见性：沿圆环取亮脊，四象限里至少 3 个连续才认为小地图在场，否则直接报「小地图不可见」；
  5. 雾区：暗且平的大块连通域 ≥ 60% 时判为未探索，不参与匹配；
  6. 接受：分数 ≥ 0.52、次优差 ≥ 0.055 才认；确认阶段要连续两帧一致；飞行时小地图缩小，窄尺度失败后自动扩到 1.50–2.00 再搜一次。
- **关键决策 / 复用**：**不复制第三方代码**（其仓库无 LICENSE）；几何常量与算法思路属于事实与思想，实现全部重写。坚持"拒绝优先"——两区得分接近时宁可返回未定位，也不给一个看起来像的错坐标。
- **依赖变更**：无。只用 `cv2` / `numpy`，包内 Python 3.12 即可运行（不再需要 3.13 或 PyInstaller）。
- **影响与风险**：首次锁定约需 0.4–0.8 秒（全局搜索比原来的分层相关慢），期间状态显示"搜索地形中"；飞行状态若地形特征不足可能保持未定位（这是有意的保守行为）。
- **测试情况**：
  - 合成帧定位：`xysg (500,500)/(700,300)`、`fls (420,610)` 全部回到原点，误差 ≤ 0.2 d8 像素，score 0.955–0.980；
  - 连续跟踪：窗口平移 4/8/12 像素，输出 4032/4064/4096，无累积偏差；
  - 负样本：纯色、噪声、整片雾区均返回 `None`（不再误锁）；
  - 真实截图：`minimap.png` → `xysg (200.3,507.0) score 0.756`；`search-final-minimap.png` → `fls (552.9,311.4) score 0.694`；`game-locator-sample.png`（大地图界面）正确判为「小地图不可见」；
  - 真实截图 `flying-minimap.png` 判为未定位：xysg/fls 在 1.10–2.00 各尺度的得分差只有 0.001–0.017，属真实歧义，按"拒绝优先"不输出坐标；
  - 集成测试：把真实地形贴进 2560×1440 画布，走完整 `TerrainLocation.position()` 链路，24 帧里第 12 帧锁定、之后连续跟踪，坐标与真值差 < 4 画布单位；
  - 包内 Python 3.12 启动通过：`regions=["xysg","fls","xll"]`，无异常。
- **后续待办**：实机移动/飞行复测；若实机确认飞行尺度仍是 1.50 以下，需要把 `WIDE_SCALES` 往下扩。

### [2026-12-10] 装备图鉴补齐武器与套装图标

- **类型**：内容完善
- **背景 / 根因**：装备图鉴只有文字，同名不同副本的武器、以及“上装是哪套”不够直观。
- **改动范围**：
  - `public/equipment-assets/weapons/`：14 把四星武器图标（BWIKI `Tex_icon_equipment_item_weapon_4_*`）+ 2 张占位图。
  - `public/equipment-assets/sets/`：10 套套装的上装图标（BWIKI `*_armor_4_1`）。
  - `src/data/equipmentCodex.ts`：新增图标映射与 `weaponIconPath` / `setIconPath`；武器名「雷霆」按 wiki 更正为「雷殛」。
  - `src/modules/character/EquipmentCodexView.tsx`：武器表、套装表、双副本获取卡片均显示图标，并在脚注注明图标来源。
- **实现思路**：图标随前端静态打包（`public/`），离线可用，不发起网络请求。
- **关键决策 / 复用**：同名武器跨副本复用同一张图；「凌空」「无瑕重刃」wiki 尚未上传图标，用带属性色的占位图并在页面注明。
- **依赖变更**：无。
- **影响与风险**：仅资源与展示层；新增 26 个 PNG（约 1.1MB），不影响构建产物结构。
- **测试情况**：`npm run lint` 通过；`npm test` 9 个文件 37 项通过（新增“每把武器 / 每套套装都映射到图标，16 把去重武器 + 10 套各不重复”用例）；`npm run build` 通过；`dist/equipment-assets` 已含 16 + 10 张图。
- **后续待办**：wiki 补图后可替换「凌空」「无瑕重刃」占位图。

### [2026-12-10] 角色养成新增「装备图鉴」栏目

- **类型**：新功能
- **背景 / 根因**：武器、套装效果与副本掉落分散在攻略表里，角色养成页只能看到单个角色的推荐套，查“某套装哪两个副本出、另一套是什么、委托名叫什么”要反复翻图。
- **改动范围**：
  - `src/data/equipmentCodex.ts`：录入 20 把武器（属性 / 副词条 / 技能 1–5）、10 套套装（2 件套、4 件套、适配属性、上/下装副本）、10 个副本与 5 组双副本组合，并补上游戏内委托名（外围清扫、顺便采点草等）。
  - `src/modules/character/EquipmentCodexView.tsx`：新增装备图鉴页，含「获取途径 · 双副本组合」卡片（每个副本掉落的武器、上装、下装）、武器池表、套装图鉴表，以及搜索与属性筛选。
  - `src/modules/character/CharacterGuideView.tsx`：新增「角色图鉴 / 装备图鉴」切换，原角色养成内容保持不动。
  - `src/data/equipmentCodex.test.ts`：数据回归用例。
- **实现思路**：纯前端静态数据 + 复用现有卡片、表格与属性配色；不新增接口、不改数据库。
- **关键决策 / 复用**：副本正式名以表内为准（苍雷之卫 / 烈炎之佑 / 丘壑之睡），作者口述的“位 / 烈焰 / 丘薮”作为同音写法不采用；委托名作为别名展示，便于游戏内找本。
- **依赖变更**：无。
- **影响与风险**：只影响角色养成页；原角色图鉴在装备页时仅隐藏，状态与勾选保留。
- **测试情况**：`npm run lint` 通过；`npm test` 9 个文件 36 项通过（新增 7 项：数量、每副本 2 武器 + 上下装各 1、组合自洽 4 武器 2 套装、作者给定映射、上下装同组、委托名唯一、词条合法）；`npm run build` 通过。
- **后续待办**：无。

### [2026-12-10] 定位引擎在无小地图界面给出明确提示

- **类型**：体验修复
- **背景 / 根因**：菜单、邮件、奇波小屋内没有左上角小地图，地形匹配必然失败，但状态一直显示“搜索地形中”，用户无法区分“正在搜”与“当前界面根本不可定位”。
- **改动范围**：`engine/live_tracker.py` 连续 6 秒无定位时输出 `state=lost` 与“未匹配到地形：请确认已回到大世界（左上角小地图可见）”；`src/modules/map/MapAssistantView.tsx` 状态徽标对该状态显示“未匹配”。
- **实现思路**：只改状态文案与状态值，定位算法、阈值与缓存均不变。
- **关键决策 / 复用**：沿用现有 status 消息通道，Rust 端无需改动。
- **依赖变更**：无。
- **影响与风险**：不影响正常大世界定位；同时把“无小地图”和“地形匹配失败”合并为同一条可操作提示。
- **测试情况**：在奇波小屋界面运行引擎，稳定输出 `lost` 与提示文案；`npm run lint`、`npm test 36 项`、`npm run build` 均通过。
- **后续待办**：无。

### [2026-12-10] 修复实时坐标同步无法锁定位置

- **类型**：Bug 修复
- **背景 / 根因**：外置地图「同步坐标」一直停在“搜索地形中”，拿不到坐标。`TerrainTracker.search()` 在按上一帧位置做近邻复搜时，直接用浮点坐标做 numpy 切片（`previous.x/y` 含亚像素偏移），`confirm()`、`track()` 走到这条分支必抛 `TypeError: slice indices must be integers or None or have an __index__ method`；异常被 `position()` 与线程池回调里的 `try/except` 吞掉，前端只表现为永远搜索、不报错。
- **改动范围**：`engine/live_tracker.py`：近邻复搜的切片边界改用 `floor/ceil` 取整，距离约束仍用浮点坐标，窗口取图后坐标换算不变。
- **实现思路**：只修正像素窗口的取整，不改匹配算法、阈值与缓存。
- **关键决策 / 复用**：保留亚像素定位精度，切片最多引入 1px 取整偏差，远小于 47–59px 的模板尺度。
- **依赖变更**：无。
- **影响与风险**：只影响 `confirm/track` 的近邻复搜路径；首次全局搜索逻辑未变。
- **测试情况**：
  - 复现：修复前对同一帧调用 `confirm()` 连续抛 6 次 `TypeError`；修复后正常返回 `('xysg', 3135.4, 4852.7)`。
  - `python -X utf8 -B tools/live_verify.py`（带 `PYTHONUTF8=1`）通过：游戏窗口 2560×1440，6 秒内收到 47 次定位更新，最新 `region=xysg (3137.03, 4853.58)`，`heading=126.5°`，`conf=0.813`；星彩单帧检测 167ms 通过。
  - 说明：需要在应用里「停止同步 → 重新同步」（或重启应用）让引擎重新加载脚本。
- **后续待办**：无。

### [2026-12-10] 自定义画图与保存导出合并并修复面板被压扁

- **类型**：Bug 修复 / 界面调整
- **背景 / 根因**：外置地图左侧栏是固定高度的 flex 纵向列表，两个折叠区带 `overflow-hidden`，作为 flex 子项时自动最小高度变为 0，被上方常驻区块挤压到高度为 0，展开后内容被整块裁掉，所以「自定义画图」「保存与导出成图」根本看不到；展开时也没有把内容滚到可视区。两者同属一套画线产出流程，应合并在同一个折叠区。
- **改动范围**：`src/modules/map/MapAssistantView.tsx`：合并为单个「自定义画图」折叠区（画线工具 + 保存与导出：命名保存、2048/4096 导出 PNG + JSON、打开导出目录）；侧栏与三个区块加 `shrink-0`/`min-h-0`，内容超出时正常滚动；展开时平滑滚动到该区块；更新空状态提示。
- **实现思路**：保留原有画线、保存与导出状态和处理函数，只调整容器约束与信息架构，不改数据路径。
- **关键决策 / 复用**：沿用原 `handleSaveCustomRouteMap`、`handleExportPng`、`lastExport` 等逻辑；`openToolSection` 精简为 `draw | null`。
- **依赖变更**：无。
- **影响与风险**：仅面板布局与分组变化，画线、保存、导出的实际行为未改。
- **测试情况**：`npm run lint` 通过；`npm test` 29 项通过；`npm run build` 通过；构建产物核对折叠区顺序为「自定义画图 → 画线工具 → 保存与导出 → 打开导出目录」，旧的「保存与导出成图」已不存在。
- **后续待办**：无。

### [2026-12-10] 星彩日历计数改名、地图覆盖上移与打赏收款码

- **类型**：界面文案与布局调整
- **背景 / 根因**：星彩日历表头仍写「发现星彩次数」，与实际统计的六种特殊奇波不符；外置地图助手的奇波路线覆盖原在下方折叠区，查看覆盖状态要先展开；关于页的联系方式与打赏入口需要换成作者本人的 QQ 与两张收款码，并把「赞助」统一改为「打赏」。
- **改动范围**：
  - `src/modules/kibo/StarCalendarView.tsx`：表头改为「发现特殊奇波次数」。
  - `src/modules/map/MapAssistantView.tsx`：奇波路线覆盖从下方折叠区移到「定位与游戏浮层」区，与「同步坐标 / 跟随 (F9)」并列常驻，显示覆盖开关、自动记录、骑乘半径、立即打点与清除本区。
  - `src/modules/AboutView.tsx`：作者 QQ 改为 3433275204；打赏弹窗展示支付宝与微信收款码；全部「赞助」文案改为「打赏」。
  - `public/about-assets/alipay-qr.png`、`public/about-assets/wechat-qr.png`：两张收款码图片。
- **实现思路**：只调展示层，复用原有的覆盖状态、打点与清除逻辑和既有打赏弹窗结构，未改任何数据存取路径。
- **关键决策 / 复用**：收款码沿用 `public/about-assets/` 静态资源与 `onError` 占位逻辑，未新增依赖。
- **依赖变更**：无。
- **影响与风险**：仅影响界面文案与排列顺序，覆盖记录、CSV 导出与数据库结构均未改动。
- **测试情况**：`npm run lint` 通过；`npm test` 8 个文件 29 项通过；`npm run build` 通过。构建产物核对：旧文案「发现星彩次数」「赞助」均为 0 处，新文案、QQ 号与两张收款码路径均已打包。
- **后续待办**：无。

### [2026-12-10] 修复奇波循环卡在角色切换确认

- **类型**：Bug 修复。
- **根因**：集成版的角色一、二、三仍用旧技能图标模板，切换后可能无法确认当前角色；最新日志停在 1 号角色的切换确认。
- **改动**：启用引擎已有的队伍编号识别，以右侧战斗队伍高亮状态确认当前槽位。角色未确认时继续禁止施放和计数。
- **验证**：7 张实机录制画面分别按 2560×1440 和 1920×1080 回放，14 项角色识别通过。验证切到 1 号位、已经是 1 号位时跳过切换、确认后施放、识别失败时停止。实机整轮待验证。

### [2026-12-10] 等待委托加载完成后再导航

- **类型**：Bug 修复。
- **根因**：切页后最多只等 4 秒，首次识别出页面标题就继续；从 Esc 菜单打开委托时，加载画面可能超过原等待时间。
- **改动**：打开委托先等 2.5 秒，最多等 25 秒。普通切页和体力详情先等 1.5 秒，最多等 12 秒。相隔约 0.6 秒的两次画面检查均确认目标页后，再进行下一步。超时返回具体步骤和已读数据。
- **验证**：六张原始截图识别通过。导航回放覆盖委托加载 9 秒、过渡期间短暂识别到目标页、体力详情延迟 6 秒及超时。实机加载耗时待验证。

### [2026-12-10] 用六张实机截图校准委托资源 OCR

- 区分大世界、Esc 菜单、地区委托、日常委托、星协集会与危机讨伐。点击前核对游戏前台及目标窗口，每次切页后确认目标界面和选中的标签。
- 缩小体力、往厄残影和两种晶钥石的识别范围，放大体力数字，并用正确的分母校验结果。体力详情继续读取下次恢复和回满倒计时。
- 六张原图均识别正确，读出体力 `9/300`、往厄残影剩余 `3/3`、蓝色和金色晶钥石 `0/5` 与 `0/10`。导航回放验证正常完成、弹窗未打开时保留已读数据，以及未切换页面时停止点击。实机自动导航待联调。

### [2026-12-09 23:12] 新增弗利斯和新芽山谷扫图路线

- **类型**：地图内容更新
- **背景 / 根因**：将两张用户提供的扫图路线加入外置地图。
- **改动范围**：新增两项内置扫图路线。地图显示和 PNG 导出均只读取原图中央地图区域。
- **实现思路**：复用预设数据和地图渲染，按区域底图坐标绘制原图裁切区域。
- **关键决策 / 复用**：保留原图路线和标记，图片预设显示时取消重复信标。
- **依赖变更**：无。
- **影响与风险**：新增为图片预设，可随地图缩放和用于 PNG 导出。
- **测试情况**：`npm test` 13 项通过，`npm run build` 通过。本地浏览器逐项确认两张路线的裁切、显示和信标。
- **后续待办**：无。

### [2026-12-09 23:05] 从日常委托详情同步体力恢复计时

- **类型**：功能优化
- **背景 / 根因**：只读右上角体力值无法校准本轮恢复的剩余时间。
- **改动范围**：日常委托打开右上角加号，读取当前体力、下次回复和全部回复。按截图时刻与下次回复秒数校准体力状态，并核对取整到分钟的回满时间。
- **实现思路**：复用游戏窗口捕获和现有体力档案的计时基准。两段倒计时不一致时分栏重读，后台体力读数与当前推算一致时保留计时基准。
- **关键决策 / 复用**：只识别详情和关闭已确认的弹窗。兼容直接从已打开的体力详情读取。
- **依赖变更**：无。
- **影响与风险**：只有体力值而无可信倒计时时仍能同步体力值，恢复时刻沿用推算。
- **测试情况**：实机详情读到 91/300、下次回复 3 分 17 秒、全部回复 20 时 51 分，与每点 6 分钟一致。真实 OCR 字符串和倒计时校验用例通过。
- **后续待办**：核对从大世界发起的完整自动导航。

### [2026-12-09 22:59] 抽卡历史改为末页到首页合并

- **类型**：Bug 修复
- **背景 / 根因**：实机翻页时的画面变化曾误判为切页，将同页记录重复入库。用户确认应从最旧页开始依次合并。
- **改动范围**：OCR 先定位末页，由旧到新暂存整池，确认回到首页才提交合并。同页内容重复时不追加。同账号、同卡池、同物品、同分钟按次数与旧数据匹配。
- **实现思路**：每个池独立提交。已存在的 JSON 或 OCR 记录保留，新增不足的次数。实机确认的 5 条误翻页副本已在备份后撤回。
- **关键决策 / 复用**：继续用窗口捕获和原有数据库事务。自动翻页不确认时等待用户切页，未完成的卡池不写入。
- **依赖变更**：无。
- **影响与风险**：当前台账保留 371 条原 JSON 与 5 条实机确认的 OCR 记录。游戏实机自动翻页仍未通过。
- **测试情况**：五池八页模拟通过，验证从末页回读、每池一次提交与同物品实际重复抽取的次数。已有 13 项前端、8 项 Rust 测试均通过。
- **后续待办**：真实游戏五池自动走完的端到端回归。

### [2026-12-09 22:51] 全卡池 OCR 合并与流水刷新

- **类型**：Bug 修复 / 功能优化
- **背景 / 根因**：旧采集只扫界面配置中的单池，实际游戏卡池未校验，识别成功后只刷新了账号列表。OCR 和 JSON 原来按各自不同的记录 ID 入库，不能跨来源去重。
- **改动范围**：一键采集按真实选中的历史页遍历五池；前台翻页和切池需观察到游戏画面变化。跳过重复时按账号、卡池、物品及分钟计算次数。每页入库后重读流水并显示新增和去重条数。
- **实现思路**：保留旧 JSON 导入和 SQLite 结构。OCR 未读齐整页就停止，游戏无响应时等待用户手动切页，超时后保留已成功入库的记录。
- **关键决策 / 复用**：复用 WinRT、窗口捕获和现有记录事务。备份本机数据库后，清理 95 条确认对应五条弦定观测 JSON 原始记录的错标 OCR 重复行，保留 371 条 JSON。
- **依赖变更**：无。
- **影响与风险**：实机的游戏历史窗口仍未响应测试中的自动翻页。手工切页条件下可接续尝试，五池完整实机扫描尚未完成。
- **测试情况**：`npm run lint` 通过，`npm test` 13 项通过，`cargo test --locked --offline` 8 项通过。五池七页模拟均通过。桌面入口已实机写入角色常驻第一页 5 条，合计 376，最新为 12 月 9 日 14:14 的岚境之灵。
- **后续待办**：复测实机正常自动翻页和全量五池扫描。

### [2026-12-09 22:26] 修复真实抽卡时间解析和日常委托导航

- **类型**：Bug 修复
- **背景 / 根因**：真实历史页时间只到分钟，OCR 也会返回全角点或间隔点，旧解析要求秒数。委托更新按关键词子串识别页面，把大世界任务追踪当成委托界面，且 Rust 未按 UTF-8 接收脚本进度与错误。
- **改动范围**：
  - `engine/gacha_ocr_scanner.py`：兼容分钟时间和实机日期分隔符，连续页保留同一分钟的记录，按实机位置点击下一页，并为无有效记录提供明确错误。
  - `engine/resource_updater.py`、`src-tauri/src/lib.rs`：校验独立委托页标题，使用游戏窗口捕获，从旧默认 F1 转走 Esc 菜单，按「地区委托 → 日常委托」「星协集会 → 危机讨伐」导航。体力裁剪排除加号，检查前台及输入结果并传递 UTF-8 错误。
- **实现思路**：沿用现有 WinRT OCR、游戏窗口捕获和 SQLite 记录结构，补齐真实页面格式与导航检测。
- **关键决策 / 复用**：原样保留卡池选择和数据库接口，分页无变化时保留已识别数量。
- **依赖变更**：无。
- **影响与风险**：游戏对后台点击的响应仍需实机确认。没有通过测试扫描写入用户抽卡台账。
- **测试情况**：`cargo test --locked --offline` 7 项通过。WinRT 模拟双页及失帧 3 项通过，模拟资源导航的快捷键、菜单回退、未打开委托与前台失败 4 项通过。对真实历史第 1、2 页分别识别到 5 条。自动点击未成功翻页，第二页由用户手动切换。委托实机脚本从地区委托画面读取到往厄残影 3/3，从大世界重复触发尚未稳定打开委托。
- **后续待办**：实机核对自动翻页、大世界到委托的自动导航、以及体力和两类晶钥石入库。

### [2026-12-09 22:05] 修复外置地图同步和抽卡 OCR 采集

- **类型**：Bug 修复
- **背景 / 根因**：中文 Windows 的 Python 子进程默认以 GBK 输出，Rust 按 UTF-8 读到含中文的第一条消息时退出读取循环。OCR 抓帧失败后还会发送完成事件，覆盖原错误。
- **改动范围**：
  - `src-tauri/src/tracker.rs`、`src-tauri/src/gacha_ocr.rs`：启动两个 Python 子进程时显式设置 UTF-8。
  - `engine/gacha_ocr_scanner.py`：抓帧失败时回传失败页和累计采集量，并结束本次扫描。
- **实现思路**：保留现有 JSON 行协议、事件处理和去重入库逻辑，统一子进程输出编码。
- **关键决策 / 复用**：复用原有启动和清理逻辑，编码设置仅作用于各自的子进程。
- **依赖变更**：无。
- **影响与风险**：地图和 OCR 能传输含中文的消息。历史数据继续使用现有 SQLite 表。
- **测试情况**：
  - `npm run lint` 通过，`npm test` 13 项通过，`cargo test --locked --offline` 7 项通过。
  - `python -X utf8 -B verify_azpr_sidecars.py` 通过模拟双页、初次抓帧失败、采集一页后失帧 3 个场景。模拟记录由本机 WinRT 识别。
  - 修复前实机对照确认默认编码丢失坐标，强制 UTF-8 后收到 75 次坐标更新。修改后桌面开发版已重载，交互桌面复查确认能读取真实窗口的 UTF-8 状态消息。当时游戏处于奇波小屋，定位报告小地图不可见。
- **后续待办**：大世界桌面指针跟随，以及真实抽卡历史页从识别、翻页到入库的完整复测。
