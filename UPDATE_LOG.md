# 更新记录 UPDATE_LOG

## 更新历史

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
- **口径**：速度取 Lv.1 / 饱腹充足的面板基准，抓到后 = 基准 × 0.92~1.10（30 档），不计骑术加成；「固定速度」6 个（乌尔 / 帕莫拉 / 洛伊莱 / 盖娅 / 苗鸡 / 菜鸡的剧情或牵绊形态）。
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
