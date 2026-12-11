"""Run the Azur Promilia Kibo challenge, with checks between inputs."""

import argparse
import json
from math import cos, sin, tau
from pathlib import Path
import sys
import time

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


class Playbook:
    def __init__(self, path):
        self.data = json.loads(path.read_text(encoding="utf-8-sig"))
        self.size = tuple(self.data["size"])
        if len(self.size) != 2 or any(type(n) is not int or n <= 0 for n in self.size):
            raise ValueError("size 必须为两个正整数")
        self.anchors = {}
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
        if points is not None:
            pixels = current.load()
            return sum(min(pixels[x, y]) >= 160 for x, y in points) / len(points) >= 0.78
        delta = ImageChops.difference(current, template)
        return max(ImageStat.Stat(delta).mean) <= tolerance


SKILL_RING = [tuple((round(2192 + radius * cos(tau * angle / 72)),
                     round(1318 + radius * sin(tau * angle / 72))) for radius in range(46, 54))
              for angle in range(72)]


class KiboGame:
    def __init__(self, desktop, book):
        self.desktop = desktop
        self.book = book
        self.batch = 0

    def wait(self, present, absent, timeout, message, *, before_input=False):
        deadline = time.monotonic() + timeout
        confirmed = 0
        frame = None
        while time.monotonic() < deadline:
            frame = self.desktop.capture()
            if (all(self.book.matches(frame, name) for name in present) and
                    all(not self.book.matches(frame, name) for name in absent)):
                confirmed += 1
                if confirmed >= 2:
                    return frame
            else:
                confirmed = 0
            self.desktop.pause(0.055)
        if before_input:
            missing = [name for name in present if frame is None or not self.book.matches(frame, name)]
            detail = "、".join(missing) if missing else "画面未稳定"
            raise BeforeInputTimeout(f"{message}（{detail}）")
        raise AfterInputTimeout(message)

    def perform(self, label, steps, *, before_cast=None):
        for number, step in enumerate(steps, start=1):
            description = step.get("label", f"第 {number} 步")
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
        elif self.book.matches(frame, "圜影遗响提示"):
            self.perform("完成入场", steps["enter"][1:])
        elif self.book.matches(frame, "战斗界面"):
            self.restart()
        else:
            return False
        return True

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
        raise RunStopped("请从汐变圜影 III 的入口、暂停菜单或遗响提示页测试")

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
