# APtools 会话交接（2026-12-12 · 第二版，含本轮全部改动）

> 给下一个会话看的上下文。工程只有一个在用副本：**`G:\antigravity\AzPrTools`**。
> `G:\mydeepseek\AzPrTools` 是旧的 v0.1.0 快照（没有 .git），**不要在那里改**。
>
> 本文档取代第一版（原 §5.1 的「概率页待抓」已经完成，见 §5.1）。
> 逐条改动细节看 `UPDATE_LOG.md` 最上面的 12 条记录。

---

## 1. 当前状态（一句话）

- 线上最新发布仍为 **v0.2.9**；本地 `main` 比 `github/main` **多 21 个提交**，工作区干净，**没推、没打 tag、没发版**。
- HEAD = 见 `git log -1`（在 `d9b63f2` 之后又追加了坐骑重做、地图修复、角色页回退等提交）。
- 这批改动按约定攒着，**等用户说「发版」再一起发 0.3.0**，不要改一点发一版。

```text
HEAD   = d9b63f2  feat(character): 角色攻略全量改用 promilia.wiki（23 角色）
上一条 = 8add972  feat(gamedata): 新增「数值底座」板块（移速公式 + 理论极速排行，霆羽兽登顶）
v0.2.9 = 6522806  release: v0.2.9
```

---

## 2. 工程与入口路径

| 用途 | 路径 |
|---|---|
| 工程根 | `G:\antigravity\AzPrTools` |
| **快速看界面（本轮新增）** | `G:\antigravity\AzPrTools\预览游戏数据.bat`（起 Vite dev，8 秒后自动开浏览器到 `127.0.0.1:1420`，关窗口即停） |
| 原生窗口 / 绑定游戏 | `G:\antigravity\AzPrTools\预览最新改动.bat`（`npm run tauri dev`，需管理员） |
| 会话交接（本文） | `docs/SESSION-HANDOFF-2026-12-12.md` |
| 更新日志 | `UPDATE_LOG.md`（倒序，最新在上） |
| 抓取/构建脚本 | `tools/*.py`、`tools/*.ps1` |
| 前端 | `src/`（模块在 `src/modules/<模块名>/`） |
| 数据产物 | `public/*.json`（运行时 `fetch`，不打进 bundle） |

---

## 3. 已发布版本都做了什么

| 版本 | 内容 |
|---|---|
| v0.2.6 | 增量更新：`version.json` 增加 `patch{fromVersion,url,size,sha256}`；发布脚本保留 `_baseline` 逐文件 diff；更新器优先补丁、失败回退全量 |
| v0.2.7 | 抽卡期望 62.5 → **58.3 抽/金**（综合概率 ~1.72%），运势档位与单测同步 |
| v0.2.8 | 设置 → 常规：「关闭窗口时」改为 **直接退出 / 最小化到托盘** |
| v0.2.9 | 角色页：材料汇总（周本素材 + 升满 12 阶总计），数据来自 azurpromiliawiki.net |

发布资产：`APtools-v{ver}-win64-portable.zip`、`APtools-v{ver}-patch-from-v{prev}.zip`。
发版脚本：`tools/publish_release.ps1 -Version x.y.z -NotesFile release_portable\_release_notes_vx.y.z.txt`。
CNB Release 附件上传一直 403（令牌缺 `repo-release:rw`），但 CNB 的 git 与 `version.json` 是同步的，zip 回退 GitHub。

---

## 4. 本批未发布的 21 个提交

| # | commit | 内容 |
|---|---|---|
| 1 | `1f40eab` | 材料汇总加图标 + 角色数据抓取脚本 |
| 2 | `4715fd8` | 角色页新增 wiki 培养推荐 |
| 3 | `a7fde05` | 奇波/队伍改用 wiki 推荐，夏儿按社区黄鸭标注 |
| 4 | `ae9fb9c` | 本地预览启动 bat |
| 5 | `422a9d5` | 设置 → 启动时自动检查更新 |
| 6 | `fe93642` | 更新日志 |
| 7 | `191542c` | 设置页「内置更新器」改名「更新设置」 |
| 8 | `3bd4c06` | 会话交接文档（第一版） |
| 9 | `2ac08a2` | 新增「游戏数据」模块（当时含属性克制图位，后删除） |
| 10 | `ae1ce14` | 角色图鉴栏位重排 + 游戏数据去掉属性克制 |
| 11 | `47ab058` | 自动任务拆成三个独立任务页 |
| 12 | `bfbc103` | 概率表表体文字全中文化 |
| 13 | `1e5b7e7` | 修表格滚动被裁切 + 观测板块换国服官方中文名 |
| 14 | `1305f39` | 4 个韩服板块全中文化（391 条奇波名对照） |
| 15 | `2c32c7a` | 新增「家园奇波」板块（216 只 × 9 工种热力表 + 世界等级加成） |
| 16 | `1365e6c` | 新增「坐骑」板块 + 预览 bat |
| 17 | `6a79b3c` | 星链表按段拆分 + 家园/坐骑加地图/图鉴跳转 |
| 18 | `2d3f473` | 坐骑标注基础数据口径 + 名单切分修正（50 → 52 只） |
| 19 | `06d5a9d` | 概率公示术语统一为「星彩」+ 11 页按段拆成 32 段 |
| 20 | `8add972` | 新增「数值底座」板块（移速公式 + 理论极速排行，霆羽兽登顶） |
| 21 | `d9b63f2` | 角色攻略全量改用 promilia.wiki（23 角色）——后续已按用户要求回退到手写版 |

---

## 5. 本轮改动全量清单

### 5.1 侧边栏「其它 → 游戏数据」（新模块，4 个 tab）

入口：`src/modules/gamedata/GameDataView.tsx`（壳 + tab）；侧边栏项在 `src/components/Sidebar.tsx`；`NavModuleId = "gamedata"`（`src/types/app.ts`、`src/stores/useAppStore.ts` 的 `VALID_MODULES` 同步）。

| tab | 前端 | 数据 | 脚本 |
|---|---|---|---|
| 家园奇波 | `HomesteadPanel.tsx` | `public/homestead-kibos.json`（178KB，216 只） | `tools/fetch_homestead_kibos.py` |
| 坐骑 | `MountPanel.tsx` | `public/mounts.json`（12KB，52 只 + 30 档） | `tools/fetch_mounts.py` |
| 数值底座 | `MechanicsPanel.tsx` | `public/mechanics-core.json`（13KB） | `tools/fetch_mechanics.py` |
| 概率公示 | `GameDataView` + `ProbabilityTableView.tsx` | `public/probability.json`（557KB，11 页 / 32 段 / 2513 行） | `tools/fetch_probability.py` + `tools/kibo-name-map.json` |

公共件：`KiboJump.tsx`（奇波「📍地图 / 图鉴」跳转）、`src/data/{homesteadKibos,mounts,mechanics,probability}.ts`（类型 + 运行时加载）。

#### 家园奇波

- 数据：NGA《公测版本全奇波家园能力值评分与天赋细则》tid=48013187 的附件 `全奇波家园能力值评分与天赋总表_216只.xlsx`（216 只 × 9 工种 + 1~100 分曲线）。
- 界面：9 工种速查卡（最高分 + T0 名单）、搜索 / 体型 / 只看正式图鉴、9 工种热力表（点表头排序）、右侧「评分实际效果」「世界等级加成」「体型派驻限制」「怎么看这张表」。
- **世界等级加成（用户实测补充）**：已解锁世界 1/2/3/4~7 → 评分上限 +0/+3/+11/+18、下限 +0/+2/+9/+15，封顶 100，降级保留；可选世界档位，分数按档位显示（75→93、70→88）。

#### 坐骑

- 数据：**promilia.wiki 奇波详情**（`https://promilia.wiki/pet` 图鉴 RSC 的「骑乘类型」+ `/content/v2/details/pet/{id}.json` 的 `petEcology.mount`）。脚本 `tools/fetch_mounts.py` → `public/mounts.json`（76KB，**50 个可骑乘形态 / 48 只奇波**，客户端 3217420）。
- 每只含：图鉴编号 / 属性 / 种族 / 阶段 / 体型 / 定位 / 身高 / 家园工种 / 特性 / 骑乘方式 / 各模式「基准 + 抓到区间 0.92~1.10」/ 固定速度 / 骑乘技能 / 进化链 / 获取方式（来源 / 地图 / 进化前置）。
- 界面：三大类最快卡（陆行 900 烈豹·霆羽兽 / 飞行 850 碧羽灵龙·燎焰炽龙 / 游泳 910 猎燃狂鲨）、搜索（支持旧名，如「炎豹」→「烈豹」）/ 移动方式（含滑翔）/ 只看固定速度、7 列数据表，点行展开特性与进化链。**30 档柱状图已删除**（用户反馈意义不明）。
- **口径**：速度取 Lv.1 / 饱腹充足面板基准，抓到后 = 基准 × 0.92~1.10（30 档），不计骑术加成；固定速度 6 个（乌尔 / 帕莫拉 / 洛伊莱 / 盖娅 / 苗鸡 / 菜鸡的剧情或牵绊形态）。
- **数据源说明**：官方概率公示只有 52 行旧译名，漏了森彩灵蝶等客户端可骑形态；azurpromiliawiki 的 207 只奇波页没有骑乘 / 速度字段（`骑` 出现 0 次），不能用。promilia 的数值与官方公示一致（星鳐游泳 872.7、洛伊莱 850/750.04）。


#### 数值底座

- 数据：NGA《蓝原数据机制导论》v2.17（tid=47985685）§6.6.2 / §6.6.3 / §6.6.4 蒸馏。**正文默认折叠，需点开 65 个 `button[name=collapseSwitchButton]` 才能拿到全量（17 万字符）**。
- 内容：面板移速 `⌊基础 × K_个体 × (1+B_骑术) × K_饱腹⌋`（100 点 = 1 m/s）；骑术 I/II 各 +5%；个体 0.92~1.10×（2.76 / 68.37 / 24.70 / 4.17%）；冲刺基准 1200；饱腹 ×1.00 / 0.80 / 0.50；霆羽兽 3.02× 爆发 + 4.0s 冷却。
- 界面：结论卡（霆羽兽 900→1089、冲刺 3624、4.0s）+ 公式 + 三个乘区 + 理论极速排行（默认前 8，可展开 52 只）。
- **结论**：霆羽兽理论第一（同为 900 的炎豹因无爆发、5.5s 冷却排第二）。

#### 概率公示

- 数据源：`https://azurpromilia.nexon.com/support/probability`
  - 板块列表：`/api/community/board/8067/threads?isGroup=false&paginationType=PAGING&pageSize=50&pageNo=1&blockSize=20&reqStr=npsnUser`（**板块 id 8067**，不是 `CS_PROBABILITY`）；
  - 板块页 `/support/probability/{threadId}` 是**客户端渲染** → headless Edge + CDP 读 DOM（正文表、`a.thread_files__link` 附件、`m.nexon.com/probability/{id}` 明细链接）；
  - 明细页 `m.nexon.com/probability/{id}?client_id=MTU0NTc4Ng&language=ko` 是**静态 HTML**，直接 HTTP 抓。
- 中文对照：
  - `tools/kibo-name-map.json`（391 条）：奇波 / 蛋 / 回声 / 地区 / 表内文案 → 国服名，按语义对到 wiki 的 208 个国服奇波名（同族按形态阶数：`워터링/워터령/워터킹 → 水灵仔/水灵偶/汐灵偶`）。
  - 观测板块的角色 / 灵子 / 卡池名来自国服官网《概率公示》5 张官方图（`NAME_MAP`，79 条）：弦定 / 羁点 / 恒常 / 恒序 / 始源观测。
  - 全表 18599 格 **0 韩文**；术语统一为**星彩**（不是星光）。
- 表格结构：官方一个 `<table>` 常叠多段 → `split_into_blocks()` 三重切段（整行标题 / 上一行是百分比而本行像表头 / 空标题块丢弃），标题单独存 `title`；表头 rowspan 延续并进表头；页面内多表全渲染（`embedded` 模式，外层统一滚动）。11 页 → **32 段**。
- 修过的坑：表格外层没有高度约束导致「看不到下面数据」（改 `h-full min-h-0 overflow-auto`）；板块头部堆太多把表格挤扁（去掉与页签重复的板块速览表）。

### 5.2 角色养成（角色图鉴页）

- **当前已回退到手写攻略版**（2026-12-12 用户要求）：`src/modules/character/CharacterGuideView.tsx`（从 `d9b63f2^` 恢复）提供「角色图鉴 / 装备图鉴」双 tab，左侧角色列表 + 右侧材料汇总、毕业奇波与因子、套装掉落、武器、灵子、队友；**没有角色技能栏**。
- promilia 版 `CharacterWikiView.tsx` 与 `src/data/characterWiki.ts` 保留但不再被引用；`App.tsx` 的「角色养成」指向旧版。`public/character-guides.json` 仍有数据，切回只需改 import。
- 材料汇总仍取 azurpromiliawiki（`public/character-materials.json`）。
- **毕业奇波**：`src/data/characterRecommendations.ts` 的 `kibos` 由 `tools/fetch_character_recommendations.py` 从 azurpromiliawiki 角色页「推荐奇波」同步（22 角色；星临者 10 只）。**夏儿例外**：UI 里保留社区黄鸭的「黄羽阿尔比」作毕业主推，wiki 的水灵偶 / 晶晶萤作优质替代。队伍 / 灵子 / 定弦等其它字段保持原样。
- 旧的手写数据 `src/data/characterGuides.ts`、`characterRecommendations.ts` 与它们的单测继续使用（不再只是测试用）。


### 5.3 自动任务（三个独立页面）

- `AutoTaskView.tsx` 只做壳：任务列表（一键家园 / 地图 Boss / 刷银币）+ 运行状态订阅 + 暂停 + 断点刷新。
- `MapBossPanel.tsx`：选怪队列 / 筛选 / 次数 / 职业策略 / 顺序预览 / 本任务日志 / 标定清单 / 清除断点。
- `SilverFarmPanel.tsx`：每只次数 / 图鉴筛选 / 五个启动动作 / 本任务日志 / 断点提示。
- `autoTaskShared.tsx`：状态徽章 + 暂停、日志面板、开关行。
- 行为不变：`startTask` payload、`emergencyStop`、断点、localStorage 键（`aptools_boss_queue_v1` / `aptools_boss_slot_classes_v1`）全部沿用。

### 5.4 角色页栏位顺序（`ae1ce14`）

总览 → 培养材料（独立块）→ 左栏（毕业奇波 → 套装与掉落副本）/ 右栏（灵子 → 武器）→ 底部通栏队友；删掉重复的「培养推荐」卡。
注：该页在 `d9b63f2` 后曾被 promilia 版取代，2026-12-12 又按用户要求回退到这一版；现在生效的就是旧版。

---

## 6. 数据管线一览（重跑命令）

| 脚本 | 产物 | 依赖 | 命令 |
|---|---|---|---|
| `tools/fetch_probability.py` | `public/probability.json` | Python + `websockets` / `bs4` / `lxml` + Edge | `python tools\fetch_probability.py`（`--no-browser` 复用 `tools/.cache/probability` 渲染结果；`--probe` 只看统计） |
| `tools/fetch_homestead_kibos.py` | `public/homestead-kibos.json` | Python + `openpyxl`；附件缓存 `tools/.cache/nga/homestead.zip` | `python tools\fetch_homestead_kibos.py [--refresh]` |
| `tools/fetch_mounts.py` | `public/mounts.json` | promilia.wiki 图鉴页 + 详情 JSON；缓存 `tools/.cache/promilia/` | `python tools\fetch_mounts.py [--refresh]` |
| `tools/fetch_mechanics.py` | `public/mechanics-core.json` | 读 `public/mounts.json` | `python tools\fetch_mechanics.py` |
| `tools/fetch_characters.py` | `public/character-guides.json` | Python 标准库；缓存 `tools/.cache/promilia/heroes/` | `python tools\fetch_characters.py` |
| `tools/fetch_character_materials.ps1` | `public/character-materials.json` | **pwsh 7** | `pwsh tools\fetch_character_materials.ps1` |
| `tools/fetch_character_recommendations.py` | `src/data/characterRecommendations.ts`（只改 kibos） | azurpromiliawiki 角色页；缓存 `tools/.cache/apwiki/characters/` | `python tools\fetch_character_recommendations.py [--refresh]` |

顺序：`probability → mounts → mechanics`；`homestead`、`characters` 独立。

外部数据源速查：
- 韩网官方概率公示：`https://azurpromilia.nexon.com/support/probability`
- 国服官网概率公示（只有 5 个观测卡池，明细是图片）：`https://azurpromilia.manjuu.com/home/news/`
- promilia.wiki（星原档案室）：`https://promilia.wiki/hero`、`/pet/{id}`、`/vehicle`；数据接口 `/content/v2/details/hero/{id}.json.gz`、`/content/v2/details/pet/{id}.json.gz`
- NGA：`tid=48013187`（家园奇波总表附件）、`tid=47985685`（数据机制导论，折叠正文）
- azurpromiliawiki：`https://azurpromiliawiki.net/zh-cn/c/{id}/`（材料）

---

## 7. 已知坑（务必看）

1. **文案编码**：`.ps1` 必须用 pwsh 7 跑；Python 脚本内部已把 stdout 切 UTF-8，命令行仍建议 `$env:PYTHONIOENCODING="utf-8"`。
2. **韩网概率页**：`/api/support/probability`、`/api/community/board/CS_PROBABILITY` 都不存在，别再试；只有 board 8067 + CDP 渲染 + `m.nexon.com` 静态页这三步可用。
3. **官方概率表是 Excel 贴进 HTML 的宽表**：要展开 `rowspan/colspan`，并按 §5.1 的三重切段处理，否则列会错位。
4. **术语**：游戏里是**星彩**（不是星光）；奇波 / 灵子 / 回声 / 观测 / 保底 / 综合概率（含保底）都按国服叫法。
5. **NGA**：直连 403，只能浏览器；长帖正文默认折叠（`button[name=collapseSwitchButton]`），不点开只有目录。
6. **promilia.wiki**：图标是 `/api/media/v1/{sha256}` 相对路径，前端不引用外链图；角色头像仍用本地 `public/gacha-assets/avatars/{id}.png`。
7. **国服客户端** `E:\AzurPromilia`：`.r` bundle 是 AES 加密（连 UnityFS 头都没有），UnityPy 读不出；游戏内没有概率公示页面（用户确认）。
8. **表格滚动**：内容区必须 `h-full min-h-0 overflow-auto`，父级 `overflow:hidden` 会把内容裁掉且无法滚动。
9. **dev server**：`1420` 端口固定；Vite 挂了会让 public 资源 404。`预览游戏数据.bat` 会先杀掉占用 1420 的 node 再起。
10. GitHub / CNB 推送凭据已存；CNB Release 附件上传 403 属已知。

---

## 8. 验证命令（改完必跑）

```powershell
cd G:\antigravity\AzPrTools
npm run lint          # tsc --noEmit
npm test              # vitest：10 文件 / 47 项
npm run build         # tsc + vite build
cargo test --lib --manifest-path src-tauri\Cargo.toml   # 15 passed / 2 ignored（本轮没动 Rust）
```

界面自查：双击 `预览游戏数据.bat`，重点看
`游戏数据 →（家园奇波 / 坐骑 / 数值底座 / 概率公示）` 与 `角色养成`、`自动任务`。

---

## 9. 待办 / 下一步

1. **发版**：用户说「发版」时把这 21 个提交一起发 0.3.0（`version.json`、`package.json`、`Cargo.toml`、`tauri.conf.json` 四处版本一致）。
2. 概率公示：附件 xlsx（星链 / 综合 / 详细能力值）目前只给下载入口，没解析；表里「바로가기」仍是纯文字。
3. 角色页：已回退到手写版，`characterGuides.ts` / `characterRecommendations.ts` 重新启用；promilia 版 `CharacterWikiView.tsx` / `characterWiki.ts` 暂留未引用，后续要清理或切回都只需改 `App.tsx` 的 import。
4. 坐骑：已改为 promilia 客户端全量（50 个可骑乘形态），后续若客户端新增坐骑，重跑 `tools/fetch_mounts.py --refresh` 即可。
5. 版本活动动态拉取仍未实现（旧方案见 git 历史里的第一版交接文档）。
6. 奇波多源核对（B 站 / NGA）仍受限于字幕与限流。

---

## 10. 建议的下个会话开场

> 读 `docs/SESSION-HANDOFF-2026-12-12.md`。上一轮把「游戏数据」做成 4 个 tab（家园奇波 / 坐骑 / 数值底座 / 概率公示），角色页已回退到手写攻略版，自动任务拆成三页；提交都在本地，没发版。
> 先 `git log --oneline -3` 确认状态，再按 §9 的待办挑一件做；**不要自己发版**。
