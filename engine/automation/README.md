# APtools 自动化引擎（engine/automation）

详见 `docs/AUTOMATION_UPGRADE_HANDOFF.md`。

```powershell
# 从仓库根目录运行全部离线测试
G:\python3.13\python.exe -X utf8 -m pytest engine\automation\tests tools\replay_tests -q
# 语法检查
Get-ChildItem engine\automation -Recurse -Filter *.py | ForEach-Object { $_.FullName } | ForEach-Object { & G:\python3.13\python.exe -m py_compile $_ }
```

- 配置：`config/*.json`（ROI、阈值、职业配置、路线、任务超时），均由 `config/schemas` 校验。
- 命令行入口：`python -X utf8 -m engine.automation.runner --task route|boss|shiny ...`，参数见 `--help`。
- 命名管道：宿主为每个会话创建 `<name>-up`（引擎→宿主）和 `<name>-down`（宿主→引擎）两条管道；消息为 UTF-8 JSON Lines。
- 感知层红线：`perception/` 不允许导入输入/抓屏后端，`tests/test_perception.py` 会静态检查。

## 管道消息

引擎 → 宿主（上行）：`status`、`checkpoint`、`alert`、`pip`、`result`、`log`、`error`。
宿主 → 引擎（下行）：`emergency_stop`、`stop`、`takeover`、`resume`、`set_fps`。

## 2026-12-29 · Vision V2 画面位移后台观测（源码试验，未发布）

- runner 通过 APTOOLS_VISION_V2_SHADOW=1 订阅 CaptureHub，默认关闭。单线程仅留最新待处理帧，结束日志 visionV2 含状态计数、最近结果、跳过帧、异常及最近 600 次处理耗时 P95。无额外截图或控制输入。
- vision_shadow.py 在中央区域执行双向 LK 光流，检查一致性并拒绝低支持度位移。分辨率、来源切换或时间不连续后重新初始化。dxPx/dyPx 为画面像素，禁止直接作为世界坐标。
- 验证通过 49 项。复测命令 python -m pytest engine/automation/tests/test_vision_shadow.py engine/automation/tests/test_capture_hub.py engine/automation/tests/test_round2_route_v2_safety.py engine/automation/tests/test_route_relock_and_minimap.py engine/automation/tests/test_route_v2_recorder.py -q
- 5 段地图/传送黑匣子回放 215 帧，其中 171 帧输出位移，39 帧拒绝，5 帧建立基准。未标注精度。待验证实际跑图、快速转向、飞行、截图延迟及资源占用，尚未接管导航。

从根目录离线回放可执行 python engine/automation/perception/vision_shadow.py <含 manifest.json 的黑匣子目录> ，可传多个目录。关闭后台观测可清除环境变量后重启任务。

## 2026-12-30 · Vision V2.1 分区光流对照（未发布）

- 在 APTOOLS_VISION_V2_SHADOW=1 下另设 APTOOLS_VISION_REGIONAL=1 可启用候选算法，默认关闭。旧方法拒绝后才使用外围分区、双向 LK 和 RANSAC 相似变换，检查支持率和覆盖范围。不接管输入。
- pytest 上次 5 组加 engine/automation/tests/test_vision_regional.py 共 56 项通过。4 组已知旋转/缩放平移误差均在 0.5 px 内。地图回放 215 帧有效输出 171 → 174，P95 约 3.91 → 5.65 ms，仅说明输出覆盖和开销。
- G:/codex/vision-v2-work/VisionV21.pyw 独立同帧比较。阶段为倒计时提示，非真实动作标签。待实测转向、骑乘、飞行。尚未进行世界坐标预测。


## 2026-12-30 · Vision V2.2 镜头旋转与小地图对照（仅观测，未发布）

- 复用外围分区光流，按假设水平视场角将特征投影到单位球，稳健拟合三维旋转，分上、下区记录剩余像素运动。残差可能来自视差、动画或模型误差，不能作为绝对高度。
- APTOOLS_VISION_V2_SHADOW=1 加 APTOOLS_VISION_CAMERA=1 选择定位同帧观测，优先于区域模式。APTOOLS_VISION_HFOV 默认 80 度（待校准）。定位未命中、跨区、时间戳不符或间隔超过 350ms 断开配对。地图距离 0.5 和 15 仅为试验分类阈值。日志 visionV2.lastFit 不参与输入控制。
- python -B -m pytest -p no:cacheprovider engine/automation/tests/test_camera_motion.py engine/automation/tests/test_vision_regional.py engine/automation/tests/test_vision_shadow.py engine/automation/tests/test_capture_hub.py engine/automation/tests/test_round2_route_v2_safety.py engine/automation/tests/test_route_relock_and_minimap.py engine/automation/tests/test_route_v2_recorder.py -q 共 64 项通过。
- G:/codex/vision-v2-work/VisionV22.pyw 独立只读窗口已在 xysg 确认定位与旋转拟合。待实测原地转向、直跑、俯仰和升降，验证视场角、地图抖动与误判。不保存截图。


### V2.2 同帧实测与短窗口修正

- camera-20261230-034621.jsonl 共 1047 帧。排除准备段后 937 帧中 715 帧得到旋转拟合。按操作提示统计，水平转镜头与直跑拟合帧的水平角绝对值中位数分别为 2.34°、0.03°。直跑帧地图位移中位数为零，单帧不能可靠分类。
- 增加 380–550 ms 地图净位移和累计旋转诊断 windowEvidence，保留单帧值。相同 pytest 命令 67 项通过。新窗口尚未实测，旧记录无坐标方向，不能重建净位移。未启用控制。


### 2026-12-30 · V2.2 直跑跳点判定修正（后台观测）

- camera-20261230-034926.jsonl 共 1048 帧。直跑提示段 187 帧中 47 帧因窗口位移超过 15 被判跳点，相邻帧最大位移 5.74。改为逐对检查窗口内相邻坐标，净位移仍用于判断持续移动。
- 延用 V2.2 回归命令 69 项通过，新增连续前进及反向跳点。旧日志缺少逐帧有向坐标，修正后待实机复测。转镜头期间仍有配对缺失，不启用控制。


## Vision 双窗口与共同地标验证（仅诊断，未发布）

- camera_motion.py 新增 shortWindow，在同一串定位上对比最少 230 ms 与原半秒窗口，记录实际跨度和 D8 速度。未沿用外部坐标阈值。已知匀速 0、10、35、70 D8/s 测试通过，实际跑图差异待采集。
- scene_match.py 提供 match_for_altitude。compare_altitude 对同参考图的共同地标重新拟合，旧 match 不带地标时返回 unknown。飞行终点和游戏控制不变。实际高度误差待验证。
- 运行 python -B -m pytest -p no:cacheprovider engine/automation/tests/test_{camera_motion,vision_regional,vision_shadow,capture_hub,round2_route_v2_safety,route_relock_and_minimap,route_v2_recorder,vision_pairing,rollback_and_flight,flight_safety_systemic,boss_r1_scene}.py -q （花括号为文件清单简写）119 项通过。G:/codex/vision-v2-work/check23.py 抽样 24 张本地场景，同图 24 次 verified，垂直平移和换图各 24 次 unknown。仅为离线防误判检查。


## 飞行终点共同地标后台对照（源码试验，默认关闭）

- APTOOLS_VISION_FLIGHT_SHADOW=1 时，现有非关键升降终点探测保留起始帧和最近一次有效检查帧的引用。完成松键流程后单个后台线程比对同一参考图上的共同地标。线程忙时跳过，退出时可能不落盘。未接管操作、未发布。
- %APPDATA%/com.aptools.desktop/automation_logs/flight-shadow-进程号.jsonl 只写数值与诊断。originalNear 是最近一帧是否接近，nearHits 是连续次数，originalEvidence 是实际结束依据。comparison 比较画面接近性，不能解释为实际高度一致。无有效参考图或未到视觉检查阶段不产生记录。
- 上一轮 119 项 pytest 文件清单新增 engine/automation/tests/test_route_anchor.py 和 engine/automation/tests/test_flight_shadow.py，135 项通过。24 条路线只读检查，104 个可读取引用去重 56 图，23 个 c11b 为优化器占位。起始图纵移 25 px，对照终图同图 verified 56/56，纵移 22 px unknown 56/56。合成偏移不代表实机高度精度。
- 待实测新芽山谷·路线2（北东区）上升、下降及重复视角。离线筛选有 8 个时长至少 1.65 秒的候选动作，实际采样取决于运行条件。


## 2026-12-30 · XFeat、地图预测与悬停试验（本机测试，未发布）

- camera_motion 接入 D8 恒速卡尔曼观测，最多外推 0.2 秒，过期或换区重建。未替代实际坐标。flight_shadow 仅在原结果未知且 APTOOLS_XFEAT_MODEL 已设置时加载 XFeat ONNX，结果独立记录。模型独立存放 G:/codex/vision-v2-work/xfeat-src/，来源 https://github.com/verlab/accelerated_features/tree/e92685f57f8318b18725c5c8c0bd28c7fe188d9a ，随附 Apache-2.0 许可，未进入发布包。
- 上一轮 pytest 文件列表增加 test_vision_recovery.py、test_hover_trial.py 共 152 通过。96 张留出图合成偏移/旋转/遮挡，XFeat 正确 95，SIFT 96。非同文件对接受 0 和 6（不能直接算误报）。56 图双向合成试验不能代替实机。
- 独立 hover_trial 仅在测试脚本中启用，未接管跑图。新芽山谷前台上升 160 ms 用户确认未动，已将此类结果判为无可测响应，未继续发键。后续手动观测存在匹配不一致，尚需验证按键生效、真实升降和回位。禁止据此声称实机完成。
- 发布检查发现 git ls-files 尚未包含新增视觉模块和 27 个新 Boss 预设，旧版 24 个 hud 文件仍在索引但工作区缺失，旧路线仍在索引。未改暂存区、版本或分发包。


## 2026-12-30 新芽山谷路线 6 丢定位恢复

- 1798611778008-2 刷闪第 146 点 terrain_unmatched 持续 11.687 秒，重新定位失败后传回起点。LocatorService 在精细匹配失败、上次定位仍新鲜时尝试同区局部底图，连续两帧强匹配且位置一致才接管。隐藏、迷雾、传送等待时不接管。
- 用日志坐标模拟近期精细定位，关闭全图搜索，回放 14:23:41、14:27:33、14:29:08 的压缩截图，第二帧分别得到 0.944、0.903、0.839。离线测试 154 通过，test_boss_r1_scene.py 中 15 项飞行动作测试失败。待开发版实跑第 25、146 点及整圈，未打包。


## 2026-12-30 刷闪清怪丢锁停攻

- 主战斗、途中遇怪和备用连招只在当前帧确认锁定时发起攻击。血条、十字特效、历史锁定不再单独触发连招，保留重新锁定和清场判断。已发出的长按仍按原时长结束。
- 刷闪、首位角色和路线等 63 项测试通过，模拟十字、血条、上缘标记、正常锁定和缺帧 6 项检查通过。待蝙蝠实测丢锁与重锁续攻，未打包。


## 2026-12-30 新芽山谷路线 6 第 52 点前反复切锁

- 日志 1798614514230-1 第 4、5 段（从 0 起算）连续 8 次靠近后重按中键，均未确认。改为靠近后看新帧，不再盲按第二次。战斗十字需与带徽标野怪血条位置匹配，保留开战复核和闪光检查。
- 64 项测试通过，两个 Python 文件已同步 Test-1230。待重启刷闪任务实测第 52 点附近锁定、出招与丢锁停攻。无当时锁定画面，实际标记形态待确认。


## 2026-12-30 刷闪战后定位与误绕行

- 1798614888070-2 清怪结束后 terrain_unmatched 持续 5.417 秒，重定位超时触发回起点，并非卡住判定。重置后用上次位置限定搜索范围，连续两帧底图匹配才采信。战后侧绕需要连续前进 1.6 秒且位移不足 5 画布单位。保留真正失联时的超时传送。
- 15:15:26 压缩回放以最后日志位置模拟战后搜索，关闭全图查找第二帧 0.888，移动、转向、阻挡模拟通过。首次 96 通过 1 失败，补齐缺失前进键状态处理后复测 29 项通过。已同步 Test-1230，待实跑新芽山谷路线 6。


## 2026-12-30 弗利斯随机宝箱与奇波蛋到点补走

- 弗利斯宝箱分区、整合与每日路线，以及奇波蛋采集路线和智能捡蛋，到点缺 F 时用 10 个 0.15 秒短步绕一圈，每步间重新检查。只认当前 F 图标，智能捡蛋仍要求两帧蛋名和奖励确认。未改路线数据。
- 开发版回归 43 项通过，Test-1230 在其原有脚本基础上单独适配，模拟 13 项通过。备份在 G:/codex/vision-v2-work/pickup-orbit-backup。未实机验证移动半径、斜坡及提示识别，未打包。


## 2026-12-30 弗利斯宝箱误报与优先螺旋脱困

- 日志 1798639914551-6 记录第 0 步检测到交互，按键一次即误报开箱。宝箱改为复核 F 字形和两帧位置，绕行逐步显示，未见奖励证据只报未确认。无原始误判帧，需实机验证不同分辨率的漏检与误检。
- 路线步行与骑乘卡顿优先尝试螺旋脱困，飞行有余量时先螺旋再回撤。智能捡蛋首轮受阻改为短弧上升。落地后重新计时找位置，无分段信标时优先重试路线起点。保留重试上限和失败回退。
- 开发版 90 项通过，补充落地处理与步数提示后复测 28 项通过。Test-1230 原脚本单独适配，17 项检查通过。备份 G:/codex/vision-v2-work/recovery-2215。未实跑或发布。


## 2026-12-30 脱困先左移、再右移

- 自动路线、飞行与智能捡蛋同一目标遇阻先向左短移，重试当前目标，仍受阻再向右，之后才尝试螺旋上升。未修改找 F 绕行或路线数据。同步 Test-1230。
- 先跑 100 项，96 通过，3 项旧顺序断言已更新并在 20 项针对性复测中通过。探索路线分段测试仍有 9 段与预期 8 段不符。测试版地面和飞行按键模拟通过，待实机检查侧移距离和地形适应性。

