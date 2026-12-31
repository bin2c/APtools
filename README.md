<p align="center">
  <a href="https://github.com/bin2c/APtools"><img src="public/app-icon.png" alt="APtools" width="140"></a>
</p>

<h1 align="center">APtools</h1>

<p align="center"><strong>《蓝色星原：旅谣》桌面端综合工具箱</strong><br>外置地图 · 抽卡分析 · 奇波图鉴 · 角色养成 · 体力日程 · 自动任务<br>绿色便携 · 截图识别 · 不注入游戏 · 不读写游戏内存</p>

<p align="center">
  <a href="https://github.com/bin2c/APtools/releases/latest"><img src="https://img.shields.io/badge/下载-Windows%20便携版-3B82F6?style=for-the-badge" alt="下载 Windows 便携版"></a>
  <a href="https://github.com/bin2c/APtools/releases"><img src="https://img.shields.io/github/v/release/bin2c/APtools?style=for-the-badge&label=最新版本&color=26364A" alt="最新版本"></a>
  <a href="https://cnb.cool/ao1sora/APtools"><img src="https://img.shields.io/badge/CNB-国内直连镜像-1E40AF?style=for-the-badge" alt="CNB 国内镜像"></a>
</p>

<p align="center">
  <a href="#download">下载</a> · <a href="#quickstart">快速开始</a> · <a href="#features">功能</a> · <a href="#manual">使用手册</a> · <a href="#shortcuts">快捷键</a> · <a href="#faq">常见问题</a> · <a href="#privacy">数据与隐私</a> · <a href="#development">从源码运行</a>
</p>

---

<a name="download"></a>

## 下载

| 入口 | 内容 |
| --- | --- |
| [Windows x64 便携包][latest] | 使用系统 WebView2，内置 Python 和 OCR。转发给别人时发整个 zip |
| [全部版本与更新说明][releases] | 每个版本改了什么 |
| [CNB 国内镜像][cnb] | 国内直连；应用内更新器默认优先走这里，失败自动回退 GitHub |

默认下载为精简版，使用系统 WebView2。若无法启动，请运行「检查运行环境.bat」，按提示安装 [微软 WebView2](https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/)。

便携包已经内置 Python 视觉引擎、离线地图瓦片和奇波图鉴，首次打开不需要再联网下载素材。

### 解压后的目录

```
APtools\
├─ APtools.exe          主程序
├─ 启动APtools.bat      启动入口（会先检查必需文件）
├─ 检查运行环境.bat     检查主程序、视觉引擎、WebView2 和 OCR
├─ 使用说明.txt
├─ engine\              截图定位、识别与自动化脚本
├─ python\              内置 Python 3.12、RapidOCR 和模型
└─ public\              图鉴与角色资源
```

必须是**扁平结构**：`APtools.exe`、`engine\`、`python\`、`public\` 直接在同一层。不要把 exe 单独拖出来运行，也不要让 `engine` / `python` 落到上一级目录，否则地图、图鉴和自动任务会找不到依赖。

<a name="quickstart"></a>

## 快速开始

1. 把 zip 完整解压到一个空文件夹，例如 `D:\APtools`。不要在压缩包里直接双击。
2. 先双击 **检查运行环境.bat**，三项都是 `[OK]` 再继续。
3. 双击 **启动APtools.bat**（或 `APtools.exe`）打开。
4. 进入游戏大世界，在顶部控制栏选中游戏窗口完成绑定。左上角小地图可见时，地图助手才会显示坐标。
5. 其余功能从左侧导航进入；换电脑时复制整个文件夹，不要只复制 exe。

### 环境要求

- Windows 10 1903+ / Windows 11，64 位。
- 游戏窗口保持非最小化，实时坐标、奇波识别和自动任务才能工作。
- 游戏以管理员身份启动时，APtools 也要以管理员身份启动，否则窗口绑定与自动任务可能失败。
- 首次定位、首次采集需要几秒加载引擎，状态栏显示“搜索地形中”属于正常过程。

<a name="features"></a>

## 功能

| 功能 | 说明 |
| --- | --- |
| **外置地图助手** | 8192×8192 离线瓦片地图，实时同步角色坐标与朝向；26 个传送信标、5 套内置路线；可手绘路线、记录奇波覆盖、导出高清 PNG 或 JSON |
| **抽卡分析** | 两条通道：导入小助手 / UIGF JSON，或后台自动翻页采集。五个卡池分开统计，五星 58.3 抽期望线、出货条形图与完整流水 |
| **奇波图鉴助手** | 210 种奇波，按「释放技能次数」设定目标并追踪；批量刷满、收藏与星彩标记，一键跳到地图查看刷新点 |
| **奇波小屋助手** | 按特殊品种配置归档规则，自动识别后「一键整理入屋」，随时 `F12` 急停 |
| **角色养成** | 角色图鉴（词条、套装、配队攻略）+ 装备图鉴（20 把武器、10 套套装、10 个副本与双副本组合） |
| **体力日程** | 体力 `xxx/300` 按每小时 +10 推算，一键进入委托界面校准；周常三项打卡 + 版本与活动倒计时 |
| **星彩日历** | 按游戏日（每日 04:00 换日）统计特殊奇波发现次数，支持补录与导出表格 |
| **游戏数据** | 韩网官方概率公示 5 个板块（观测 / 星链 / 能力值 / 蛋孵化 / 回声）的 11 张明细表，含官方附件与说明 |
| **自动任务** | 一键家园（收菜 / 孵蛋 / 磨坊 / 出售）、地图 Boss 队列、刷银币（奇波循环），实时日志，`F12` 暂停 |
| **全局控制** | 特殊奇波监控与声光警报、窗口置顶、透明度调节、系统托盘驻留、内置更新器 |

<a name="manual"></a>

## 使用手册

### 外置地图助手

绑定游戏窗口后，地图状态栏会显示当前区域与坐标。跟随开启时地图以角色为中心平移，箭头指向当前朝向；定位中断时箭头停在最后一次确认的位置。

| 按钮或操作 | 作用 |
| --- | --- |
| **F9 / 跟随** | 开关角色跟随。关闭后固定当前视野，再按一次恢复 |
| **F12 / 独立小窗** | 把地图切成置顶纯地图窗口，方便摆在游戏旁边；再按 `F12` 恢复 |
| **滚轮 / 拖动** | 以鼠标位置为中心缩放；空手拖动平移地图 |
| **显示覆盖** | 记录骑乘半径内的已扫区域并保存轨迹，按北京时间 `04:00` 换日 |
| **手绘路线** | 左键拖动画线，`Ctrl+Z` 撤销、`Ctrl+Y` 重做、`Ctrl+S` 保存 |
| **导出** | 当前地图 PNG（2048 / 4096）或全部路线 JSON，PNG 可再次导入 |

内置路线包含新芽山谷、弗利斯的扫图与极简路线，以及幻蝶×影蝠定向路线。

### 抽卡分析

- **通道 1 · 导入**：支持「蓝色星原小助手」`lsxy-gacha` JSON、UIGF 标准 JSON，以及 APtools 自己导出的备份。装了本机小助手时可直接点「从小助手获取」：APtools 启动小助手，等它生成新的观测记录备份后自动导入，不再需要手动找文件。
- **通道 2 · 自动采集**：在游戏抽卡记录页后台翻页识别，`F12` 可随时暂停；与导入的数据按分钟区间去重，不会重复计数。
- 五个卡池（角色限定、灵子限定、角色常驻、灵子常驻、新手）严格分池统计，不混排。
- 期望值：**80 抽保底的池子按 58.3 抽/金**计算（对应综合出金率约 1.72%），新手池按 50 抽保底计算。
- 图表提供横向五星出货条形图（含当前已垫进度与均值线）、投入占比和分池流水明细。

### 奇波图鉴助手

按图鉴编号列出全部 210 种奇波，核心是追踪「释放奇波技能次数」。可以为每种奇波设置目标次数，用加减按钮或「批量刷满」快速维护，支持收藏、星彩标记、导入导出进度；点地图图标可直接跳到该奇波的野外刷新点。自动扫描时 `F12` 暂停。

### 奇波小屋助手

先用「一键整理规则」把特殊品种指定到对应小屋，再执行一键整理：程序会识别当前小屋与奇波列表，按规则自动归档。整理过程中 `F12` 急停；同一时间只能运行一个自动化任务，启动前会检查占用。

### 角色养成

「角色图鉴 / 装备图鉴」两个标签页：

- **角色图鉴**：角色定位、推荐词条、套装与配队建议。
- **装备图鉴**：20 把武器（属性、副词条、技能 1–5）、10 套套装（2 件 / 4 件效果）、10 个副本与 5 组双副本组合，可按名称搜索、按属性筛选。

### 体力日程

顶部是当前体力主卡（上限 300，每小时 +10）。点「更新数据」会自动进入委托界面读取真实数值并校准，读取期间 `F12` 暂停；左栏是本周必做三项（往厄残影 `3/3`、蓝色晶钥石、金色晶钥石），右栏是当前版本结束、下个版本开启倒计时和可增删的活动日历。

### 星彩日历

按游戏日统计特殊奇波（星彩 / 闪光）的发现次数，与顶部「今日」计数双向同步。支持切换到任意日期补录、加减次数，并可导出表格留档。

### 自动任务

| 任务 | 内容与启动前准备 |
| --- | --- |
| **自动跑图 / 自动刷闪** | 分段路线循环跑图、定向刷星彩奇波，见星彩即停并记录星彩日历 |
| **刷地图 Boss** | 自行挑选首领并排执行顺序队列，支持跨图直传与自动战斗 |
| **自动奇波对决** | 按地图逐档清理未打勾的对决 NPC |
| **派驻最优奇波** | 自动扫描并最优配岗 16 只家园奇波（**启动前请先在游戏中打开家园中枢**） |
| **刷奇波技能** | 自动循环刷奇波技能施放次数，支持图鉴过滤与断点续跑（**启动前请先打开日度幻影III，选好三名角色后再开始启动任务**） |

三个任务各自是独立页面（左侧任务列表切换），每页有自己的参数、启动按钮和运行日志；任务运行时右侧是实时日志，`F12` 暂停或急停。同一时间只能跑一个任务，切换任务前请先停止当前任务。

### 游戏数据

直接对接韩网官方概率公示 `azurpromilia.nexon.com/support/probability`，分 5 个板块——观测（UP）、星链捕获、奇波能力值、蛋孵化获取、回声获取，共 11 张明细表。打开模块就是概率表：左侧切板块，右侧切明细页；表头是中文 + 韩文小字对照，角色与物品名保留韩文原文，界面上有搜索框可筛行，官方说明与附件（`xlsx`）都能在页内打开。

星链捕获概率和奇波综合/详细能力值概率只在官方 `xlsx` 附件里（带输入条件的交互表），页面直接给出附件下载入口，不在客户端重算。概率数据随版本打包，官网更新后重新运行 `python tools/fetch_probability.py` 即可刷新。

### 设置与更新

- **更新源**：自动（CNB → GitHub）、CNB、GitHub、自定义清单四档。
- **更新方式**：有增量补丁时同时显示「增量更新」和「完整包」两个按钮；下载后做 SHA256 校验，安装失败会自动重新打开旧版，也可以改下完整包。
- 设置页还提供提醒与闹钟规则、画面捕获与快捷键、数据库备份和诊断包导出。

<a name="shortcuts"></a>

## 快捷键

| 按键 | 功能 |
| --- | --- |
| **F9** | 开关地图跟随 |
| **F12** | 地图：切换独立小窗；识别 / 采集 / 自动任务：暂停或急停 |
| **Ctrl+Z / Ctrl+Y** | 地图手绘撤销 / 重做 |
| **Ctrl+S** | 保存地图路线 |

<a name="privacy"></a>

## 数据与隐私

- 用户数据存放在 `%APPDATA%\com.aptools.desktop`（SQLite 数据库 `aptools.db`），与程序目录分开，换文件夹或升级都不会丢；设置页可一键备份。
- 识别功能基于 **窗口截图 + 本地算法**：不注入游戏进程、不读写游戏内存、不改游戏文件。抽卡记录可选择「从小助手获取」——由本机已安装的小助手完成游戏会话中继，APtools 只读取它生成的 JSON 备份并导入，自身不抓包。
- 除了「检查更新 / 下载更新包」，程序不会把本地数据上传到任何服务器。

<a name="faq"></a>

## 常见问题

<details>
<summary>地图一直显示“搜索地形中”</summary>

确认角色在大世界、左上角小地图可见，菜单和背包界面没有小地图，定位会主动中止。还要确认游戏窗口没有最小化；如果游戏是管理员启动，APtools 也请用管理员身份运行。

</details>

<details>
<summary>抽卡自动采集漏记或者重复</summary>

自动采集按分钟区间与导入数据去重，同一分钟的多次出货不会丢。若历史记录很久，建议先用通道 1 导入小助手 JSON 补齐，再用「增量同步」只采新增部分。

</details>

<details>
<summary>为什么五星期望是 58.3 抽</summary>

80 抽保底叠加综合出金率约 1.72%，数学期望约 58.3 抽/金。旧版本显示的 62.5 抽是按 1.6% 基础概率直接取的倒数，没有把保底提前出金算进去，会让人误以为自己“比期望更非”。

</details>

<details>
<summary>自动任务点了没有反应</summary>

先确认游戏窗口非最小化、任务已在自动任务页启动；再检查是否有其他自动化任务（奇波小屋整理、奇波图鉴扫描）正在运行，同一时间只允许一个。仍无反应时用管理员身份重启 APtools。

</details>

<details>
<summary>更新失败或下载很慢</summary>

默认走 CNB 国内直连，失败会自动回退 GitHub。也可以在设置里固定更新源或填自定义清单地址。手动更新只需关闭程序、解压新包到新目录运行，用户数据不会丢。

</details>

<details>
<summary>换电脑要带走什么</summary>

程序目录整个复制即可；账号进度在 `%APPDATA%\com.aptools.desktop`，需要一起带走时用设置页的数据库备份功能更稳妥。

</details>

<a name="development"></a>

## 从源码运行

需要 Windows x64、Node.js 20+、Rust stable（MSVC 工具链）以及 Python 3.13（引擎依赖 `windows-capture` / `opencv-python` / `numpy`，便携包已内置）。

```powershell
npm install

# 启动完整桌面开发模式（Vite 热更新 + Rust 自动编译）
npm run tauri dev

# 或双击根目录的 启动APtools.cmd（会请求管理员权限）
```

### 测试与构建

```powershell
# 前端类型检查、单元测试与生产构建
npm run lint
npm test
npm run build

# Rust 后端单元测试（运行前先关掉 tauri dev，避免 target 目录文件锁）
cargo test --manifest-path src-tauri/Cargo.toml
```

### 目录结构

```
src\             React 19 前端（模块、组件、状态、桥接、纯逻辑与单测）
src-tauri\       Tauri 2 + Rust 宿主（窗口、SQLite、子进程管理、更新器）
engine\          Python 侧车：定位、识别、OCR、自动化脚本
public\          离线地图瓦片、图鉴、装备与头像等静态资源
tools\           数据构建、便携包打包、发布与自检脚本
docs\            架构与交接文档、验收清单
```

<a name="release"></a>

## 维护者：发版

```powershell
# 构建 + 打便携包 + 生成 version.json（含增量补丁）+ 推 GitHub/CNB + 上传 Release
powershell -ExecutionPolicy Bypass -File tools\publish_release.ps1 -Version 0.2.7 -Notes "本次更新说明"

# 只重建清单与 zip，不碰 git 和 Release
powershell -ExecutionPolicy Bypass -File tools\publish_release.ps1 -Version 0.2.7 `
  -SkipBuild -SkipPush -SkipGithubRelease -SkipCnbRelease
```

`version.json` 字段：`version` / `notes` / `url` / `size` / `sha256` / `minVersion` / `publishedAt` / `dataPackVersion`，以及可选的 `patch`。应用按「自动（CNB → GitHub）/ CNB / GitHub / 自定义清单」四档选源。

<details>
<summary>便携包目录约定</summary>

便携包必须是**扁平 zip**：解压后 `APtools.exe`、`engine\`、`python\`、`启动APtools.bat` 直接位于同一目录，不能套一层 `APtools\`。`tools\publish_release.ps1` 用 `includeBaseDirectory=false` 打包，并在上传前检查根目录必需文件、拒绝嵌套 `APtools/` 根目录。

发布后或拿到别人的 zip 时，可以单独跑结构自检：

```powershell
powershell -ExecutionPolicy Bypass -File tools\verify_package.ps1
powershell -ExecutionPolicy Bypass -File tools\verify_package.ps1 -ZipPath D:\APtools-v0.2.6-win64-portable.zip
```

</details>

<details>
<summary>增量更新</summary>

`version.json` 可带一个可选的 `patch`：

```json
"patch": {
  "fromVersion": "0.2.6",
  "url": "https://github.com/.../APtools-v0.2.7-patch-from-v0.2.6.zip",
  "size": 30224481,
  "sha256": "..."
}
```

- 发布脚本用 `release_portable\_baseline\APtools` 保存上一版基线，逐文件 SHA256 比较，只打包变化/新增文件；删除项写进补丁里的 `_delete.txt`。**不要手动删除 `_baseline`，否则下一次发布会退化成全量。**
- 旧版只识别上一版的 `patch`。安装支持差分的客户端后，更新器优先选取 `deltas[]` 里与当前版本匹配且更小的补丁。无匹配时仍可用普通补丁或完整包。
- 补丁安装：先按 `_delete.txt` 删旧文件，再覆盖；失败会自动重新打开旧版，用户也可以改下完整包。
- 发布时保留 `release_portable` 中的历史便携 ZIP。脚本按版本号选最近 3 个较旧的正式版本，分别生成直达目标版本的 `.apdelta.zip`。没有旧 ZIP、生成失败或体积没有优势时跳过相应差分。
- 对有 SHA-256 和大小的更新包，下载器先校验缓存，网络中断后可续传。小补丁在退出前先核对本机程序并重建、校验新程序。若基线不一致或合并失败，可选择「完整包」。
- 本地历史包回放中，v0.2.6 → v0.2.9 的直达补丁为 680,870 字节。实际大小取决于两版间的改动。

</details>

<details>
<summary>CNB 发布</summary>

CNB 使用访问令牌（用户名固定 `cnb`）认证 Git 和 OpenAPI。首次需要存一次令牌：

```powershell
# 只存令牌
powershell -ExecutionPolicy Bypass -File tools\set_cnb_token.ps1

# 存完立刻推送 main + tag、建 CNB Release、上传 zip、校验 CNB version.json
powershell -ExecutionPolicy Bypass -File tools\set_cnb_token.ps1 -Publish

# 令牌已存好时，单独重发
powershell -ExecutionPolicy Bypass -File tools\publish_cnb.ps1
```

也可以双击 `tools\发布CNB.bat`。脚本会在最后请求 [`CNB 清单`][cnb-manifest]，确认返回的 `version` 与本地一致。CNB 不可用时应用会自动回退 GitHub，所以 CNB 发布失败不会阻塞 GitHub 侧的更新。

令牌权限：`repo` 读写用于 `git push` 与清单（必需）；`repo-release:rw` 用于上传 zip 镜像（缺少时清单仍可更新，zip 继续从 GitHub 下载）。

CNB 的 Git 推送走直连（脚本会临时清空 `HTTPS_PROXY/HTTP_PROXY/ALL_PROXY`），否则本机代理可能让 `git push` 卡在 `CloseWait`。

</details>

## 说明

- 这是使用本地画面识别的第三方非官方工具，与游戏开发方、发行方无关。是否允许使用第三方工具，以游戏公平运营声明和运营方执行为准。
- 游戏素材、图鉴与图标版权归原权利方及 BWIKI 社区贡献者所有，本仓库仅做离线整理与展示。
- 问题反馈请附上应用版本、Windows 版本和复现步骤；截图与日志请先遮挡 UID、账号与个人路径。

[latest]: https://github.com/bin2c/APtools/releases/latest
[releases]: https://github.com/bin2c/APtools/releases
[cnb]: https://cnb.cool/ao1sora/APtools
[cnb-manifest]: https://cnb.cool/ao1sora/APtools/-/git/raw/main/version.json
