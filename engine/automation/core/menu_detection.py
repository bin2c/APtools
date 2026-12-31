"""Positive evidence for the ESC menu and blocking sub-menus, shared by map recovery and combat."""
import re


_ESC_STRONG_LABELS = {"退出游戏", "退出登录", "返回登录", "系统设置"}
_ESC_GRID_LABELS = {"编队", "背包", "角色", "设置", "图鉴", "邮件", "公告", "拍照"}
_SUBMENU_TITLE_LABELS = {
    "角色", "背包", "奇波", "奇波图鉴", "图鉴", "编队", "队伍配置", "活动",
    "观测", "观测详情", "历史记录", "委托", "任务", "纪行", "商城", "商店",
    "邮件", "公告", "设置", "系统设置", "好友", "成就", "教程", "大世界",
    "世界地图", "家园", "家园中枢", "劳作管理", "星原图鉴", "星彩",
}
_SUBMENU_CLOSE_HINTS = {"ESC", "返回", "关闭", "退出"}


def _extract_labels(result) -> set[str]:
    lines = result.get("lines") if isinstance(result, dict) else getattr(result, "lines", result)
    return {
        re.sub(r"\s+", "", str(line.get("text", "")))
        for line in (lines or [])
        if float(line.get("score", 1.0)) >= 0.55 and str(line.get("text", "")).strip()
    }


def is_escape_menu(result) -> bool:
    labels = _extract_labels(result)
    return bool(labels & _ESC_STRONG_LABELS) or len(labels & _ESC_GRID_LABELS) >= 3


def is_blocking_submenu(result) -> bool:
    """Return True when positive OCR evidence confirms a full-screen game sub-menu/overlay.

    Never matches normal overworld gameplay (which does not display corner ESC/返回 + menu headers).
    """
    if is_escape_menu(result):
        return True
    lines = result.get("lines") if isinstance(result, dict) else getattr(result, "lines", result)
    if not lines:
        return False
    labels = _extract_labels(result)
    if not labels:
        return False
    # Check top bar / corner back-button or menu headers (when coordinates are available)
    top_hits = 0
    has_close_hint = False
    for line in lines:
        if float(line.get("score", 1.0)) < 0.55:
            continue
        compact = re.sub(r"\s+", "", str(line.get("text", "")))
        if not compact:
            continue
        upper = compact.upper()
        y = line.get("y")
        in_top = (y is None) or (float(y) <= 0.16)
        in_corner = (y is None) or (float(y) <= 0.16 or float(y) >= 0.86)
        if in_corner and (upper in _SUBMENU_CLOSE_HINTS or any(h in upper for h in ("ESC返回", "按ESC", "返回上级"))):
            has_close_hint = True
        if in_top and (compact in _SUBMENU_TITLE_LABELS or any(t in compact for t in ("历史记录", "观测详情", "世界地图", "队伍配置", "系统设置", "奇波图鉴", "家园中枢"))):
            top_hits += 1
    if top_hits >= 1 and has_close_hint:
        return True
    if top_hits >= 2:
        return True
    # World Map / Gacha / Bag / Character strong unambiguous headers
    if any(any(k in lbl for k in ("历史记录", "观测详情", "世界地图", "队伍配置", "奇波图鉴", "家园中枢")) for lbl in labels):
        return True
    return False

