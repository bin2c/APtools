"""Run the Azur Promilia Kibo challenge, with checks between inputs."""

import argparse
import json
from math import cos, sin, tau
from pathlib import Path
import sys
import time

import cv2
import numpy as np
from PIL import Image, ImageChops, ImageStat

from loop import AfterInputTimeout, BeforeInputTimeout, RunStopped, run_challenge


def emblem_mask(image):
    red, green, blue = image.split()
    light = ImageChops.darker(ImageChops.darker(red, green), blue)
    return light.point(lambda value: 255 if value >= 190 else 0, "1")


PARTY_NUMBER_CENTERS = ((2480, 310), (2480, 424), (2480, 537))


def active_party_slot(frame):
    """Return the dimmed battle HUD number when the other two are clearly white."""
    numbers = []
    for slot, (x, y) in enumerate(PARTY_NUMBER_CENTERS, start=1):
        crop = frame.crop((x - 8, y - 10, x + 8, y + 10))
        levels = sorted(min(color) for color in crop.getdata())
        # Use several digit pixels to ignore individual highlights and compression artifacts.
        numbers.append((levels[-13], levels[len(levels) // 2], slot))
    (dimmed, backdrop, active), (white, _, _), _ = sorted(numbers)
    if 110 <= dimmed <= 199 and dimmed - backdrop >= 32 and white >= max(215, dimmed + 38):
        return active
    return None


def anchor_features(image):
    gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)
    # Smooth both images at the reference resolution to suppress resampling noise.
    return cv2.GaussianBlur(gray, (5, 5), 1.15)


def anchor_match(area, reference):
    """Local translation search with independent contrast and structure checks."""
    source = anchor_features(area)
    h, w = reference.shape
    if reference.std() < 5 or source.std() < 4:
        return False
    similarity = cv2.matchTemplate(source, reference, cv2.TM_CCOEFF_NORMED)
    _, peak, _, (x, y) = cv2.minMaxLoc(similarity)
    if peak < .88:
        return False
    patch = source[y:y+h, x:x+w]
    if not .48 <= patch.std()/reference.std() <= 1.8:
        return False
    # Background alone can dominate a rectangular button. Require matching strokes too.
    edges = [cv2.Laplacian(img, cv2.CV_32F, ksize=3)[2:-2,2:-2] for img in (reference, patch)]
    return float(cv2.matchTemplate(edges[0], edges[1], cv2.TM_CCORR_NORMED)[0,0]) >= .65


class Playbook:
    def __init__(self, path):
        self.data = json.loads(path.read_text(encoding="utf-8-sig"))
        self.size = tuple(self.data["size"])
        if len(self.size) != 2 or any(type(n) is not int or n <= 0 for n in self.size):
            raise ValueError("size 必须为两个正整数")
        self.anchors = {}
        self.features = {}
        for name, spec in self.data["anchors"].items():
            if "active_slot" in spec:
                slot = spec["active_slot"]
                if type(slot) is not int or not 1 <= slot <= len(PARTY_NUMBER_CENTERS) or self.size != (2560, 1440):
                    raise ValueError(f"战斗槽位 {name} 的编号或画面尺寸无效")
                self.anchors[name] = slot, None, None
                continue
            if spec.get("ring") in {"ready", "spent"}:
                self.anchors[name] = spec["ring"], None, None
                continue
            rectangle = tuple(spec["box"])
            x1, y1, x2, y2 = rectangle
            if not (0 <= x1 < x2 <= self.size[0] and 0 <= y1 < y2 <= self.size[1]):
                raise ValueError(f"图像模板 {name} 的范围无效")
            if Path(spec["image"]).name != spec["image"]:
                raise ValueError("图像模板要放在设置文件旁边")
            with Image.open(path.parent / spec["image"]) as image:
                template = image.convert("RGB")
            if template.size != (x2 - x1, y2 - y1):
                raise ValueError(f"图像模板 {name} 尺寸不对应")
            tolerance = spec.get("tolerance", 16)
            if not 1 <= tolerance <= 40:
                raise ValueError(f"图像模板 {name} 的容差无效")
            points = None
            if spec.get("glyph"):
                points = [(x, y) for x in range(template.width) for y in range(template.height)
                          if min(template.getpixel((x, y))) >= 210]
                if len(points) < 20:
                    raise ValueError(f"图像模板 {name} 缺少清晰文字")
            if spec.get("emblem"):
                template = emblem_mask(template)
                tolerance = template.histogram()[255]
                if tolerance < 20:
                    raise ValueError(f"图像模板 {name} 缺少清晰图案")
            self.anchors[name] = rectangle, (template, points), tolerance
            if template.mode != "1":
                self.features[name] = anchor_features(template)

    def validate_steps(self, label, steps):
        if not isinstance(steps, list) or not steps:
            raise ValueError(f"缺少『{label}』的实机校准步骤")
        for step in steps:
            if len(set(step) & {"key", "click"}) != 1:
                raise ValueError(f"『{label}』每步须设置一个按键或点击")
            if "key" in step:
                key = step["key"].upper()
                if key not in {"ESC", "SPACE", "ENTER", "TAB"} and (
                        len(key) != 1 or key not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"):
                    raise ValueError(f"『{label}』有不支持的按键 {key}")
                if not 0.04 <= step.get("hold", 0.08) <= 4:
                    raise ValueError(f"『{label}』按键时长须为 0.04–4 秒")
            if "click" in step:
                x, y = step["click"]
                if not (0 <= x < self.size[0] and 0 <= y < self.size[1]):
                    raise ValueError(f"『{label}』点击超出画面")
            if not step.get("before") or not (step.get("after") or step.get("gone")):
                raise ValueError(f"『{label}』每步须配置输入前后的画面检查")
            for names in (step.get("before", []), step.get("after", []), step.get("gone", [])):
                if not isinstance(names, list) or any(name not in self.anchors for name in names):
                    raise ValueError(f"『{label}』引用了未配置的图像模板")
            if not 0.2 <= step.get("timeout", 7) <= 60:
                raise ValueError(f"『{label}』等待时间须为 0.2–60 秒")
        return steps

    def validate_run(self):
        steps = self.data["steps"]
        for label in ("enter", "restart", "leave"):
            self.validate_steps(label, steps.get(label))
        target = self.data["target"]
        if type(target) is not int or not 1 <= target <= 100:
            raise ValueError("每只奇波的目标次数须为 1–100")
        if not 1 <= len(self.data["batches"]) <= 100:
            raise ValueError("须配置 1–100 批奇波")
        for number, batch in enumerate(self.data["batches"], start=1):
            if len(batch["cast"]) != 3:
                raise ValueError(f"第 {number} 批须给三个角色各配置一套施放步骤")
            for slot, sequence in enumerate(batch["cast"], start=1):
                self.validate_steps(f"第 {number} 批 {slot} 号角色施放", sequence)
                if not sequence[-1].get("after"):
                    raise ValueError(f"第 {number} 批 {slot} 号角色需要施放成功的正向画面反馈")
            if number > 1:
                self.validate_steps(f"第 {number} 批换装", batch.get("equip"))

    def matches(self, frame, name):
        region, ref, tolerance = self.anchors[name]
        if isinstance(region, int):
            return active_party_slot(frame) == region
        if ref is None:
            pixels = frame.load()
            bright, dark = 0, 0
            for points in SKILL_RING:
                colors = [pixels[x, y] for x, y in points]
                bright += any(min(color) > 182 and color[2] > 216 for color in colors)
                dark += any(max(color) < 100 for color in colors)
            return bright >= 60 if region == "ready" else bright <= 14 and dark >= 48

        template, points = ref
        current = frame.crop(region)
        if template.mode == "1":
            mask = emblem_mask(current)
            overlap = ImageChops.logical_and(mask, template).histogram()[255]
            return 2 * overlap >= 0.78 * (tolerance + mask.histogram()[255])
        x1, y1, x2, y2 = region
        return anchor_match(frame.crop((x1-5, y1-5, x2+5, y2+5)), self.features[name])


SKILL_RING = [tuple((round(2192 + radius * cos(tau * angle / 72)),
                     round(1318 + radius * sin(tau * angle / 72))) for radius in range(46, 54))
              for angle in range(72)]


class KiboGame:
    def __init__(self, desktop, book):
        self.desktop = desktop
        self.book = book
        self.batch = 0

    def _try_dismiss_daily_popup(self, pil_frame):
        """凌晨 4 点月卡/领奖弹窗遮挡技能刷取画面时自动点击关闭并续接等待。"""
        try:
            import numpy as np
            from automation.perception.popup_guard import dismiss_daily_popups
        except Exception:
            return 0.0

        def _to_bgr(img):
            if img is None:
                return None
            return np.asarray(img.convert("RGB"))[:, :, ::-1].copy()

        first = [_to_bgr(pil_frame)]
        w, h = pil_frame.size

        def _grab():
            if first[0] is not None:
                arr = first[0]
                first[0] = None
                return arr
            return _to_bgr(self.desktop.capture())

        res = dismiss_daily_popups(
            grab_frame=_grab,
            click_norm=lambda nx, ny: self.desktop.click(int(round(nx * w)), int(round(ny * h))),
            clock=time.monotonic,
            sleep=self.desktop.pause,
        )
        return res.elapsed_sec if res.dismissed else 0.0

    def wait(self, present, absent, timeout, message, *, before_input=False):
        started = time.monotonic()
        deadline = started + timeout
        confirmed = 0
        frame = None
        last_popup_check = started
        while time.monotonic() < deadline:
            frame = self.desktop.capture()
            if (all(self.book.matches(frame, name) for name in present) and
                    all(not self.book.matches(frame, name) for name in absent)):
                confirmed += 1
                if confirmed >= 2:
                    return frame
            else:
                confirmed = 0
                now = time.monotonic()
                if frame is not None and now - started >= 1.8 and now - last_popup_check >= 2.0:
                    last_popup_check = now
                    dt = self._try_dismiss_daily_popup(frame)
                    if dt > 0.0:
                        deadline += dt
                        continue
            self.desktop.pause(0.055)
        if before_input:
            missing = [name for name in present if frame is None or not self.book.matches(frame, name)]
            detail = "、".join(missing) if missing else "画面未稳定"
            raise BeforeInputTimeout(f"{message}（{detail}）")
        raise AfterInputTimeout(message)

    @staticmethod
    def _is_transition_blank(frame) -> bool:
        """Pure black/white loading transition screen."""
        small = frame.resize((160, 90)).convert("L")
        stat = ImageStat.Stat(small)
        mean = stat.mean[0]
        std = stat.stddev[0]
        return std < 8.0 or mean < 12.0 or mean > 246.0

    def _is_battle_hud(self, frame) -> bool:
        if self.book.matches(frame, "战斗界面"):
            return True
        # 兜底：若顶部暂停小图标略有色差，但 1/2/3 号位头像与奇波技能环已出现，也视为已在战斗内
        if active_party_slot(frame) in (1, 2, 3) and (
            self.book.matches(frame, "前往调查")
            or self.book.matches(frame, "击败敌人波次")
            or self.book.matches(frame, "奇波可施放")
            or self.book.matches(frame, "奇波已施放")
        ):
            return True
        return False

    def _is_entry_popup(self, frame) -> bool:
        """兼容所有关卡的入场词条弹窗（如 塑流圆影 III「星沙颂痕：破势」或 汐变圜影「圜影遗响」）。"""
        if self.book.matches(frame, "圜影遗响提示") and self.book.matches(frame, "遗响图标"):
            return True
        if self._is_transition_blank(frame):
            return False
        if self.book.matches(frame, "开始挑战") or self.book.matches(frame, "奇波候选栏"):
            return False
        if self.book.matches(frame, "日渡尘影") or self.book.matches(frame, "时序暂停"):
            return False
        if self._is_battle_hud(frame):
            return False
        # 弹窗画面特征：中间有词条横幅，底部居中有一行浅色「点击任意位置继续」提示，且无底部角色技能栏
        if active_party_slot(frame) in (1, 2, 3):
            return False
        center_stat = ImageStat.Stat(frame.crop((620, 420, 1940, 920)).convert("L"))
        return center_stat.stddev[0] >= 12.0

    def wait_for_entry(self, timeout, *, dismiss):
        """Confirm popup or HUD twice. Auto-dismiss any stage buff popup (e.g. 星沙颂痕 / 圜影遗响)."""
        effective_timeout = max(float(timeout), 16.0) if dismiss else max(float(timeout), 24.0)
        deadline = time.monotonic() + effective_timeout
        last = None
        stable = 0
        clicks = 0
        next_click = 0.0
        while time.monotonic() < deadline:
            frame = self.desktop.capture()
            match = lambda name: self.book.matches(frame, name)
            state = None
            if (match("奇波候选栏") or match("日渡尘影")) and match("开始挑战"):
                state = "ready"
            elif self._is_battle_hud(frame) and not (match("圜影遗响提示") and match("遗响图标")):
                state = "battle"
            elif self._is_entry_popup(frame):
                state = "popup"
            if state and state == last:
                stable += 1
            else:
                stable = 1 if state else 0
                last = state
            # 对通用弹窗多等几帧确认已加载稳定（非过场动画）再点关闭
            need_stable = 2 if state in ("battle", "ready") else (
                2 if (match("圜影遗响提示") and match("遗响图标")) else 4
            )
            if state and stable >= need_stable:
                if state == "battle" or (state == "popup" and not dismiss):
                    return
                if state == "ready" and dismiss:
                    raise AfterInputTimeout("已返回编队，未确认进入战斗，请检查队伍后继续")
                if state == "popup" and clicks < 8 and time.monotonic() >= next_click:
                    ys = (1383, 1280, 1350, 960, 1200, 1383, 1280, 1350)
                    self.desktop.click(1280, ys[clicks])
                    clicks += 1
                    next_click = time.monotonic() + 0.80
                    last = None
                    stable = 0
            self.desktop.pause(.10)
        raise AfterInputTimeout(f"入场画面未确认，关闭提示已尝试 {clicks} 次，未计入技能次数")

    def _walk_to_investigation(self, label, step):
        """Hold W to trigger the investigation point, with automatic follow-up nudges for slower characters."""
        probe = self.desktop.capture()
        if self._is_battle_hud(probe) and not self.book.matches(probe, "前往调查"):
            if (
                self.book.matches(probe, "击败敌人波次")
                or self.book.matches(probe, "奇波可施放")
                or self.book.matches(probe, "奇波已施放")
            ):
                return
        # Confirm we are in battle before moving (tolerate slight pause-icon variance via _is_battle_hud)
        ready_deadline = time.monotonic() + max(float(step.get("timeout", 5)), 7.0)
        while time.monotonic() < ready_deadline:
            frame = self.desktop.capture()
            if self._is_battle_hud(frame):
                if not self.book.matches(frame, "前往调查") and (
                    self.book.matches(frame, "击败敌人波次")
                    or self.book.matches(frame, "奇波可施放")
                    or self.book.matches(frame, "奇波已施放")
                ):
                    return
                if self.book.matches(frame, "前往调查"):
                    break
            self.desktop.pause(0.08)
        else:
            raise BeforeInputTimeout(f"{label} · 前往调查点：没有识别到战斗界面或前往调查提示")

        holds = (max(1.80, float(step.get("hold", 1.65))), 0.95, 0.95)
        for idx, hold_sec in enumerate(holds):
            self.desktop.key("W", hold_sec)
            settle_deadline = time.monotonic() + (2.4 if idx < len(holds) - 1 else 4.5)
            confirmed = 0
            while time.monotonic() < settle_deadline:
                frame = self.desktop.capture()
                in_battle = self._is_battle_hud(frame)
                prompt_gone = not self.book.matches(frame, "前往调查")
                wave_ready = (
                    self.book.matches(frame, "击败敌人波次")
                    or self.book.matches(frame, "奇波可施放")
                    or self.book.matches(frame, "奇波已施放")
                )
                if in_battle and prompt_gone and wave_ready:
                    confirmed += 1
                    if confirmed >= 2:
                        return
                else:
                    confirmed = 0
                self.desktop.pause(0.06)
        raise AfterInputTimeout(f"{label} · 前往调查点：未观察到预期反馈")

    def perform(self, label, steps, *, before_cast=None):
        for number, step in enumerate(steps, start=1):
            description = step.get("label", f"第 {number} 步")
            if description == "关闭入场提示":
                self.wait_for_entry(step.get("timeout", 7), dismiss=True)
                continue
            if description == "前往调查点":
                self._walk_to_investigation(label, step)
                continue
            frame = self.wait(step["before"], [], step.get("timeout", 7),
                              f"{label} · {description}：没有识别到操作前画面", before_input=True)
            after = step.get("after", [])
            gone = step.get("gone", [])
            already_confirmed = (all(self.book.matches(frame, name) for name in after) and
                                 all(not self.book.matches(frame, name) for name in gone))
            if already_confirmed:
                if step.get("skip_if_already"):
                    continue
                raise RunStopped(f"{label} · {description}：输入前已满足完成条件，无法确认状态变化")
            if "click" in step:
                self.desktop.click(*step["click"])
            else:
                if step["key"].upper() == "Q" and before_cast is not None:
                    before_cast()
                self.desktop.key(step["key"].upper(), step.get("hold", 0.08))
            if after == ["圜影遗响提示", "遗响图标"]:
                self.wait_for_entry(step.get("timeout", 24), dismiss=False)
                continue
            self.wait(after, gone, step.get("timeout", 7),
                      f"{label} · {description}：未观察到预期反馈")

    def enter(self):
        self.perform("开始挑战", self.book.data["steps"]["enter"])

    def enter_prepared(self):
        self.perform("开始挑战", self.book.data["steps"]["enter_prepared"])

    def start_in_chamber(self, frame):
        steps = self.book.data["steps"]
        if self.book.matches(frame, "时序暂停"):
            self.perform("从暂停菜单重开", steps["restart"][1:])
        elif self.book.matches(frame, "圜影遗响提示") or self._is_entry_popup(frame):
            self.wait_for_entry(16, dismiss=True)
            self.perform("完成入场", steps["enter"][2:])
        elif self._is_battle_hud(frame):
            if self.book.matches(frame, "前往调查"):
                self._walk_to_investigation("恢复入场", steps["enter"][-1])
            else:
                self.restart()
        else:
            return False
        return True

    def in_chamber(self, frame) -> bool:
        return bool(
            self.book.matches(frame, "时序暂停")
            or self.book.matches(frame, "圜影遗响提示")
            or self._is_battle_hud(frame)
            or self._is_entry_popup(frame)
        )

    def enter_trial(self):
        frame = self.desktop.capture()
        if self.start_in_chamber(frame):
            return
        if self.book.matches(frame, "奇波候选栏"):
            self.enter_prepared()
        else:
            self.enter()

    def recover_cast(self):
        if not self.start_in_chamber(self.desktop.capture()):
            raise RunStopped("施放中断后未识别到可重开的关卡画面")

    def probe_input(self):
        frame = self.desktop.capture()
        steps = self.book.data["steps"]
        candidates = (self.book.data["probe"], steps["enter"][1:2], steps["restart"][1:2])
        for sequence in candidates:
            if all(self.book.matches(frame, name) for name in sequence[0]["before"]):
                self.perform("普通输入测试", self.book.validate_steps("普通输入测试", sequence))
                return
        raise RunStopped("请从塑流圆影 III 的入口、暂停菜单或遗响提示页测试")

    def cast(self, slot, *, before_cast=None):
        self.perform(f"{slot + 1} 号角色施放", self.book.data["batches"][self.batch]["cast"][slot],
                     before_cast=before_cast)

    def confirm_cast(self, slot):
        step = self.book.data["batches"][self.batch]["cast"][slot][-1]
        role = ("角色一", "角色二", "角色三")[slot]
        present = list(dict.fromkeys([*step["after"], role])) if role in step["before"] else step["after"]
        self.wait(present, step.get("gone", []), 2, "无法核对中断前的施放")

    def restart(self):
        self.perform("重新挑战", self.book.data["steps"]["restart"])

    def leave(self):
        self.perform("暂停挑战", self.book.data["steps"]["leave"])

    def equip(self, batch):
        self.perform("换下一批奇波", self.book.data["batches"][batch]["equip"])
        self.batch = batch


def main():
    parser = argparse.ArgumentParser(description="《蓝色星原：旅谣》日渡尘影奇波循环")
    parser.add_argument("--profile", type=Path, default=Path(__file__).with_name("日渡尘影.json"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="检查配置文件")
    mode.add_argument("--probe", action="store_true", help="测试一次『开始挑战』输入")
    mode.add_argument("--run", action="store_true", help="执行已校准的循环")
    args = parser.parse_args()
    book = Playbook(args.profile)
    if args.check or args.run:
        book.validate_run()
        if args.check:
            print("配置检查通过")
            return

    from windows_game import Desktop, USER

    USER.SetProcessDpiAwarenessContext(-4)
    print("5 秒后开始，请切回游戏。按 F12 或切走窗口停止。", flush=True)
    time.sleep(5)
    game = KiboGame(Desktop(book.size), book)
    if args.probe:
        game.probe_input()
        print("游戏收到点击，画面已切换。")
        return

    def report(progress, status):
        counts = "/".join(map(str, progress.counts))
        print(f"第 {progress.batch + 1} 批 | 三个角色累计 {counts} | {status}", flush=True)

    run_challenge(game, len(book.data["batches"]), book.data.get("target", 25), report)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RunStopped, ValueError, KeyError, TypeError) as error:
        print(f"停止：{error}", file=sys.stderr)
        sys.exit(1)
