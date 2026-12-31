import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { Cloud, Volume2, VolumeX } from "lucide-react";

import { useAppStore } from "@/stores/useAppStore";

const cloudTasks = {route:"自动跑图", shiny:"自动刷闪", chest:"每日宝箱"} as const;
type CloudTask = keyof typeof cloudTasks;
const sites = [
  ["官方云蓝原","https://azurpromilia.manjuu.com/cloudgame"],
  ["网易云游戏","https://cg.163.com/"],
  ["腾讯 START","https://start.qq.com/"],
  ["咪咕快游","https://www.migufun.com/"],
  ["GeForce NOW","https://play.geforcenow.com/"],
  ["Xbox Cloud Gaming","https://www.xbox.com/zh-TW/play/"],
];
const key = "aptools.cloud.enabled";
const button = "px-3 h-8 border border-[var(--border-subtle)] rounded-lg cursor-pointer text-xs font-medium disabled:opacity-40";
const call = (action:string, bounds?:number[], url?:string) => invoke<string>("cloud_view",{action,bounds,url});

export function CloudPlayerView() {
  const [pending,setPending] = useState<CloudTask | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const [url,setUrl] = useState(sites[0][1]);
  const [live,setLive] = useState(false);
  const [muted,setMuted] = useState(sessionStorage.getItem("cloud-muted")==="1");
  const [enabled,setEnabled] = useState(sessionStorage.getItem(key)==="1");
  const [busy,setBusy] = useState(false);
  const [shot,setShot] = useState("");
  const [msg,setMsg] = useState("点「打开页面」进入游戏，再点顶部蓝色任务按钮，确认画面后进入任务设置。");
  const bounds = () => {
    const r = box.current!.getBoundingClientRect();
    const w = Math.floor(Math.min(r.width, r.height * 16/9));
    return [Math.round(r.x+(r.width-w)/2),Math.round(r.y+(r.height-w*9/16)/2),w,Math.floor(w*9/16)];
  };
  const arm = (on:boolean) => {
    sessionStorage.setItem(key,on?"1":"0");
    setEnabled(on);
    window.dispatchEvent(new Event("cloud-mode"));
  };
  useEffect(()=>{
    let active=true;
    const fit=()=>{ if (active && box.current) void call("fit",bounds()).then(v=>{if(active)setLive(!!v)}).catch(e=>setMsg(String(e))); };
    const resize = new ResizeObserver(fit);
    resize.observe(box.current!);
    const timer=window.setTimeout(fit,350);
    return ()=>{active=false;clearTimeout(timer);resize.disconnect();void call("hide").catch(()=>{});};
  },[]);
  async function act(action:string) {
    if (busy) return;
    setBusy(true);
    try {
      if (action==="open") {
        await call("open",bounds(),url.trim());
        setLive(true);setMuted(false);sessionStorage.removeItem("cloud-muted");
        setMsg("登录进入游戏后，点顶部蓝色任务按钮自动检测画面。请勿在登录页启动。");
      } else if(action==="close") {
        await call("close");setPending(null);setLive(false);setShot("");arm(false);setMsg("已关闭云游戏，后续任务使用本地配置。");
      } else if(action==="probe") {
        setShot(""); setMsg("正在检测云游戏画面…"); setShot(await call("probe")); setMsg("确认右侧是游戏画面后，点击「确认启用」或顶部「确认进入」按钮。");
      } else {
        await call(muted?"unmute":"mute");setMuted(!muted);sessionStorage.setItem("cloud-muted",muted?"0":"1");
      }
    } catch(e){setMsg("操作失败 · "+String(e));}
    finally { setBusy(false); }
  }
  function chooseTask(task:CloudTask) {
    if (!live) {
      setMsg("请点击「打开页面」，登录并进入游戏后再选择任务。");
      return;
    }
    if (enabled) {
      useAppStore.getState().openAutoTask(task);
      return;
    }
    if (shot && pending === task) {
      arm(true);
      useAppStore.getState().openAutoTask(task);
      return;
    }
    setPending(task);
    void act("probe");
  }
  function toggleCloud() {
    if (!enabled && pending && shot) {
      chooseTask(pending);
      return;
    }
    if (enabled) {
      setPending(null); arm(false);
      setShot("");
      setMsg("已恢复本地任务。");
    } else if (!live) {
      setMsg("请先点「打开页面」，登录并进入游戏后再启用。");
    } else if (!shot) {
      void act("probe");
    } else {
      arm(true);
      setMsg("已启用云端任务。请前往「自动任务」选择跑图或刷闪，点击启动。");
    }
  }
  return <section className="h-full flex flex-col gap-3 p-4 text-[var(--text-primary)]">
    <header className="flex gap-2 items-center"><Cloud size={19}/><strong>云游戏</strong>
      <span className="text-xs text-[var(--text-muted)]">本地实验 · WebView2</span>
      <span className="ml-auto text-xs">{enabled?"云端任务已开启":"本地任务模式"}</span>
    </header>
    <nav aria-label="云端快捷任务" className="shrink-0 flex items-center gap-3 rounded-xl border border-blue-400/40 bg-blue-500/10 p-3">
      <strong className="text-base">云端快捷任务</strong>
      {(Object.keys(cloudTasks) as CloudTask[]).map(task=>
        <button key={task} disabled={busy}
          className="flex-1 h-11 rounded-lg bg-blue-600 text-white text-base font-semibold cursor-pointer hover:bg-blue-700 disabled:opacity-60"
          onClick={()=>chooseTask(task)}>
          {pending===task && shot ? "确认进入" : ""}{cloudTasks[task]}
        </button>)}
    </nav>
    <div className="flex flex-wrap items-center gap-2">
      <select disabled={live} className={button+" bg-[var(--bg-panel)]"} value={sites.find(s=>s[1]===url)?.[1]??""} onChange={e=>setUrl(e.target.value)}>
        {sites.map(([label,value])=><option key={label} value={value}>{label}</option>)}
        <option value="">自定义网址</option>
      </select>
      <input disabled={live} className={button+" flex-1 min-w-36 bg-[var(--bg-panel)]"} value={url} placeholder="https://…" onChange={e=>setUrl(e.target.value)}/>
      <button disabled={busy} className={button} onClick={()=>void act(live?"close":"open")}>{live?"关闭页面":"打开页面"}</button>
      <button disabled={busy||!live} className={button} title={muted?"取消静音":"静音"} onClick={()=>void act("audio")}>{muted?<VolumeX size={15}/>:<Volume2 size={15}/>}</button>
      <button disabled={busy||!live} className={button} onClick={()=>void act("probe")}>检测取帧</button>
      <button disabled={busy} className={button+" bg-[var(--accent)] text-white"} onClick={toggleCloud}>{busy?"处理中…":enabled?"恢复本地任务":shot?"确认启用":"启用云端任务"}</button>
    </div>
    <div className="flex gap-3 items-center text-xs text-[var(--text-secondary)] min-h-14">
      <div className="flex-1 leading-5"><p role="status" className="font-semibold text-[var(--text-primary)]">{msg}</p>支持自动跑图、刷闪和同引擎宝箱路线。地图 Boss、派驻和抽卡等本地任务需先恢复本地模式。切换页面后隐藏预览，切换模式前请先停止任务。</div>
      {shot && <img src={shot} className="h-14 max-w-32 object-contain" alt="云游戏取帧预览"/>}
    </div>
    <div ref={box} className="flex-1 min-h-0 rounded-xl bg-black/90 flex items-center justify-center text-white/60 text-sm">{!live && "选择平台或输入 HTTPS 网址，然后打开页面"}</div>
  </section>;
}
