import { starSnapshotBridge } from "@/services/starSnapshotBridge";
import { getGameDayBjt } from "@/utils/gameTime";
import { emit } from "@tauri-apps/api/event";
import { EggClicks, readTracking, writeTracking, trackingKey } from "./eggClicks";
import { invoke } from "@tauri-apps/api/core";
import { MAP_SCALE, type MapOverlayPayload, type RegionId } from "@/types/map";

type Marker = NonNullable<MapOverlayPayload["discoveries"]>[number];
type Rect = [number, number, number, number];
type Hit = { box: Rect; run: (detail: number) => void; egg?: boolean };
type Player = { region: RegionId; x: number; y: number };

export function bearing(m: Marker, p: Player) {
  if (p.region !== m.region) return null;
  const dx = m.x - p.x, dy = m.y - p.y;
  return { meters: Math.round(Math.hypot(dx, dy) * MAP_SCALE[p.region]), angle: Math.atan2(dy, dx) };
}

export class DiscoveryControls {
  private clicks = new EggClicks();
  private hits: Hit[] = [];
  private menu: number | null = null;
  private tracking: number | null = null;
  private player?: Player;
  private updated = 0;
  private timer?: number;
  private posted = "";
  private warning = "";
  private keys?: MapOverlayPayload["discoveryKeys"];
  private recording?: boolean;
  private pending = false;
  private confirmUntil = 0;
  private result = "";
  private feedbackTimer?: number;
  private points: Marker[] = [];
  private anchor?: { m: Marker; x: number; y: number };

  constructor(private dirty: () => void) {}

  update(data: MapOverlayPayload) {
    if (data.discoveryKeys?.stars !== this.keys?.stars) {
      this.clicks.cancel();
      this.menu = null;
    }
    this.keys = data.discoveryKeys;
    this.points = data.discoveries ?? [];
    this.tracking = this.keys ? readTracking(this.keys.eggs) : null;
    if (!this.points.some(m => m.id === this.tracking)) this.tracking = null;
    if (!this.points.some(m => m.id === this.menu)) this.menu = null;
  }

  position(p: Player) { this.player = p; this.updated = performance.now(); }

  private send = () => {
    const areas = this.hits.map(h => h.box.map(n => Math.round(n * window.devicePixelRatio)));
    const signature = JSON.stringify(areas);
    if (!areas.length && !this.posted) return;
    this.posted = areas.length ? signature : "";
    void invoke("set_map_hit_areas", { areas }).catch(() => { this.posted = ""; });
  };

  start(canvas: HTMLCanvasElement) {
    let active = true;
    const off = starSnapshotBridge.subscribeAutoRecordChanged(enabled => {
      if (active) { this.recording = enabled; this.dirty(); }
    }).catch(() => undefined);
    void starSnapshotBridge.getStarAutoRecord().then(enabled => {
      if (active && this.recording === undefined) { this.recording = enabled; this.dirty(); }
    }).catch(() => {});
    const sync = (e: StorageEvent) => {
      if (this.keys && e.key === trackingKey(this.keys.eggs)) {
        this.tracking = readTracking(this.keys.eggs);
        this.dirty();
      }
    };
    window.addEventListener("storage", sync);
    const click = (e: MouseEvent) => {
      const hit = this.hits.find(({box:[l,t,r,b]}) => e.clientX >= l && e.clientX <= r && e.clientY >= t && e.clientY <= b);
      if (!hit?.egg) this.clicks.cancel();
      if (hit) { this.warning = ""; hit.run(e.detail); this.dirty(); }
    };
    canvas.addEventListener("click", click);
    this.timer = window.setInterval(() => { if (this.hits.length) this.send(); }, 500);
    return () => {
      active = false;
      void off.then(fn => fn?.());
      window.clearTimeout(this.feedbackTimer);
      window.clearInterval(this.timer);
      canvas.removeEventListener("click", click);
      window.removeEventListener("storage", sync);
      this.clicks.cancel();
      this.hits = [];
      this.send();
    };
  }

  reset(big: boolean) {
    this.hits = [];
    this.anchor = undefined;
    if (!big) { this.confirmUntil = 0; this.clicks.cancel(); this.menu = null; this.send(); }
  }

  marker(ctx: CanvasRenderingContext2D, m: Marker, x: number, y: number) {
    this.hits.unshift({ box: [x-26,y-26,x+26,y+26], egg: m.egg, run: (detail) => {
      if (m.egg) {
        this.clicks.press(m.id, detail, () => {
          this.menu = this.menu === m.id ? null : m.id;
          this.dirty();
        }, () => {
          this.menu = null;
          this.toggle(m);
        });
      } else {
        this.menu = this.menu === m.id ? null : m.id;
      }
    } });
    if (this.menu === m.id) this.anchor = { m,x,y };
    if (this.tracking === m.id || this.menu === m.id) {
      ctx.beginPath(); ctx.arc(x,y,28,0,2*Math.PI);
      ctx.strokeStyle = "#67e8f9"; ctx.lineWidth = 3; ctx.stroke();
      if (this.tracking === m.id && this.player && performance.now() - this.updated < 120000) {
        const info = bearing(m, this.player);
        if (info) {
          const tag = `${info.meters}m`;
          ctx.save();
          ctx.font = "bold 12px 'Segoe UI', 'Microsoft YaHei', sans-serif";
          const tw = Math.max(38, ctx.measureText(tag).width + 12);
          const ty = Math.max(14, y - 38);
          ctx.fillStyle = "rgba(7, 26, 48, 0.94)";
          ctx.beginPath();
          ctx.roundRect(x - tw / 2, ty - 10, tw, 20, 10);
          ctx.fill();
          ctx.strokeStyle = "#65f5ff";
          ctx.lineWidth = 1.4;
          ctx.stroke();
          ctx.fillStyle = "#8ffaff";
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(tag, x, ty);
          ctx.restore();
        }
      }
    }
    if (m.done) {
      ctx.save();
      ctx.beginPath();
      ctx.arc(x, y, 24, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(16, 185, 129, 0.28)";
      ctx.fill();
      const r = 16.5;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.beginPath();
      ctx.moveTo(x - r * 0.85, y + r * 0.05);
      ctx.lineTo(x - r * 0.15, y + r * 0.78);
      ctx.lineTo(x + r * 0.95, y - r * 0.68);
      ctx.strokeStyle = "#052E16";
      ctx.lineWidth = 8.6;
      ctx.stroke();
      ctx.strokeStyle = "#4ADE80";
      ctx.lineWidth = 5.2;
      ctx.stroke();
      ctx.restore();
    }
  }

  private toggle(m: Marker) {
    const key = m.egg ? this.keys?.eggs : this.keys?.stars;
    if (!key) return;
    try {
      const stored = JSON.parse(localStorage.getItem(key) ?? "[]");
      if (!Array.isArray(stored)) throw Error();
      const ids = new Set<number>(stored);
      const done = !ids.has(m.id);
      if (done) ids.add(m.id); else ids.delete(m.id);
      localStorage.setItem(key, JSON.stringify([...ids]));
      m.done = done;
      if (done && this.tracking === m.id && this.keys) { this.tracking = null; writeTracking(this.keys.eggs, null); }
      this.menu = null;
    } catch { this.warning = "保存失败，请重试"; }
  }

  private async changeRecording(clear: boolean) {
    if (this.pending) return;
    window.clearTimeout(this.feedbackTimer);
    this.result = "";
    if (clear && performance.now() >= this.confirmUntil) {
      this.confirmUntil = performance.now() + 3500;
      this.feedbackTimer = window.setTimeout(() => { this.confirmUntil = 0; this.dirty(); }, 3500);
      return;
    }
    this.confirmUntil = 0;
    this.pending = true;
    try {
      if (clear) {
        const count = await starSnapshotBridge.clearStarMapMarkers(getGameDayBjt(Date.now()));
        this.points.splice(0);
        this.menu = this.tracking = null;
        if (this.keys) writeTracking(this.keys.eggs, null);
        this.result = "已清除 " + count + " 处";
        await emit("star-map-markers-updated", { removed: count });
      } else {
        const current = this.recording ?? await starSnapshotBridge.getStarAutoRecord();
        this.recording = await starSnapshotBridge.setStarAutoRecord(!current);
      }
    } catch { this.result = "操作失败"; }
    finally {
      this.pending = false;
      this.dirty();
      this.feedbackTimer = window.setTimeout(() => { this.result = ""; this.dirty(); }, 2200);
    }
  }

  finish(ctx: CanvasRenderingContext2D, width: number, height: number) {
    if (this.keys) {
      ctx.save();
      ctx.font = "bold 13px Microsoft YaHei, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      const y = height - 74;
      for (const clear of [false, true]) {
        const x = Math.round(width / 2) + (clear ? 5 : -139);
        const confirm = clear && performance.now() < this.confirmUntil;
        ctx.fillStyle = clear ? (confirm ? "#b43535" : "#522837ee") : this.recording ? "#12644eee" : "#172337ee";
        ctx.beginPath(); ctx.roundRect(x,y,134,36,10); ctx.fill();
        ctx.fillStyle = "#fff";
        ctx.fillText(clear ? (this.result || (confirm ? "确认清除今日？" : "清除今日记录")) :
          "自动记录 · " + (this.recording === undefined ? "…" : this.recording ? "开" : "关"), x+67,y+18);
        this.hits.unshift({box:[x,y,x+134,y+36],run:detail => { if (detail <= 1) void this.changeRecording(clear); }});
      }
      ctx.restore();
    }
    if (this.anchor) {
      const {m,x,y} = this.anchor;
      const left = Math.max(6, Math.min(width-218,x-106));
      const top = Math.max(5, Math.min(height-87, y >= 132 ? y-119 : y+35));
      ctx.save();
      ctx.fillStyle = "#0b1629f5"; ctx.beginPath(); ctx.roundRect(left,top,212,82,12); ctx.fill();
      ctx.fillStyle = "#fff"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.font = "bold 14px 'Microsoft YaHei',sans-serif";
      const info = this.player && performance.now()-this.updated < 120000 ? bearing(m,this.player) : null;
      ctx.fillText(this.warning || (m.egg ? "奇波蛋" : "星彩") + (info ? "  ·  约 "+info.meters+" 米" : ""),left+106,top+20);
      ctx.fillText("×",left+193,top+18);
      this.hits.unshift({box:[left,top,left+212,top+82],run:()=>{this.menu=null;}});
      const button = (dx:number,label:string,color:string,run:()=>void) => {
        const bx=left+dx, by=top+37;
        ctx.fillStyle=color;ctx.beginPath();ctx.roundRect(bx,by,94,36,8);ctx.fill();
        ctx.fillStyle="white";ctx.fillText(label,bx+47,by+18);
        this.hits.unshift({box:[bx,by,bx+94,by+36],run});
      };
      button(9, (m.done ? "取消" : "") + (m.egg ? "已捡" : "已抓"), "#137855", () => this.toggle(m));
      button(109, this.tracking === m.id ? "取消跟踪" : "跟踪", "#2563c7", () => {
        this.tracking = this.tracking === m.id ? null : m.id; this.menu = null;
        if (this.keys) writeTracking(this.keys.eggs, this.tracking);
      });
      ctx.restore();
    } else this.menu = null;
    const sig = JSON.stringify(this.hits.map(h=>h.box.map(n=>Math.round(n*window.devicePixelRatio))));
    if ((this.hits.length ? sig : "") !== this.posted) this.send();
  }

  guide(ctx: CanvasRenderingContext2D, cx:number, cy:number, radius:number, span:number, bottomOffset = 22) {
    const m=this.points.find(p=>p.id===this.tracking);
    if (!m || !this.player || performance.now()-this.updated>1800) return;
    const info=bearing(m,this.player);
    if (!info) return;
    const {angle,meters}=info;
    const dist=Math.min(radius-7, Math.hypot(m.x-this.player.x,m.y-this.player.y)*radius/span);
    const ax = cx + Math.cos(angle) * dist;
    const ay = cy + Math.sin(angle) * dist;
    ctx.save();
    ctx.translate(ax, ay);
    ctx.rotate(angle);
    ctx.fillStyle="#65f5ff";ctx.strokeStyle="#082038";ctx.lineWidth=2;
    ctx.beginPath();
    if (meters<=3) ctx.arc(0,0,7,0,2*Math.PI);
    else {ctx.moveTo(11,0);ctx.lineTo(-8,-9);ctx.lineTo(-4,0);ctx.lineTo(-8,9);ctx.closePath();}
    ctx.fill();ctx.stroke();ctx.restore();

    // Draw crisp live distance ("Xm") directly above the blue tracking indicator arrow
    ctx.save();
    const distTag = `${meters}m`;
    ctx.font = "bold 12px 'Segoe UI', 'Microsoft YaHei', sans-serif";
    const dw = Math.max(36, ctx.measureText(distTag).width + 12);
    const dx = Math.max(dw / 2 + 4, ax);
    const dy = ay >= 26 ? ay - 18 : ay + 18;
    ctx.fillStyle = "rgba(7, 26, 48, 0.94)";
    ctx.beginPath();
    ctx.roundRect(dx - dw / 2, dy - 10, dw, 20, 10);
    ctx.fill();
    ctx.strokeStyle = "#65f5ff";
    ctx.lineWidth = 1.4;
    ctx.stroke();
    ctx.fillStyle = "#8ffaff";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(distTag, dx, dy);
    ctx.restore();

    ctx.save();
    const y=cy+radius+bottomOffset, x=Math.max(82,cx);
    ctx.fillStyle="#071a30ee";ctx.beginPath();ctx.roundRect(x-78,y-15,156,30,15);ctx.fill();
    ctx.strokeStyle="rgba(101,245,255,0.55)";ctx.lineWidth=1.2;ctx.stroke();
    ctx.font="bold 14px 'Microsoft YaHei',sans-serif";ctx.textAlign="center";ctx.textBaseline="middle";ctx.fillStyle="#8ffaff";
    ctx.fillText((m.egg?"奇波蛋":"星彩")+" · 距 "+meters+"m",x,y);ctx.restore();
  }
}
