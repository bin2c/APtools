# APtools 构建与数据管线工具 (`tools/`)

本目录用于存放离线资源构建、数据同步与发布自动化脚本（与主程序代码解耦）：

1. **离线瓦片与信标构建（Phase 1）**：
   - 继承自 `G:\codex\ShinyHelper-public\tools\build_own_maps.py`，统一输出 `8192×8192` 坐标系下的 `xysg / fls` 256×256 离线瓦片、`xll` 居中偏移 `3072,3072` 底图、`d2/d8` 定位缓存及 `teleports.json`（26 个传送信标）。
2. **奇波图鉴目录同步（Phase 2）**：
   - 离线生成与校验热更新数据包 `kibo_catalog.json` 与 WebP 缩略图。
3. **双源发版与签名脚本（Phase 5）**：
   - 自动构建 Tauri 安装包、生成 ED25519 签名与 SHA-256 校验清单，同步更新 GitHub Releases 与 Gitee 镜像清单 `latest.json`。

## 数据抓取脚本

| 脚本 | 产物 | 说明 |
| --- | --- | --- |
| `fetch_character_materials.ps1` | `public/character-materials.json` → `src/data/characterMaterials.ts` | 角色升阶材料（azurpromiliawiki.net），必须用 **pwsh 7** 跑 |
| `fetch_character_profiles.ps1` | `public/character-profiles.json` → `src/data/characterRecommendations.ts` | 培养推荐（队伍 / 奇波 / 灵子 / 定弦） |
| `fetch_probability.py` | `public/probability.json` | 韩网官方概率公示：5 个板块 / 11 张明细表 |

`fetch_probability.py` 的抓取链（这几个地址已验证，别再重复试错）：

1. `GET https://azurpromilia.nexon.com/api/community/board/8067/threads?...` → 5 条板块公告（板块 id 就是 8067）；
2. `/support/probability/{threadId}` 是**客户端渲染**，初始 HTML 里没有表 → 起 `msedge --headless=new --remote-debugging-port` 用 CDP 渲染后读 DOM（正文表格、`a.thread_files__link` 附件、`m.nexon.com/probability/{id}` 明细链接）；
3. 明细页 `https://m.nexon.com/probability/{id}?client_id=MTU0NTc4Ng&language=ko` 是**静态 HTML**，直接 HTTP 抓即可，不需要浏览器。

```powershell
python tools\fetch_probability.py              # 抓取 + 生成 public/probability.json
python tools\fetch_probability.py --probe      # 只打印结构统计，不落盘
python tools\fetch_probability.py --no-browser # 复用 tools/.cache/probability 的渲染结果，只重跑解析
```

依赖：`pip install websockets beautifulsoup4 lxml`。Windows 控制台默认 GBK，韩文会打崩进程，脚本内部已把 stdout 切到 UTF-8。
