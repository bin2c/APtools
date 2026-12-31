"""One pass across regions. Only confirmed landings with fresh frames count."""
import json
from pathlib import Path
from types import SimpleNamespace

from ..core.boss_io import wait_for_focus
from ..core.star_markers import prepare_star_payload
from ..core.survey_plan import Coverage, REGIONS


class SurveyTask:
    task_id = "survey"

    def __init__(self, transport, hub, backend, session, star, clock, log, bridge, db, notify):
        if not all((transport, session, star, db)):
            raise RuntimeError("全图探测需要实时传送、星彩识别及本地数据库")
        if not star.ready:
            raise RuntimeError("星彩模板不可用，请检查测试包的 engine/markers")
        self.transport, self.hub, self.backend, self.session = transport, hub, backend, session
        self.star, self.clock, self.log, self.bridge = star, clock, log, bridge
        self.db, self.notify = db, notify
        self.progress = {"surveyCenters": {}}
        self.hfsm = self
        self.hits = 0

    def stack(self):
        return ["running"]

    def publish(self, message, level="info"):
        self.progress["surveyMessage"] = message
        self.log(level, message)
        if self.bridge:
            self.bridge.send_status("running", task="survey", **self.progress)

    def guard(self):
        if self.stop.is_set() or self.session.cancelled:
            raise InterruptedError()
        paused = wait_for_focus(self.backend, stop_event=self.stop, session=self.session)
        if self.stop.is_set() or self.session.cancelled:
            raise InterruptedError()
        self.session.touch()
        self.deadline += paused
        if self.clock() >= self.deadline:
            raise InterruptedError("已达限时")
        return paused

    def scan(self, pose, key):
        self.star.reset()
        last = self.hub.latest()
        seq = last.seq if last else -1
        start = self.clock()
        until = start + 8
        count = 0
        best = None
        previous = None
        while self.clock() < until:
            pause = self.guard()
            until += pause
            start += pause
            frame = self.hub.wait_next(seq, timeout=.25)
            if frame is None or frame.seq <= seq:
                continue
            seq = frame.seq
            if frame.ts < start + .6 or self.clock() - frame.ts > 1 or frame.image[::16, ::16].std() < 3:
                continue
            sample = frame.image[::16, ::16].tobytes()
            if sample == previous:
                continue
            previous = sample
            det = self.star.scan(frame.image, ts=self.clock(), seq=seq, frame_ts=frame.ts, pose=pose)
            count += 1
            if det.triggered:
                peaks = list(det.peaks or [(det.score, det.full_x, det.full_y)])
                if not best or len(peaks) > len(best[0]):
                    best = peaks, frame
            if count >= 6 and frame.ts >= start + 2.5:
                break
        else:
            raise RuntimeError("落地后未取得足够的新画面")
        self.guard()
        if best:
            peaks, frame = best
            for slot, (score,x,y) in enumerate(peaks, 1):
                rid = f"survey:{key}" if slot == 1 else f"shiny:{slot}:survey:{key}"
                payload = prepare_star_payload(
                    dict(score=float(score), x=int(x), y=int(y), screenCount=len(peaks), frameSeq=frame.seq),
                    pose=pose, route_id=rid, route_name="千米探测 · 发现时角色位置",
                    db_path=self.db, frame=frame.image)
                if payload.get("duplicate"):
                    continue
                if not payload.get("surveySaved"):
                    self.log("warn", "星彩未写入，请检查自动记录开关和数据库")
                    continue
                self.hits += 1
                self.notify(payload)

    def run(self, *, stop_event, timeout_sec=None, max_rounds=None):
        self.stop = stop_event
        started = self.clock()
        self.deadline = started + (timeout_sec or float("inf"))
        plans = {r: Coverage(r) for r in REGIONS}
        report = Path(self.db).parent / "automation_logs" / "survey-latest.json"
        report.parent.mkdir(exist_ok=True, parents=True)
        status = "finished"
        ticks = 0
        try:
            for r, c in plans.items():
                self.progress[r] = c.summary()
                self.log("info", f"{c.name} 计划 " + " → ".join(c.plan()))
            for r, c in plans.items():
                while (route := c.plan()):
                    self.guard()
                    key = route[0]
                    del c.options[key]
                    ticks += 1
                    self.publish(f"第 {ticks} 站 · {c.name} {key} · 本图预计还需 {len(route)} 站 · 新增 {self.hits} 条")
                    visit = {"id":key}
                    c.visits.append(visit)
                    try:
                        outcome = self.transport.teleport(r, choice=key, default_id=key)
                        self.guard()
                        data = outcome.beacon or {}
                        if not outcome.ok or "actualX" not in data or "actualY" not in data:
                            raise RuntimeError(f"{outcome.reason}，无法确认落点")
                        pos = data["actualX"], data["actualY"]
                        mask = c.mask(pos)
                        self.scan((r,*pos), key)
                        c.seen |= mask
                        self.progress["surveyCenters"].setdefault(r, []).append([*pos, 1000 / c.scale])
                        visit["actual"] = pos
                        self.progress[r] = c.summary()
                        self.publish(f"{c.name} {key} 已探测 · {c.summary()} · 新增 {self.hits} 条")
                    except InterruptedError:
                        raise
                    except Exception as exc:
                        visit["error"] = str(exc)
                        self.publish(f"{key} 未计入覆盖，重算路线 · {exc}", "warn")
                    finally:
                        self.session.release_all("survey_station")
                if c.target & ~c.seen:
                    status = "partial"
                    self.progress[r] += " · 有漏扫"
        except InterruptedError:
            status = "stopped"
        finally:
            self.session.release_all("survey_end")
            report.write_text(json.dumps({r:c.report() for r,c in plans.items()}, ensure_ascii=False), encoding="utf8")
        label = {"finished":"可达网格已扫完", "partial":"有可达区域漏扫", "stopped":"已停止"}[status]
        self.publish(f"{label} · 新增 {self.hits} 条星彩记录 · 未覆盖网格见 {report}",
                     "info" if status == "finished" else "warn")
        return SimpleNamespace(status=status, task_id=self.task_id, ticks=ticks, rounds_completed=int(status=="finished"),
                               elapsed_sec=self.clock()-started, detail=dict(self.progress))
