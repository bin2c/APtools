# APtools 会话交接（2026-12-12）

> 给下一个会话看的上下文摘要。工程只有一个在用副本：**`G:\antigravity\AzPrTools`**。
> `G:\mydeepseek\AzPrTools` 是旧的 v0.1.0 快照（没有 .git），**不要在那里改**。

---

## 1. 当前状态（一句话）

- 线上最新发布：**v0.2.9**（GitHub Release + CNB 清单已同步）。
- 本地 `main` 比 `github/main` **多 7 个提交**，工作区干净，**没推、没打 tag、没发版**。
- 这批改动按约定攒着，**等用户说“发版”再一起发 0.3.0**，不要再改一点发一版。

```text
HEAD = 191542c  chore: 设置页「内置更新器」改名为「更新设置」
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

## 3. 本地未发布的 7 个提交（就是“这批”）

| commit | 内容 | 主要文件 |
|---|---|---|
| `1f40eab` | 材料汇总加图标 + 角色数据抓取脚本 | `src/modules/character/CharacterGuideView.tsx`、`public/materials/sprite_item.webp`、`tools/fetch_character_materials.ps1` |
| `4715fd8` | 角色页新增 wiki 培养推荐（队伍/奇波/灵子/定弦） | `CharacterGuideView.tsx`、`src/data/characterRecommendations.ts`、`public/character-profiles.json`、`tools/fetch_character_profiles.ps1` |
| `a7fde05` | 奇波/队伍改用 wiki 推荐；**夏儿按社区用「黄羽阿尔比（黄鸭）」**，标“社区实战” | `CharacterGuideView.tsx` |
| `ae9fb9c` | 本地预览启动 bat | `预览最新改动.bat` |
| `422a9d5` | 设置 → 「启动时自动检查更新」开关（默认开，静默） | `SettingsView.tsx`、`useAppStore.ts`、`types/app.ts`、`nativeBridge.ts`、`src-tauri/src/models.rs` |
| `fe93642` | 更新日志 | `UPDATE_LOG.md` |
| `191542c` | 设置页「内置更新器」改名「更新设置」 | `SettingsView.tsx` |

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

### 5.1 新模块「游戏数据」（用户点名要做）

- 侧边栏「其他」新增 `游戏数据`；`NavModuleId` / `Sidebar.tsx` / `App.tsx` 三处要加。
- 第一屏：**属性克制关系图**（用户提供图片，不自己画）。
- 第二屏起：韩网概率表，来源 `https://azurpromilia.nexon.com/support/probability`。

**概率页现状（已排查，别重复试）**
- 是 Next.js SPA，初始 HTML / `__next_f` 里**没有表**，只有导航。
- 渲染后能拿到 5 个板块标题：
  1. 관측(픽업) 확률 — 观测（UP）概率
  2. 스타링크 포획 확률 — 星链捕获概率
  3. 키보 능력치 확률 — 奇波能力值概率
  4. 알 부화 키보 획득 확률 — 蛋孵化奇波获取概率
  5. 키보 획득 시 에코 획득 확률 — 获得奇波时回声获取概率
- 已排除：`/api/support/probability`（404）、`/api/community/board/CS_PROBABILITY`（500）、`/api/community/threads?boardKey=CS_PROBABILITY`（是论坛帖）。
- 下一步：用 `msedge --headless=new --remote-debugging-port=9222` 起浏览器，CDP 抓 Network，找到点击/滚动后加载表格的那几条 XHR；没有 XHR 就用 CDP `Runtime.evaluate` 把 DOM 里展开后的表格读出来。
- 抓到后先落一份「韩文原表 + 中文对照」的 JSON 给用户过目，再接 UI。

### 5.2 版本活动动态拉取（方案已批准，未实现）

- 目标：应用启动 + 每 6 小时 + 手动刷新，拉取活动数据；失败用缓存；用户自定义的活动保留。
- 数据源要“全”：官网最新消息 + 活动/关卡页 + 现有 `DEFAULT_VERSION_SCHEDULE` 合并去重。
- 现有实现：`src/services/staminaBridge.ts` 的 `DEFAULT_VERSION_SCHEDULE`（localStorage 键 `aptools.version_schedule.v4`），只有倒计时每秒刷新，**没有任何联网**。
- 注意：已存在 localStorage 的用户不会被新默认值覆盖，需要合并策略或“恢复默认”。

### 5.3 角色攻略剩余替换

- 已完成：培养推荐卡 + 奇波/队伍切换。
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
5. 韩网概率页候选接口都试过，别再重复请求那几个。
6. GitHub / CNB 推送凭据已存，`git push` 可用；CNB Release 附件上传 403 属已知。

---

## 8. 建议的下个会话开场

> 读 `docs/SESSION-HANDOFF-2026-12-12.md`。继续做「游戏数据」模块：先加模块壳和属性克制图位（图由用户提供），然后用 CDP 抓 `azurpromilia.nexon.com/support/probability` 的 5 个概率板块。本轮不要发版，改动本地提交即可。

---

## 9. 本次会话还讨论过、但没落地的

- B 站视频总结：已拿到章节（全五星攻略：小玉 00:26 / 末音 02:18 / 兰香子 03:43 / 米砂 04:36 / 红宝石 05:24 / 夏儿·阿比 06:43 / 姬瑟贝露 08:43 / 佩佩·璐璐卡 10:10 / 法兰塔 12:13；奇波攻略：战斗奇波 00:44 / 跑图 04:22 / 家园 05:25 / 抓取 06:01 / 养成 08:34），但字幕为 0、AI 总结接口 403，音频转写因模型下载失败没做成。
- ResizeObserver 日志噪声：`App.tsx` 全局 error 监听会把 `ResizeObserver loop completed…` 记成错误；已讨论用正则过滤，**未实现**。
- 抽卡期望 58.3 已在 v0.2.7 上线。
