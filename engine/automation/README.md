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
