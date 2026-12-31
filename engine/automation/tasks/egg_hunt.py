"""Live egg patrol. Measure movement and verify touchdown through the game HUD."""
import math
from collections import deque
from statistics import median
import sqlite3
from contextlib import closing
from types import SimpleNamespace

from ..core.contracts import map_transform
from ..core.egg_planner import EggPlan, load_nodes, read_day
from ..core.ground_approach import steer_to_interact
from ..core.route_calibrate import load_egg_node_calibrations, save_egg_node_calibration
from ..core.star_markers import _active_uid, game_day_for
from ..perception.heading import camera_from_frame
from ..perception.nav_vision import InteractDetector
from .survey import SurveyTask
from .pickup_loop import PICKUP_SPIRAL, PICKUP_STEPS, STEP_HOLD, STEP_SETTLE


class UncertainReward(RuntimeError):
    pass


def direction(bearing, camera):
    return ("W","WD","D","SD","S","SA","A","WA")[round((bearing-camera)/45) % 8]


def _is_egg_prompt(name: str | None) -> bool:
    if not name:
        return False
    raw = str(name)
    clean = raw.strip().strip("?？!！·。.@ ")
    if not clean or "宝箱" in clean or any(kw in clean for kw in ("对话", "传送", "采集", "查看", "烹饪", "孵化")):
        return False
    if clean in {"神秘的蛋", "奇波蛋", "拾取奇波蛋"}:
        return True
    if any(kw in clean for kw in ("神秘的蛋", "奇波蛋", "神秘的", "神密的", "秘的蛋")):
        return True
    if ("?" in raw or "？" in raw) and ("的" in clean or "神秘" in clean or "奇波" in clean):
        return True
    return clean.endswith("的蛋") or clean.endswith("奇波蛋")


class EggHunt:
    task_id = "eggs"
    stack = SurveyTask.stack
    guard = SurveyTask.guard

    def __init__(self, transport, hub, backend, session, locator, mount, ocr, egg, hook,
                 clock, log, bridge, db, options):
        if not all((transport, locator, session, db, ocr)) or not ocr.available:
            raise RuntimeError("智能捡蛋需要实时传送、地图定位、数据库和 OCR")
        self.transport, self.hub, self.backend, self.session = transport, hub, backend, session
        self.locator, self.mount, self.ocr, self.egg = locator, mount, ocr, egg
        self.hook, self.clock, self.log, self.bridge, self.db = hook, clock, log, bridge, db
        self.detector = InteractDetector()
        self.hfsm = self
        self.progress = {}
        self.seq, self.sample = -1, None
        self.h = None
        self.samples = deque(maxlen=7)
        self.min_step_m = 0.0
        self.day = game_day_for()
        with closing(sqlite3.connect(db)) as conn:
            self.uid = _active_uid(conn)
            if options.get("uid",self.uid) != self.uid or options.get("day",self.day) != self.day:
                raise RuntimeError("游戏日或账号已变更，请重新启动智能捡蛋")
            conn.execute("""CREATE TABLE IF NOT EXISTS egg_visits(
                uid TEXT, game_day TEXT, node TEXT, outcome TEXT,
                PRIMARY KEY(uid,game_day,node))""")
            self.visits = dict(conn.execute("SELECT node,outcome FROM egg_visits WHERE uid=? AND game_day=?",
                                            (self.uid,self.day)))
        from ..core.star_markers import _star_auto_record_enabled
        with closing(sqlite3.connect(db)) as conn:
            if not _star_auto_record_enabled(conn):
                self.log("warn","地图自动记录已关闭，捡蛋进度仅保存在本任务中")
        self.manual = set(options.get("picked",[]))
        self.nodes = {n["id"]: dict(n) for n in load_nodes()}
        for nid, cal in load_egg_node_calibrations(db).items():
            if nid in self.nodes:
                self.nodes[nid]["x"] = cal["x"]
                self.nodes[nid]["z"] = cal["z"]
        selected_raw = options.get("selectedNodes")
        regions_raw = options.get("regions")
        self.selected_regions = {str(r).strip().lower() for r in regions_raw if str(r).strip()} if isinstance(regions_raw, list) and regions_raw else None
        if isinstance(selected_raw, list) and len(selected_raw) > 0:
            wanted = {str(nid) for nid in selected_raw}
            self.excluded = {nid for nid in self.nodes if nid not in wanted}
        elif self.selected_regions is not None:
            self.excluded = {nid for nid, n in self.nodes.items() if str(n.get("region", "")).lower() not in self.selected_regions}
        else:
            self.excluded = set()
        self.mount_policy = str(options.get("mountPolicy") or "current").strip().lower()
        if self.mount_policy not in ("auto_wheel", "slot", "current"):
            self.mount_policy = "current"
        self.mount_wheel_slot = str(options.get("mountWheelSlot") or "up").strip().lower()
        self._last_camera: tuple[float, float] | None = None
        init_spd = options.get("initialSpeed")
        plan_opts = {}
        if isinstance(init_spd, (int, float)) and 1.0 <= float(init_spd) <= 50.0:
            plan_opts = {"horizontal": round(float(init_spd), 1), "teleport": 15}
        self.skip_silent_tracks = bool(options.get("skipSilentTracks", True))
        self.flyover_scan = bool(options.get("flyoverScan", True))
        self.map_only = bool(options.get("mapOnly", False))
        initial_marks, silent_tracks = read_day(
            self.db,
            uid=self.uid,
            day=self.day,
            picked=self.manual,
            include_silent_tracks=self.skip_silent_tracks,
        )
        self.plan = EggPlan(
            list(self.nodes.values()),
            initial_marks,
            tracks=silent_tracks if self.skip_silent_tracks else None,
            **plan_opts,
        )
        self.plan.covered.update(k for k,v in self.visits.items() if v=="empty")
        self.plan.picked.update(k for k,v in self.visits.items() if v=="picked")
        self.deferred = set()
        self.current_node_id = None
        self.current_region = None
        self.mount_status = ""
        self.active_wheel_slot = None

    def check_day(self):
        with closing(sqlite3.connect(self.db)) as conn:
            if game_day_for()!=self.day or _active_uid(conn)!=self.uid:
                raise InterruptedError("账号或游戏日已切换")

    def marks(self):
        return read_day(self.db, uid=self.uid,day=self.day,picked=self.manual)[0]

    def publish(self, text, level="info"):
        selected_count = max(0, len(self.nodes) - len(self.excluded))
        self.progress.update(
            eggMessage=text,
            eggPicked=len(self.plan.picked),
            eggDeferred=len(self.deferred),
            eggTotalSelected=selected_count,
            eggCurrentNode=self.current_node_id,
            eggCurrentRegion=self.current_region,
            eggPickedIds=sorted(self.plan.picked),
            eggDeferredIds=sorted(self.deferred),
            eggEmptyIds=sorted(self.plan.empty | self.plan.covered),
            eggMountPolicy=self.mount_policy,
            eggMountStatus=self.mount_status,
            eggMountSlot=self.active_wheel_slot,
        )
        self.log(level,text)
        if self.bridge:
            self.bridge.send_status("running",task="eggs",**self.progress)

    def frame(self, after=0, *, allow_static=False):
        end = self.clock()+5
        while self.clock()<end:
            paused = self.guard()
            end += paused
            after += paused
            f = self.hub.wait_next(self.seq,timeout=.2)
            if f is None or f.seq<=self.seq:
                continue
            self.seq = f.seq
            if f.ts<after or self.clock()-f.ts>.65:
                continue
            thumb = f.image[::16,::16]
            if not allow_static and (thumb.std()<3 or thumb.tobytes()==self.sample):
                continue
            self.sample = thumb.tobytes()
            return f
        raise RuntimeError("画面冻结或过期")

    def pose(self, after=0, steering=False):
        for _ in range(45):
            f = self.frame(after)
            fix = self.locator.locate(f.image,ts=f.ts)
            if not fix or fix.region!=self.region or fix.confidence<.3 or abs(fix.ts-f.ts)>.4:
                continue
            if self.clock() >= getattr(self,"next_account_check",0):
                self.check_day()
                self.next_account_check = self.clock()+2
            self.hook(None,frame=f)
            camera,quality,_ = camera_from_frame(f,self.locator) if steering else (None,0,None)
            if steering:
                if camera is not None and quality>=.25:
                    self._last_camera = (float(camera), float(f.ts))
                elif self._last_camera is not None and (float(f.ts) - self._last_camera[1]) <= 5.0:
                    camera = self._last_camera[0]
                else:
                    continue
            if not self.guard() and self.clock()-f.ts<.8:
                return f,self.tf.canvas_to_world(fix.x,fix.y),camera
        raise RuntimeError("位置或镜头方向不可靠")

    def _flight_state(self, image):
        snap = self.mount.vision.detect(image)
        if snap.state != "unknown":
            return snap.state
        r = getattr(self.mount.vision, "last_ratios", None) or {}
        if (0.30 < r.get("fly", 0) <= 0.45 and 0.15 < r.get("exit", 0) <= 0.40
                and r.get("walk", 1) < 0.015 and r.get("gmount", 0) >= 0.015):
            return "fly"
        return snap.state

    def pulse(self, keys, duration):
        if self.guard():
            raise RuntimeError("恢复焦点后重新定位")
        try:
            for key in keys:
                self.backend.key_down(key)
            until = self.clock()+duration
            while self.clock()<until:
                if self.stop.wait(max(0,min(.06,until-self.clock()))):
                    raise InterruptedError()
                if self.guard():
                    raise RuntimeError("失焦，重新校准航段")
        finally:
            for key in reversed(keys):
                self.backend.key_up(key)

    def observe_speed(self, distance, duration):
        # Effective speed includes mount acceleration and braking, recalibrated every flight.
        rate = distance/duration
        if distance<.5 or not 1<=rate<=50:
            return
        self.samples.append(rate)
        if self.h is None:
            self.log("info",f"当前飞行坐骑实测平移 {rate:.1f} 米/秒，飞行中持续校正")
        self.h = median(self.samples)
        self.progress["eggSpeed"] = round(self.h,1)

    def _dismount_to_walk(self, from_fly: bool = False):
        try:
            return self.mount.ensure_mode("walk", from_fly=from_fly)
        except TypeError:
            return self.mount.ensure_mode("walk")

    def descend(self, target):
        grounded = pulses = 0
        # Wait for fast-mount horizontal momentum to bleed off before descending so we drop vertically.
        base_settle = 0.55 if (self.h and self.h >= 15.0) else 0.35
        if self.stop.wait(base_settle):
            raise InterruptedError()
        after = self.clock()
        if self.h and self.h >= 14.0:
            prev_p = None
            for _ in range(4):
                _, cur_p, _ = self.pose(after)
                if prev_p is not None and math.dist(cur_p, prev_p) <= 0.45:
                    break
                prev_p = cur_p
                if self.stop.wait(0.14):
                    raise InterruptedError()
                after = self.clock()
        for _ in range(36):
            f,pos,_ = self.pose(after)
            if math.dist(pos,target)>16.0:
                raise RuntimeError("下降时偏离窝口")
            state = self._flight_state(f.image)
            if state=="walk":
                return "walk"
            if state=="mount":
                grounded += 1
                if grounded>=2:
                    return "mount"
                after = self.clock()+.12
                continue
            grounded = 0
            # High-altitude bright sky/mist can make mount HUD return "unknown" while still flying;
            # keep descending cleanly instead of aborting and teleporting away.
            if pulses>=6:
                # Pure flying mounts keep showing the Space/Ctrl flight HUD (`state == "fly"`)
                # even after touching ground; stop bounded descent and dismount via `T` (`from_fly=True`).
                self.log("info", f"已完成降落（{pulses} 次下降，坐骑保持飞行态），准备按 T 下坐骑")
                return "fly"
            self.pulse([self.mount.descend_key],.48)
            pulses += 1
            after = self.clock()+.08
        return "fly"

    def _overhead_radar_sweep(self, node, *, samples=3):
        """Hold altitude briefly overhead so EggMarker + hook scan fresh frames and
        project any nearby minimap egg icon onto the map before deciding to descend."""
        after = self.clock()
        for idx in range(samples):
            try:
                self.pose(after, steering=False)
            except Exception:
                break
            if idx + 1 < samples:
                if self.stop.wait(0.18):
                    raise InterruptedError()
                after = self.clock()

    def _has_associated_egg(self, node_id: str) -> tuple[bool, str]:
        """Check whether live map markers currently associate an egg icon with `node_id`."""
        state = self.plan.update(
            current=node_id,
            marks=self.marks(),
            deferred=self.deferred | self.excluded,
        )
        act = state["actions"].get(node_id, "search")
        if act in ("pickup", "verify"):
            return True, act
        return False, act

    def fly(self, node, transit, *, attempt=1, pass_radius=None):
        self.guard()
        def _try_fly():
            if self.mount_policy == "slot" and hasattr(self.mount, "ensure_flying_mount"):
                return self.mount.ensure_flying_mount(policy="slot", preferred_slot=self.mount_wheel_slot)
            return self.mount.ensure_mode("fly")
        ready = _try_fly()
        if not ready.ok:
            # Underground / cave / tree-roof takeoff recovery: run out in all 4 directions
            # (back -> forward -> left -> right -> forward+hop) trying to clear the roof before deferring!
            for esc_keys, esc_dur, do_hop in (
                (("S",), 1.6, False),
                (("W",), 2.0, False),
                (("A",), 2.0, False),
                (("D",), 2.2, False),
                (("W", "D"), 2.4, True),
            ):
                reason_cur = str(getattr(ready, "reason", "") or "")
                if reason_cur.startswith(("emergency", "interrupted")):
                    break
                klabel = "+".join(esc_keys)
                self.log("info", f"当前位置疑似在洞穴/屋檐/地底无法起飞，往外跑出再试飞（方向 {klabel} {esc_dur:.1f}s）")
                if do_hop and hasattr(self.backend, "tap_key"):
                    try:
                        self.backend.tap_key("SPACE", hold=0.06)
                    except Exception:
                        pass
                self.pulse(list(esc_keys), esc_dur)
                if self.stop.wait(0.20):
                    raise InterruptedError()
                ready = _try_fly()
                if ready.ok:
                    break
        if not ready.ok:
            raise RuntimeError("当前坐骑未进入飞行状态，请确认已装备飞行坐骑")
        reason_str = str(getattr(ready, "reason", "") or "")
        if reason_str.startswith("wheel:"):
            slot = reason_str.split(":", 1)[1]
            if slot != self.active_wheel_slot:
                self.samples.clear()
                self.h = None
                self.min_step_m = 0.0
            self.active_wheel_slot = slot
            slot_cn = {"up":"上","right":"右","down":"下","left":"左","up_right":"右上","down_right":"右下","down_left":"左下","up_left":"左上"}.get(slot, slot)
            self.mount_status = f"已切换轮盘【{slot_cn}】飞行坐骑"
        elif not self.mount_status:
            self.mount_status = "飞行坐骑就绪"
        # Preserve learned mount speed & min-pulse glide across legs so fast mounts brake accurately
        # from the very start of every leg instead of flying blind at SHIFT speed!
        waypoints: list[tuple[float, float, float]] = []
        tx, tz, ty = float(node["x"]), float(node["z"]), float(node.get("y", 0.0))
        if attempt >= 2:
            # Reposition 5m laterally on a retry attempt for a fresh landing angle
            try:
                _, cur_pos, _ = self.pose(self.clock(), steering=False)
                dx, dz = tx - cur_pos[0], tz - cur_pos[1]
                dist_c = math.hypot(dx, dz)
                if dist_c < 0.8:
                    dx, dz, dist_c = 1.0, 0.0, 1.0
                # Rotate 90 deg on odd/even retries
                rx, rz = (-dz, dx) if attempt % 2 == 0 else (dz, -dx)
                waypoints.append((tx + rx * 5.0 / dist_c, tz + rz * 5.0 / dist_c, ty))
            except Exception:
                pass
        waypoints.append((tx, tz, ty))
        held: list[str] = []

        def release_held():
            while held:
                self.backend.key_up(held.pop())

        def set_held(want_keys):
            want = list(want_keys)
            for k in list(held):
                if k not in want:
                    self.backend.key_up(k)
                    held.remove(k)
            for k in want:
                if k not in held:
                    self.backend.key_down(k)
                    held.append(k)

        try:
            last_wp_idx = len(waypoints) - 1
            for wp_idx, (x,z,y) in enumerate(waypoints):
                is_final_wp = (wp_idx == last_wp_idx) and (not transit)
                best, stalled, lifts, relifts = math.inf, 0, 0, 0
                after, previous = self.clock(), None
                probe_origin, probe_time = None, 0.
                cruise_prev: tuple[tuple[float, float], float] | None = None
                unknown = walk_streak = 0
                # High-altitude takeoff clearance ("先飞高高再直飞目标"):
                # Climb solidly above trees, fences, and low ridges before cruising horizontally.
                f0, pos0, _ = self.pose(after, True)
                d0 = math.dist(pos0, (x, z))
                if wp_idx == 0 and d0 > 12.0 and hasattr(self.mount, "ascend_key"):
                    if d0 >= 140.0:
                        climb_s = 5.8
                    elif d0 >= 55.0:
                        climb_s = 4.5
                    else:
                        climb_s = 3.2
                    if (y - float(node.get("baseY", y))) > 5.0:
                        climb_s = min(6.6, climb_s + 0.8)
                    self.log("info", f"高空起飞拉升 {climb_s:.1f} 秒（距目标 {d0:.0f}m），先飞高高越过树冠屋顶再直飞")
                    self.pulse([self.mount.ascend_key], 0.08)
                    if self.stop.wait(0.14):
                        raise InterruptedError()
                    self.pulse([self.mount.ascend_key], climb_s)
                    after = self.clock() + 0.06
                elif wp_idx == 0 and attempt >= 2 and hasattr(self.mount, "ascend_key"):
                    self.log("info", f"蛋窝 {node['id']} 第 {attempt} 次换角重对准：拉升 2.0 秒")
                    self.pulse([self.mount.ascend_key], 2.0)
                    after = self.clock() + 0.06
                for _ in range(400):
                    f,pos,cam = self.pose(after,True)
                    state = self._flight_state(f.image)
                    if state == "mount":
                        # Brushed a slope/tree while flying -> lift back up instead of aborting!
                        release_held()
                        cruise_prev = None
                        if relifts < 5:
                            relifts += 1
                            self.pulse([self.mount.ascend_key], 0.60)
                            after = self.clock() + 0.10
                            continue
                        raise RuntimeError("飞行状态丢失（贴地无法拉升）")
                    if state == "walk":
                        release_held()
                        cruise_prev = None
                        walk_streak += 1
                        if walk_streak >= 6:
                            if relifts < 2 and self.mount.ensure_mode("fly").ok:
                                relifts += 1
                                walk_streak = 0
                                after = self.clock() + 0.10
                                continue
                            raise RuntimeError("飞行状态丢失")
                        continue
                    walk_streak = 0
                    # High-altitude bright sky/mist/clouds behind the bottom-right Space/Ctrl icon
                    # often make mount_vision return "unknown" while cruising at 10+ m/s.
                    # Never stall or abort flight on "unknown"; keep steering smoothly toward target!
                    unknown = 0
                    d = math.dist(pos,(x,z))
                    if previous:
                        origin,duration = previous
                        step_disp = math.dist(pos, origin)
                        if duration <= 0.065 and 0.4 <= step_disp <= 12.0:
                            self.min_step_m = step_disp if self.min_step_m <= 0 else (self.min_step_m * 0.6 + step_disp * 0.4)
                        if probe_origin is None:
                            probe_origin = origin
                        probe_time += duration
                        displacement = math.dist(pos,probe_origin)
                        if displacement>=1.2 or probe_time>=.65:
                            self.observe_speed(displacement,probe_time)
                            probe_origin,probe_time = None,0.
                        previous = None
                    elif held and cruise_prev is not None:
                        c_pos, c_ts = cruise_prev
                        c_dt = float(f.ts) - c_ts
                        c_disp = math.dist(pos, c_pos)
                        if c_dt >= 0.40 and c_disp >= 1.2:
                            self.observe_speed(c_disp, c_dt)
                            cruise_prev = (pos, float(f.ts))
                    # Velocity-adaptive aerial hover tolerance:
                    # slow mounts hover inside 1.4m; fast mounts (15-35 m/s) stop cleanly at 2.2-3.8m
                    # with zero ping-pong and hand the last 2-3m to slow precision on-foot approach!
                    spd = float(self.h or 0.0)
                    if transit and pass_radius is not None and wp_idx == last_wp_idx:
                        wp_tol = float(pass_radius)
                    elif is_final_wp:
                        wp_tol = min(3.8, max(1.4, spd * 0.14, self.min_step_m * 0.65))
                    else:
                        wp_tol = max(2.4, min(5.0, spd * 0.18))
                    if d <= wp_tol:
                        release_held()
                        break
                    if d>1000:
                        release_held()
                        raise RuntimeError("偏离航线")
                    if d<best-.55:
                        best,stalled = d,0
                    else:
                        stalled += 1
                        near_cap = max(4.2, wp_tol + 1.8)
                        if d <= near_cap and stalled >= 3:
                            # Already hovering right above/beside the nest; descend cleanly instead of ping-ponging.
                            release_held()
                            break
                        if stalled>=5:
                            release_held()
                            cruise_prev = None
                            if lifts>=10 or (d<5 and lifts>=5):
                                raise RuntimeError("未能接近目标")
                            if lifts == 0:
                                self.log("info", "飞行受阻，螺旋上升越障后继续接近蛋窝")
                                self.pulse(["S"], 0.20)
                                self.pulse([self.mount.ascend_key], 0.85)
                                for _ in range(3):
                                    self.pulse([self.mount.ascend_key, "A"], 0.18)
                                    if self.guard():
                                        raise RuntimeError("失焦，重新校准航段")
                                    if hasattr(self.backend, "move_rel"):
                                        self.backend.move_rel(-38, 0)
                            elif lifts == 1:
                                self.log("info", "再次受阻，反方向加高螺旋上升继续接近蛋窝")
                                self.pulse(["S"], 0.24)
                                self.pulse([self.mount.ascend_key], 1.25)
                                for _ in range(3):
                                    self.pulse([self.mount.ascend_key, "D"], 0.20)
                                    if self.guard():
                                        raise RuntimeError("失焦，重新校准航段")
                                    if hasattr(self.backend, "move_rel"):
                                        self.backend.move_rel(42, 0)
                            else:
                                side = "A" if lifts % 2 == 0 else "D"
                                self.pulse([self.mount.ascend_key], 1.05)
                                self.pulse([side, "W"], 0.32)
                            probe_origin,probe_time = None,0.
                            lifts += 1
                            stalled = 0
                            after = self.clock()+.10
                            continue
                    keys = direction(self.tf.bearing_deg(pos,(x,z)),cam)
                    # Speed-adaptive hybrid flight:
                    # - Drop SHIFT well before target (fast mounts brake much earlier so they never overshoot!)
                    # - Switch from continuous held-key cruise to deceleration pulses at max(12m, speed * 1.25)
                    pulse_zone = max(12.0, spd * 1.25) if spd > 0 else 12.0
                    sprint_zone = max(28.0, spd * 1.95) if spd > 0 else 28.0
                    allow_sprint = d > sprint_zone and (spd < 18.0 or d > 60.0)
                    if d > pulse_zone:
                        if self.guard():
                            release_held()
                            raise RuntimeError("失焦，重新校准航段")
                        set_held([*keys, "SHIFT"] if allow_sprint else list(keys))
                        if cruise_prev is None:
                            cruise_prev = (pos, float(f.ts))
                        if self.stop.wait(0.08):
                            raise InterruptedError()
                        after = 0
                    else:
                        release_held()
                        cruise_prev = None
                        lead = max(0.35, wp_tol * 0.55) if is_final_wp else 1.3
                        duration = min(.65,max(.045,(d-lead)/self.h)) if self.h else (.18 if d>6 else .08)
                        previous = pos,duration
                        self.pulse(keys,duration)
                        # Give fast mounts slightly longer post-pulse coast settle so we don't stack overshoots
                        settle_gap = 0.18 if spd >= 15.0 else 0.10
                        after = self.clock() + settle_gap
                else:
                    release_held()
                    raise RuntimeError("航段超时")
        finally:
            release_held()
        if not transit:
            self.publish(f'{node["route"]} · 降落并下坐骑 {node["id"]}')
            descend_state = self.descend((tx, tz))
            self.guard()
            if descend_state != "walk":
                dismount = self._dismount_to_walk(from_fly=(descend_state == "fly"))
                if not dismount.ok:
                    reason = getattr(dismount, "reason", "failed")
                    st = getattr(dismount, "state", "unknown")
                    raise RuntimeError(f"未确认下坐骑（{reason}/{st}）")

    def label(self, image, roi):
        result = self.ocr.recognize_region(image,roi,scale=1.6,fallback=False)
        lines = list(getattr(result, "lines", None) or [])
        if not lines:
            return ""
        good = [line for line in lines if float(line.get("score", 0)) >= 0.55]
        if not good:
            return ""
        texts = [str(line.get("text", "")).strip() for line in good if str(line.get("text", "")).strip()]
        raw = "".join(texts) if texts else str(result.compact())
        return raw.replace(" ", "").strip("?？!！")

    def prompt(self, image):
        hint = self.detector.detect_multi_row_f_prompt(image)
        if hint.present and hint.norm_x is not None and hint.norm_y is not None:
            x, y = hint.norm_x, hint.norm_y
            text = self.label(image, (min(.95, x + .022), max(0., y - .028), min(.99, x + .30), min(1., y + .028)))
            return text
        # Aspect-ratio / bright-backdrop fallback: check right-middle interact column directly via OCR
        if hasattr(self.ocr, "recognize_region"):
            fallback = self.label(image, (.60, .44, .92, .84))
            if _is_egg_prompt(fallback):
                return fallback
        return None

    def _press_f_and_collect(self, node, target, pickup_pos):
        self.check_day()
        self.backend.tap_key("F", hold=.06)
        outcome = self.reward(target)
        if outcome == "picked" and pickup_pos is not None:
            cal = save_egg_node_calibration(self.db, node["id"], target, pickup_pos)
            if cal:
                node["x"], node["z"] = cal["x"], cal["z"]
                self.log("info", f"🎯 蛋窝 {node['id']} 落点坐标已自校准（偏移 {cal['offsetM']:.1f}m），下次落地直出 F！")
        return outcome

    def inspect(self, node, *, attempt=1):
        target = (float(node["x"]), float(node["z"]))
        # Stage 1: Generic closed-loop GPS proportional ground approach + yaw self-calibration + obstacle hop
        approach = steer_to_interact(
            self,
            target,
            _is_egg_prompt,
            label_id=str(node["id"]),
            after=self.clock() + .35,
        )
        if approach.prompt_text:
            self.log("info", f"蛋窝 {node['id']} 识别到交互提示：{approach.prompt_text}")
        if approach.found:
            if not self.guard():
                return self._press_f_and_collect(node, target, approach.pos)
        if approach.other_prompt:
            raise RuntimeError("非蛋交互项或有提示未确认当前交互项")

        # Stage 2: Bounded vortex spiral fallback to cover uncalibrated offsets + self-calibrate on pickup
        after = self.clock() + .12
        streak = 0
        uncertain = False
        logged_prompt = approach.prompt_text
        step = 0
        search_steps = PICKUP_SPIRAL
        for _ in range(len(search_steps) + 14):
            f, pos, _ = self.pose(after, steering=False)
            dist = math.dist(pos, target)
            if dist > 15.0:
                raise RuntimeError("落地偏离窝口")
            snap = self.mount.vision.detect(f.image)
            if snap.state == "unknown" and hasattr(self.mount, "_apply_walk_fallback"):
                snap = self.mount._apply_walk_fallback(snap) or snap
            if snap.state != "walk" or snap.combat_screen or snap.boss_hp:
                raise RuntimeError(f"未确认安全步行状态（{snap.state}）")
            name = self.prompt(f.image)
            if name and name != logged_prompt:
                logged_prompt = name
                self.log("info", f"蛋窝 {node['id']} 识别到交互提示：{name}")
            uncertain |= name is not None
            streak = streak + 1 if _is_egg_prompt(name) else 0
            if streak >= 2:
                if self.guard():
                    streak = 0
                    continue
                return self._press_f_and_collect(node, target, pos)
            if name is None and not uncertain:
                if step == len(search_steps):
                    break
                if self.guard():
                    continue
                key, hold_s = search_steps[step]
                self.backend.tap_key(key, hold=hold_s)
                step += 1
                ring = 1 if step <= 5 else 2
                self.log("info", f"蛋窝 {node['id']} 紧缩寻 F · 第 {ring}/2 圈（{step}/{len(search_steps)} {key} {hold_s:.2f}s）", ev="egg_pickup_search")
                after = self.clock() + 0.16
            else:
                after = self.clock() + .18
        if step < len(search_steps) and not uncertain:
            raise RuntimeError("未完成蛋窝附近搜索")
        if uncertain or self.clock() - self.egg.last_reported_at < 5:
            raise RuntimeError("有提示或附近有蛋，未确认当前交互项")
        return "empty"

    def reward(self,target):
        from ..perception.popup_guard import _is_blurred_modal_backdrop, detect_daily_reward_popup
        started_at = self.clock()
        end = started_at + 15
        clicked = False
        clicked_at = 0.0
        extra_clicks = 0
        after = started_at + .45
        try:
            while self.clock()<end:
                # Egg acquisition modal ("获得！ / 普通奇波蛋·风 / 点击界面任意处关闭") is static;
                # allow_static=True ensures we NEVER falsely throw "画面冻结或过期" while on it!
                f = self.frame(after, allow_static=True)
                if not clicked:
                    title = self.label(f.image,(.35,.16,.65,.34))
                    click_xy = None
                    if any(kw in title for kw in ("获得物品","获得奖励","获得道具","采集成功","获得","采集获得","采集结果","成功获得","获得物资")):
                        click_xy = (.50, .86)
                    if click_xy is None:
                        pill = self.label(f.image, (.36, .62, .64, .76))
                        if "奇波蛋" in pill or pill.endswith("的蛋"):
                            click_xy = (.50, .86)
                    if click_xy is None:
                        bottom = self.label(f.image, (.34, .90, .66, .995))
                        if any(kw in bottom for kw in ("点击界面任意处关闭", "界面任意处关闭", "点击任意", "点击空白", "点击关闭")):
                            click_xy = (.50, .86)
                    if click_xy is None and hasattr(self.ocr, "recognize_region"):
                        hit = detect_daily_reward_popup(f.image, ocr=self.ocr)
                        if hit is not None and hit.kind in ("reward_header", "blank_dismiss"):
                            click_xy = hit.click_norm
                    # Fallback: F prompt gone AND (blurred modal backdrop OR minimap hidden after >= 0.85s)
                    if click_xy is None and self.prompt(f.image) is None:
                        if _is_blurred_modal_backdrop(f.image):
                            click_xy = (.50, .86)
                        elif (self.clock() - started_at) >= 0.85:
                            fix_chk = self.locator.locate(f.image, ts=f.ts)
                            if fix_chk is None or fix_chk.region != self.region or fix_chk.confidence < 0.25:
                                click_xy = (.50, .86)
                    if click_xy is not None:
                        # NOTE: NEVER discard a confirmed static reward modal based on `clock() - f.ts > 0.9`
                        # because PaddleOCR itself takes 1.3~2.0s! Only verify window focus via guard().
                        if self.guard():
                            continue
                        self.log("info", "已识别领蛋画面，自动模拟左键点击关闭并继续")
                        self.backend.click_normalized(click_xy[0], click_xy[1])
                        clicked = True
                        clicked_at = self.clock()
                        after = clicked_at + .55
                else:
                    fix = self.locator.locate(f.image,ts=f.ts)
                    if (fix and fix.region==self.region and fix.confidence>=.3 and
                            math.dist(self.tf.canvas_to_world(fix.x,fix.y),target)<=18 and
                            self.prompt(f.image) is None):
                        return "picked"
                    # Still on the egg screen? Send another simulated left click + key tap (SPACE / ESCAPE)!
                    if extra_clicks < 4 and (self.clock() - clicked_at) >= 0.85 * (extra_clicks + 1):
                        if not self.guard():
                            self.backend.click_normalized(.50, .86)
                            if hasattr(self.backend, "tap_key"):
                                try:
                                    self.backend.tap_key("SPACE" if extra_clicks < 2 else "ESCAPE", hold=.06)
                                except Exception:
                                    pass
                            extra_clicks += 1
                            after = self.clock() + .45
        except InterruptedError:
            raise
        except Exception as exc:
            raise UncertainReward(str(exc)) from exc
        raise UncertainReward("按 F 后未确认领取画面与返回大世界，已停止以免误操作")

    def save(self, node, outcome):
        self.check_day()
        k = node["id"]
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO egg_visits VALUES(?,?,?,?)",
                         (self.uid,self.day,k,outcome))
        self.visits[k] = outcome
        if outcome=="picked":
            self.plan.picked.add(k)
            self._session_picked = int(getattr(self, "_session_picked", 0) or 0) + 1
            self.log("info", f"✅ 蛋窝 {k} 已收集 · 本轮累计收集奇波蛋 {self._session_picked} 个（今日累计 {len(self.plan.picked)} 个）")
            from ..core.star_markers import prepare_star_payload
            pose = (self.region,*self.tf.world_to_canvas(node["x"],node["z"]))
            before = self.marks()
            matches = self.plan.update(marks=before)["evidence"].get(k,[])
            unique = {mid for mid,count in matches if count==1}
            reserved = {m[0] for m in before if m[0] not in unique or m[-1]}
            payload = prepare_star_payload({"kind":"egg","score":1.},pose=pose,route_id="egg:smart",
                         route_name="智能捡蛋",db_path=self.db,egg_reserved=reserved,egg_point=pose)
            ids = {payload["markerId"]} if payload.get("markerId") else set()
            # Mark all uniquely matched markers AND any unpicked radar marker within 30m of this nest
            # so both the external map and EggPanel immediately checkmark this egg as collected!
            marks = self.marks()
            evidence = self.plan.update(marks=marks)["evidence"].get(k,[])
            ids.update(mid for mid, count in evidence if count == 1)
            ncx, ncy = self.tf.world_to_canvas(node["x"], node["z"])
            near_px = 30.0 * self.tf.scale
            for mid, mreg, mx, my, _loc, mpicked in marks:
                if not mpicked and mreg == self.region and math.hypot(mx - ncx, my - ncy) <= near_px:
                    ids.add(mid)
            # Immediately mark all cleared radar markers as picked in-session so empty neighbor
            # candidates of an ambiguous marker are dropped on the very next planner tick!
            self.manual.update(ids)
            self.log("info",f"{k} 已确认领取",ev="egg_collected",nodeId=k,markerIds=sorted(ids),
                     uid=self.uid,day=self.day)
        else:
            self.plan.empty.add(k)

    def land(self, group):
        self.region = group["region"]
        self.tf = map_transform(self.region)
        self.egg.reset()
        key = group["beacon"]
        result = self.transport.teleport(self.region,choice=key,default_id=key)
        self.guard()
        data = result.beacon or {}
        if not result.ok or "actualX" not in data or "actualY" not in data:
            raise RuntimeError("传送落点未确认")
        _,pos,_ = self.pose(self.clock())
        expected = self.tf.canvas_to_world(data["actualX"],data["actualY"])
        if math.dist(pos,expected)>15:
            raise RuntimeError("落点与定位不符")

    def run(self, *, stop_event, timeout_sec=None, max_rounds=None):
        self.stop = stop_event
        started = self.clock()
        self.deadline = started+(timeout_sec or math.inf)
        ticks,current = 0,None
        status = "finished"
        reason = ""
        try:
            while ticks<3*len(self.nodes):
                self.guard()
                self.check_day()
                if self.h:
                    # Use measured speed for horizontal cost, neutral climb weight for ordering only.
                    rate = round(self.h,1)
                    if self.plan.options.get("horizontal")!=rate:
                        self.plan.options.update(horizontal=rate,teleport=15)
                        self.plan.cache.clear()
                live_marks = self.marks()
                extra_skip = set()
                if self.map_only:
                    # Strictly visit ONLY nests associated with a live unpicked map egg marker!
                    probe_state = self.plan.update(
                        current=current,
                        marks=live_marks,
                        deferred=self.deferred | self.excluded,
                    )
                    extra_skip = {
                        nid for nid, act in probe_state["actions"].items()
                        if act == "search"
                    }
                state = self.plan.update(
                    current=current,
                    marks=live_marks,
                    deferred=self.deferred | self.excluded | extra_skip,
                )
                groups = state["groups"]
                group = next((g for g in groups if g["steps"]),None)
                if not group:
                    if groups or self.deferred or (state["unmatched"] and not self.excluded and not self.map_only):
                        status = "partial"
                        reason = f'未匹配标记 {len(state["unmatched"])}' if (state["unmatched"] and not self.excluded) else ""
                    elif ticks == 0 and not reason:
                        selected_ids = set(self.nodes) - self.excluded
                        picked_sel = len(selected_ids & self.plan.picked)
                        empty_sel = len(selected_ids & self.plan.empty)
                        covered_sel = len(selected_ids & self.plan.covered)
                        if self.map_only:
                            reason = "当前地图上已发现的蛋均已处理完毕（无未捡蛋图标）"
                        elif covered_sel > 0:
                            reason = (
                                f"已选 {len(selected_ids)} 点均已跳过"
                                f"（已捡 {picked_sel} / 已空 {empty_sel} / 足迹跳过 {covered_sel}；"
                                "关闭「按足迹跳过」可重新巡检）"
                            )
                        elif picked_sel + empty_sel > 0:
                            reason = f"已选 {len(selected_ids)} 点今日已全部处理（已捡 {picked_sel} / 已空 {empty_sel}）"
                        else:
                            reason = "无可执行的蛋窝节点"
                    break
                ticks += 1
                steps = group["steps"]
                teleport = steps[0][0]=="beacon"
                if teleport:
                    steps = steps[1:]
                k = steps[0][0]
                node = self.nodes[k]
                landed = not teleport
                try:
                    if teleport:
                        self.publish(f'传送至 {node["route"]} · 今日已捡 {len(self.plan.picked)}')
                        self.land(group)
                        landed = True
                    for k,action in steps:
                        if k=="beacon":
                            raise RuntimeError("航段异常")
                        node = self.nodes[k]
                        self.check_day()
                        self.current_node_id = k
                        self.current_region = node["region"]
                        label = {"pickup":"捡蛋","verify":"核对","search":"搜索","transit":"途经"}[action]
                        self.publish(f'{node["route"]} · {label} {k} · 今日已捡 {len(self.plan.picked)}')
                        if action == "transit":
                            if k != current or teleport:
                                self.fly(node, True, attempt=1)
                            current = k
                        elif (action == "search" and self.flyover_scan) or (action == "verify" and (self.flyover_scan or self.map_only)):
                            # Smart Flyover Check:
                            # Fly overhead without descending first. Only descend when the minimap/map
                            # radar confirms an egg directly at this nest (pickup or live radar hit);
                            # otherwise mark empty without landing and move straight to the next nest!
                            if k != current or teleport:
                                self.fly(node, True, attempt=1, pass_radius=12.0)
                            current = k
                            self._overhead_radar_sweep(node)
                            has_egg, new_action = self._has_associated_egg(k)
                            live_radar = (self.clock() - self.egg.last_reported_at) <= 3.0
                            confirmed_here = (new_action == "pickup") or (has_egg and live_radar)
                            if not confirmed_here:
                                self.log("info", f"📡 智能扫图 · 蛋窝 {k} 上空未确认蛋图标（空巢），不停留直飞下一站")
                                self.save(node, "empty")
                                break
                            self.publish(f'🥚 地图关联到蛋图标 · 锁定蛋窝 {k}，精准降落拾取')
                            outcome = None
                            for attempt_no in range(1, 3):
                                self.fly(node, False, attempt=attempt_no)
                                try:
                                    outcome = self.inspect(node, attempt=attempt_no)
                                except RuntimeError as exc:
                                    msg = str(exc)
                                    if attempt_no < 2 and "非蛋交互项" not in msg and "画面冻结" not in msg:
                                        self.log("warn", f"蛋窝 {k} 第 {attempt_no} 次微调未成功（{msg}），换角重对准")
                                        continue
                                    raise
                                if outcome == "picked":
                                    break
                                if attempt_no < 2:
                                    self.log("info", f"已关联蛋窝 {k} 第 {attempt_no} 次未出 F，换角重对准")
                                    continue
                                if new_action == "pickup":
                                    raise RuntimeError("已尝试 2 次精准微调仍未确认已关联蛋窝")
                            self.save(node, outcome)
                            break
                        else:
                            known_egg = action in ("pickup", "verify")
                            max_attempts = 2 if known_egg else 1
                            outcome = None
                            for attempt_no in range(1, max_attempts + 1):
                                if attempt_no > 1 or k != current or teleport:
                                    self.fly(node, False, attempt=attempt_no)
                                current = k
                                try:
                                    outcome = self.inspect(node, attempt=attempt_no)
                                except RuntimeError as exc:
                                    msg = str(exc)
                                    retryable = (
                                        known_egg
                                        and "非蛋交互项" not in msg
                                        and "画面冻结" not in msg
                                    )
                                    if retryable and attempt_no < max_attempts:
                                        self.log("warn", f"蛋窝 {k} 第 {attempt_no} 次微调未成功（{msg}），换角重对准（{attempt_no + 1}/{max_attempts}）")
                                        continue
                                    raise
                                if outcome == "picked":
                                    break
                                if known_egg and attempt_no < max_attempts:
                                    self.log("info", f"已关联蛋窝 {k} 第 {attempt_no} 次未出 F，换角重对准（{attempt_no + 1}/{max_attempts}）")
                                    continue
                                if action == "pickup" and outcome != "picked":
                                    raise RuntimeError(f"已尝试 {max_attempts} 次精准微调仍未确认已关联蛋窝")
                                break
                            self.save(node, outcome)
                            break
                except (InterruptedError,UncertainReward):
                    raise
                except RuntimeError as exc:
                    if not landed:
                        self.deferred.update(n["id"] for n in self.nodes.values()
                            if (n["region"],n["beacon"])==(group["region"],group["beacon"]))
                    else:
                        self.deferred.add(k)
                        self.plan.blocked.add((node["prev"],k))
                    current = None
                    self.publish(f'{k} 本轮暂缓，未写已捡 · {exc}',"warn")
                finally:
                    self.session.release_all("egg_leg")
            else:
                status,reason = "partial","达到本轮重试上限"
        except InterruptedError as exc:
            status,reason = "stopped",str(exc)
        except UncertainReward as exc:
            status,reason = "partial",str(exc)
        finally:
            self.session.release_all("egg_end")
        self.current_node_id = None
        session_picked = int(getattr(self, "_session_picked", 0) or 0)
        label = {"finished":"本轮结束","partial":"有待核实点","stopped":"已停止"}[status]
        self.publish(f"{label} · 本轮收集奇波蛋 {session_picked} 个（今日累计 {len(self.plan.picked)} 个） · 暂缓 {len(self.deferred)} · {reason}".rstrip(" ·"),
                     "warn" if status=="partial" else "info")
        return SimpleNamespace(status=status, task_id=self.task_id, ticks=ticks,
             rounds_completed=int(status=="finished"),elapsed_sec=self.clock()-started,detail=dict(self.progress))
