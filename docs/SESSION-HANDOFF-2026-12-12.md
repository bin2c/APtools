# APtools 会话交接（2026-12-12）

> 给下一个会话看的上下文摘要。工程只有一个在用副本：**`G:\antigravity\AzPrTools`**。
> `G:\mydeepseek\AzPrTools` 是旧的 v0.1.0 快照（没有 .git），**不要在那里改**。

---

## 1. 当前状态（一句话）

- 线上最新发布：**v0.2.9**（GitHub Release + CNB 清单已同步）。
- 本地 `main` 比 `github/main` **多 21 个提交**（含本文件最初的交接提交），工作区干净，**没推、没打 tag、没发版**。
- 这批改动按约定攒着，**等用户说“发版”再一起发 0.3.0**，不要再改一点发一版。

```text
HEAD = 角色图鉴栏位重排 + 游戏数据去掉属性克制图位（本轮最后一条）
v0.2.9 = 6522806 release: v0.2.9
```

---

## 2. 已发布版本都做了什么

| 版本 | 内容 |
|---|---|
| v0.2.6 | 增量更新能力：`version.json` 增加 `patch{fromVersion,url,size,sha256}`；发布脚本保留 `_baseline` 逐文件 diff；更新器优先补丁、失败回退全量；设置页双按钮 |
| v0.2.7 | 抽卡期望由 62.5 校准为 **58.3 抽/金**（综合概率 ~1.72%），运势档位与单测同步 |
| v0.2.8 | 设置 → 常规：「关闭窗口时」改为 **直接退出 / 最小化到托盘** 二选一 |
| v0.2.9 | 角色页：删掉旧的「升级与突破材料规划」面板，改为**材料汇总**（周本素材 + 升满 12 阶总计），数据来自 azurpromiliawiki.net |

发布资产命名：`APtools-v{ver}-win64-portable.zip`、`APtools-v{ver}-patch-from-v{prev}.zip`。
发版脚本：`tools/publish_release.ps1 -Version x.y.z -NotesFile release_portable\_release_notes_vx.y.z.txt`。
CNB Release 附件上传一直 403（令牌缺 `repo-release:rw`），但 CNB 的 git 与 `version.json` 是同步的，zip 回退 GitHub。

---

## 3. 本地未发布的 21 个提交（就是“这批”）

| commit | 内容 | 主要文件 |
|---|---|---|
| `1f40eab` | 材料汇总加图标 + 角色数据抓取脚本 | `src/modules/character/CharacterGuideView.tsx`、`public/materials/sprite_item.webp`、`tools/fetch_character_materials.ps1` |
| `4715fd8` | 角色页新增 wiki 培养推荐（队伍/奇波/灵子/定弦） | `CharacterGuideView.tsx`、`src/data/characterRecommendations.ts`、`public/character-profiles.json`、`tools/fetch_character_profiles.ps1` |
| `a7fde05` | 奇波/队伍改用 wiki 推荐；**夏儿按社区用「黄羽阿尔比（黄鸭）」**，标“社区实战” | `CharacterGuideView.tsx` |
| `ae9fb9c` | 本地预览启动 bat | `预览最新改动.bat` |
| `422a9d5` | 设置 → 「启动时自动检查更新」开关（默认开，静默） | `SettingsView.tsx`、`useAppStore.ts`、`types/app.ts`、`nativeBridge.ts`、`src-tauri/src/models.rs` |
| `fe93642` | 更新日志 | `UPDATE_LOG.md` |
| `191542c` | 设置页「内置更新器」改名「更新设置」 | `SettingsView.tsx` |
| `3bd4c06` | 本次会话交接文档 | `docs/SESSION-HANDOFF-2026-12-12.md` |
| 第 9 条 | **新增「游戏数据」模块**：韩网概率公示 5 板块（属性克制图位随后删除） | `src/modules/gamedata/*`、`src/data/probability.ts`、`src/utils/probabilityTable.ts`、`public/probability.json`、`tools/fetch_probability.py` |
| 第 10 条 | 角色图鉴栏位重排（材料→奇波→套装→队友，灵子在右）+ 游戏数据去掉属性克制 | `CharacterGuideView.tsx`、`GameDataView.tsx`、README、UPDATE_LOG |
| 第 11 条 | 自动任务拆成三个独立任务页（地图 Boss / 刷银币 不再共用界面） | `AutoTaskView.tsx`、`MapBossPanel.tsx`、`SilverFarmPanel.tsx`、`autoTaskShared.tsx` |
| 第 12 条 | 概率表表体文字全中文化（实体名保留韩服原名 + 界面说明） | `tools/fetch_probability.py`、`public/probability.json`、`ProbabilityTableView.tsx`、`GameDataView.tsx` |
| 第 13 条 | 修表格滚动裁切 + 观测板块换国服官方中文名（79 条对照） | `ProbabilityTableView.tsx`、`GameDataView.tsx`、`tools/fetch_probability.py` |
| 第 14 条 | 4 个韩服板块也全中文化（391 条奇波名对照，全表 0 韩文） | `tools/kibo-name-map.json`、`tools/fetch_probability.py`、`public/probability.json` |
| 第 15 条 | 游戏数据新增「家园奇波」板块（216 只 × 9 工种热力表 + 世界等级加成） | `tools/fetch_homestead_kibos.py`、`public/homestead-kibos.json`、`HomesteadPanel.tsx` |
| 第 16 条 | 游戏数据新增「坐骑」板块（30 档速度分布 + 50 条奇波基础速度）+ 预览 bat | `tools/fetch_mounts.py`、`public/mounts.json`、`MountPanel.tsx`、`预览游戏数据.bat` |
| 第 17 条 | 星链表按段拆分 + 家园/坐骑加地图/图鉴跳转 | `tools/fetch_probability.py`、`ProbabilityTableView.tsx`、`KiboJump.tsx`、`KiboCodexView.tsx` |
| 第 18 条 | 坐骑补「基础数据」说明 + 名单切分修正（50 → 52 只） | `tools/fetch_mounts.py`、`public/mounts.json`、`MountPanel.tsx` |
| 第 19 条 | 概率公示术语改为「星彩」+ 按段拆成 32 段（表头与内容对齐） | `tools/fetch_probability.py`、`ProbabilityTableView.tsx` |
| 第 20 条 | 新增「数值底座」板块（移速公式 / 理论极速排行，霆羽兽登顶） | `tools/fetch_mechanics.py`、`public/mechanics-core.json`、`MechanicsPanel.tsx` |
| 第 21 条（HEAD） | 角色攻略全量改用 promilia.wiki（23 角色，删旧手写页） | `tools/fetch_characters.py`、`public/character-guides.json`、`src/data/characterWiki.ts`、`CharacterWikiView.tsx` |

### 3.1 材料汇总数据（v0.2.9 已上线，本地又加了图标）

- 数据源：`https://azurpromiliawiki.net/zh-cn/c/{角色id}/`
- 抓取脚本：`tools/fetch_character_materials.ps1`（带 `tools/.cache/apwiki/` 缓存）
- 产物：`public/character-materials.json` → `src/data/characterMaterials.ts`
- 规则：周本素材（往厄残影，第 6~11 阶共 24 个）+ 升满 12 阶总计；**排除元素微粒**；天赋书/经验另计
- 三只周本：暗焰兽（悖论的利爪）/ 双翼之舞（林间的迷梦）/ 灾陨者（狂潮的回声）
- 图标：`public/materials/sprite_item.webp`（936×572 雪碧图），坐标写死在 `CharacterGuideView.tsx` 的 `MATERIAL_ICON`

### 3.2 培养推荐数据

- 脚本：`tools/fetch_character_profiles.ps1`
- 产物：`public/character-profiles.json` → `src/data/characterRecommendations.ts`
- 字段：推荐队伍（主攻/辅助）、推荐奇波（1~3 个）、推荐灵子、定弦推荐
- **已知脏数据**：辅助标签会混进名字、部分角色主攻为空、星临者奇波列表抓太多；目前 UI 做了过滤，但数据层还没彻底清洗——**下一轮要修**

---

## 4. 用户明确的产品决定

1. **不要一改就发版**：本地攒，一次发 0.3.0。
2. **材料汇总样式**：参考用户给的截图（周本素材卡 + 升满总计 + 图标），不要元素微粒。
3. **奇波冲突**：wiki 打底 + 社区实战修正，**界面上标来源**，不硬选一个。
   - 已确认：夏儿 → 黄鸭（黄羽阿尔比，社区）；wiki 给的是水灵偶/晶晶萤。
   - 已确认：佩佩 → 角斗蜥（wiki 与早期结论一致）。
4. **属性克制图不用画**：用户会自己找图，直接放进「游戏数据」模块第一屏。
5. **版本活动要“全”**：不能只抓一个页面，要合并官网最新消息 + 活动/关卡页，去重。

---

## 5. 待办（按优先级）

### 5.1 新模块「游戏数据」（本轮已完成）

**状态：概率公示 5 板块已落地，已在本地提交（未发版）。属性克制图位已按用户要求删掉，模块打开就是概率表。**

- 侧边栏「其他」首位 `游戏数据`（`NavModuleId = "gamedata"`）；`types/app.ts` / `useAppStore.ts` 的 `VALID_MODULES` / `Sidebar.tsx` / `App.tsx` 四处已同步。
- 内容：5 个板块 / 11 张明细表 / 2543 行，`public/probability.json`（610KB，2026-12-12 抓取）+ `src/data/probability.ts`（类型 + 运行时 fetch，带缓存）。左侧切板块，右侧切明细页；宽表多行表头 + 分组条，>40 行出现行过滤器，官方附件与韩文说明在页内可开。
- **属性克制图位已删除**（用户明确不要这个入口）：`AttributeChartPanel.tsx`、`public/game-data/`、README 放图说明全部移除，不要再加回来。

**概率页抓取链（已验证，别再重复试）**

1. `https://azurpromilia.nexon.com/api/community/board/8067/threads?isGroup=false&paginationType=PAGING&pageSize=50&pageNo=1&blockSize=20&reqStr=npsnUser` → 5 条板块公告（**板块 id 是 8067**，不是 `CS_PROBABILITY`）。
2. `/support/probability/{threadId}` 是客户端渲染，初始 HTML 只有导航 → headless Edge + CDP 渲染后读 DOM：正文表格、`a.thread_files__link`（附件 xlsx）、`a[href*='m.nexon.com/probability/']`（明细页链接）。
3. 明细页 `https://m.nexon.com/probability/{id}?client_id=MTU0NTc4Ng&language=ko` 是**静态 HTML**（440KB，表格直接在 `<table>` 里），curl/Invoke-WebRequest 即可，不用浏览器。

| 板块 | 明细页 | 表格行数 | 备注 |
|---|---|---|---|
| 관측(픽업) 확률 | 7972 / 7971 / 7949 / 7948 / 7967 | 322 | 命运 / 缘分 / 秩序 / 永恒 / 跃迁观测 |
| 스타링크 포획 확률 | 8065 | 64 | 捕获概率本体只在附件 xlsx（交互计算器） |
| 키보 능력치 확률 | 7969 / 7973 / 7970 | 1259 | 综合/详细能力值也只在附件 xlsx |
| 알 부화 키보 획득 | 7966 | 594 | 含保底型说明 |
| 키보 획득 시 에코 획득 | 7968 | 284 | 按世界难度 1~7 分列 |

- 解析要点（`tools/fetch_probability.py`）：官方表格是 Excel 粘进 HTML 的宽表，要展开 `rowspan/colspan`、把相邻同文格子合并回 `colSpan`；`headerRowCount` 取「第一个出现百分比的行」并夹在 3 行内（合并单元格会把表头堆到 184 行）；「一格撑满整行」的行记为 `dividerRows` 渲染成分组条。
- 翻译策略：只对照确定的术语（板块名 / 表头 / 星级 / 类型），角色与物品名保留韩文原文，界面中文标题 + 韩文小字，**不做机器翻译**。
- 数据更新：`python tools\fetch_probability.py`（`--no-browser` 可复用 `tools/.cache/probability` 的渲染结果只重跑解析）；依赖 `websockets / beautifulsoup4 / lxml`（本机已装）。

**中文化进度（2026-12-12 第三轮，最新）**

- **观测板块已 0 韩文**：`tools/fetch_probability.py` 里有 79 条 `NAME_MAP`（21 角色 / 20 四星灵子 / 23 三星灵子 / 5 五星灵子 / 5 卡池名 / 表内文案），来源是国服官网 5 张官方图；三星与四星灵子用「集合 1:1 对应」（先语义对上确定项，剩余项唯一配对）。卡池名对上国服：弦定 / 羁点 / 恒常 / 恒序 / 始源观测。
- 涂山小玉的 2 个灵子标题与 5 个五星灵子标题是语义直译（国服图未单列），有官方名时改 `NAME_MAP` 即可。
- **4 个板块也已全中文**：`tools/kibo-name-map.json` 391 条对照（奇波名、蛋名、回声名、地区、表内文案），按语义对到 wiki 的 208 个国服名（同族按形态阶数：워터링/령/킹 → 水灵仔/水灵偶/汐灵偶）。全表 18599 格 **0 韩文**。
- 少数纯创意名（如 뚜루→嘟噜、톡톡딩→啵啵丁）是语义对应，若游戏内叫法不同改 `kibo-name-map.json` 即可。
- 中文名的**已知来源**：国服官网《概率公示》5 篇公告（只有观测卡池，明细是图片），图里能读出官方中文角色 19 个 + 灵子 46 个；其余 4 个板块（星链 / 能力值 / 蛋孵化 / 回声）国服**没有**中文公示。
- **已排除的取数路径（别再试）**：
  1. 用户确认：游戏内没有概率公示页面；
  2. 国服客户端 `E:\AzurPromilia`：42391 个 `.r` bundle + 116 个 `.pak`，grep「概率公示」零命中；`.r` 文件连 UnityFS 头都没有（AES 加密），UnityPy 读不了；
  3. KR 概率页 `?language=zh` 等参数无效，返回内容与 ko 完全相同。
- **候选第 3 方源**：`promilia.wiki`（星原档案室）用与客户端相同的 `pet=500068` 这类 id，`thegameswiki.com` 有英文 kibo 列表——如果要继续做名字对照，这两处是目前最有希望的桥。

**下一步可做（未做）**

- 观测板块：按国服官方 4 张卡池图把角色/灵子名对上去（约 65 个名字，可核对）。
- 其余 4 板块实体名：需要一份官方中韩对照，否则只能保留韩文。
- 附件 xlsx（星链 / 综合 / 详细能力值）目前只给下载入口，没解析；要做需要按输入条件重算，工作量大，建议先问用户是否真需要。
- 表里的「바로가기」格现在是纯文字，可做成点击跳对应明细页（需要抓取时记录每行链接位置）。

### 5.2 版本活动动态拉取（方案已批准，未实现）

- 目标：应用启动 + 每 6 小时 + 手动刷新，拉取活动数据；失败用缓存；用户自定义的活动保留。
- 数据源要“全”：官网最新消息 + 活动/关卡页 + 现有 `DEFAULT_VERSION_SCHEDULE` 合并去重。
- 现有实现：`src/services/staminaBridge.ts` 的 `DEFAULT_VERSION_SCHEDULE`（localStorage 键 `aptools.version_schedule.v4`），只有倒计时每秒刷新，**没有任何联网**。
- 注意：已存在 localStorage 的用户不会被新默认值覆盖，需要合并策略或“恢复默认”。

### 5.3 角色攻略剩余替换

- 已完成：培养推荐卡 + 奇波/队伍切换。
- 2026-12-12 二次调整：右栏重排为「总览 → 培养材料（独立块）→ 左栏（毕业奇波 → 套装副本）/ 右栏（灵子 → 武器）→ 底部通栏队友」，删掉重复的「培养推荐」卡片。
- 未完成：技能倍率、星赐临阶明细、装备/定弦、旧的手写套装与队友说明——目标是用 wiki 数据逐块替换，删掉没有来源的内容。

### 5.4 奇波多源核对

- 来源：azurpromiliawiki（可抓）、B 站（视频无字幕、专栏接口限流 `-509` / `-412`，带 cookie 会话可缓解）、NGA（403 需登录）。
- B 站 API 可用姿势：先 GET `https://www.bilibili.com/` 拿 cookie，再调 `api.bilibili.com/x/web-interface/view?bvid=`、`x/player/wbi/v2`（需 wbi 签名，脚本思路见下）。
- 视频转写：本机有 `faster-whisper + torch`，但 whisper-small 模型 484MB 在本地网络反复限速（峰值 3MB/s，长文件掉到 100KB/s），三次下载都没完成；要转写需先解决模型下载（分块 Range 也只成功了一部分）。

---

## 6. 常用命令 / 验证

```powershell
cd G:\antigravity\AzPrTools

npm run lint          # tsc --noEmit
npm test              # vitest，9 文件 39 项
npm run build         # tsc + vite build
cargo test --lib --manifest-path src-tauri\Cargo.toml   # 15 passed / 2 ignored

# 本地预览（dev 模式，需管理员）
.\预览最新改动.bat
# 或
npm run tauri dev
```

- dev 模式端口固定 `127.0.0.1:1420`；**Vite 挂了会导致头像等 public 资源 404**（用户遇到过一次），重开即可。
- 打包发布只在用户说“发版”时执行；发版前确认 `version.json`、`package.json`、`Cargo.toml`、`tauri.conf.json` 版本一致。

---

## 7. 已知坑

1. **`.ps1` 编码**：仓库里的抓取脚本必须用 **PowerShell 7（pwsh）** 跑；用 `powershell.exe`（5.1）会按 ANSI 读中文导致解析错误。或者给脚本加 UTF-8 BOM。
2. `[IO.File]` 用的是进程工作目录，不是 PowerShell 的 `Set-Location`，脚本里一律用绝对路径。
3. 字符串插值：`"$name: ..."` 会被当成变量作用域，写 `${name}`。
4. BWiki 已停更（用户明确说“之前的都停了”），不要再拿它当数据源；它有 EdgeOne 限流，连续请求会 567。
5. 韩网概率页：`/api/support/probability`、`/api/community/board/CS_PROBABILITY` 这些**都不存在**，别再试；能用的只有 §5.1 那三条（board 8067 → CDP 渲染板块页 → `m.nexon.com` 静态明细页）。
6. `tools/fetch_probability.py` 是 Python 脚本：Windows 控制台默认 GBK，韩文会把进程打崩（`UnicodeEncodeError`），脚本内部已 `reconfigure(encoding="utf-8")`；另跑时设 `$env:PYTHONIOENCODING="utf-8"` 更保险。
7. 官方概率表是从 Excel 直接粘进 HTML 的宽表（大量 `colspan/rowspan`），别当成语义表格直接读；要按 §5.1 的展开+合并规则处理，否则列会全错位。
8. GitHub / CNB 推送凭据已存，`git push` 可用；CNB Release 附件上传 403 属已知。

---

## 8. 建议的下个会话开场

> 读 `docs/SESSION-HANDOFF-2026-12-12.md`。「游戏数据」模块第一版已完成（模块壳 + 属性克制图位 + 5 个概率板块 11 张表）。下一步：用户把属性克制图放到 `public/game-data/attribute-chart.png` 后验收第一屏；再决定是否解析附件 xlsx（星链 / 综合 / 详细能力值）与把表里的「바로가기」做成可点跳转。仍然不要发版。

---

## 9. 本次会话还讨论过、但没落地的

- B 站视频总结：已拿到章节（全五星攻略：小玉 00:26 / 末音 02:18 / 兰香子 03:43 / 米砂 04:36 / 红宝石 05:24 / 夏儿·阿比 06:43 / 姬瑟贝露 08:43 / 佩佩·璐璐卡 10:10 / 法兰塔 12:13；奇波攻略：战斗奇波 00:44 / 跑图 04:22 / 家园 05:25 / 抓取 06:01 / 养成 08:34），但字幕为 0、AI 总结接口 403，音频转写因模型下载失败没做成。
- ResizeObserver 日志噪声：`App.tsx` 全局 error 监听会把 `ResizeObserver loop completed…` 记成错误；已讨论用正则过滤，**未实现**。
- 抽卡期望 58.3 已在 v0.2.7 上线。
