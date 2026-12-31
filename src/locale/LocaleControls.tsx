import {useEffect,useState} from "react";
import {invoke} from "@tauri-apps/api/core";
import {language,setLanguage} from "./display";
export function LocaleControls(){
 const [ui,setUi]=useState(language);
 const [server,setServer]=useState("");
 const [error,setError]=useState("");
 useEffect(()=>{void invoke<string>("game_region").then(setServer).catch(e=>setError(String(e)))},[]);
 return <div className="px-6 py-3 flex gap-5 flex-wrap items-center text-sm text-[var(--text-primary)]">
   <label>界面语言 <select translate="no" className="border rounded-lg p-2 bg-[var(--bg-elevated)]" value={ui} onChange={e=>{setUi(e.target.value);setLanguage(e.target.value)}}>
     <option value="cn">简体中文</option><option value="tw">繁體中文</option><option value="jp">日本語 β</option></select></label>
   <label>游戏区服 <select className="border rounded-lg p-2 bg-[var(--bg-elevated)]" disabled={!server} value={server} onChange={async e=>{
      const region=e.target.value;
      try{setServer(await invoke<string>("game_region",{region}));setError("")}catch(err){setError(String(err))}
   }}><option value="cn">国服</option><option value="tw">台服</option><option value="jp">日服</option></select></label>
   <span className="text-xs text-[var(--text-secondary)]">{error||"下一次启动任务时生效"}</span>
 </div>
}

