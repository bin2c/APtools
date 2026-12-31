import { Converter } from "./cn2t";
const tw = Converter({from:"cn",to:"tw"});
const jp: Record<string,string> = {
"总览":"ホーム","自动任务":"自動タスク","后台子会话":"バックグラウンドセッション","云游戏":"クラウドゲーム","外置地图":"外部マップ","奇波图鉴":"キボ図鑑","角色养成":"キャラクター育成","装备图鉴":"装備図鑑","抽卡分析":"ガチャ分析","星彩日历":"星彩カレンダー","游戏数据":"ゲームデータ","路线编辑":"ルート編集","运行日志":"実行ログ","设置":"設定","常规与外观":"一般・外観","热键与后台捕获":"ホットキー・キャプチャ","更新设置":"更新設定",
"探索与讨伐":"探索と討伐","自动跑图":"自動探索","一键探测全图奇波":"全マップのキボを一括探索","每日随机宝箱":"デイリーランダム宝箱","刷地图 Boss":"フィールドボス周回","自动刷闪":"色違い自動周回","家园与育成":"ホームと育成","家园奇波派驻":"ホームのキボ配置","刷奇波技能":"キボスキル周回","编排与配置":"タスク管理","任务队列":"タスクキュー","自动战斗":"自動戦闘","分段路线循环":"区間ルートを周回","见星彩即停":"星彩を検出したら停止","次数优先讨伐":"回数優先で討伐","串联执行与完结动作":"連続実行と終了時の操作","全局开关与配队手法":"有効化と編成設定","16 只自动配岗":"16体を自動配置","1000 米 · 星彩记录":"1000 m・星彩を記録","新芽+弗利斯开箱":"新芽とフリスの宝箱","日渡尘影 50 次":"日渡塵影 50回",
"开始探测":"探索開始","停止探测":"探索停止","启动队列":"キュー開始","停止队列":"キュー停止","以子会话启动队列":"子セッションでキューを開始","结束运行":"実行終了","结束运行（注销）":"実行終了（サインアウト）","返回队列":"キューへ戻る","从头开始":"最初から","开始 / 继续":"開始 / 再開","保存":"保存","取消":"キャンセル","关闭":"閉じる","开始":"開始","启动":"開始","停止":"停止","删除":"削除","添加":"追加","确认":"確認","确定":"決定","重置":"リセット","启用":"有効化","禁用":"無効化","刷新":"更新","搜索":"検索","全部":"すべて","返回":"戻る","等待探测":"探索待ち","启动任务":"タスク開始","停止任务":"タスク停止","启动刷闪":"周回開始","开始刷闪":"周回開始","开始跑图":"探索開始","自动任务队列":"自動タスクキュー","添加任务":"タスク追加","选择路线":"ルート選択","子会话完成后自动退出":"終了後に子セッションを閉じる","游戏窗口":"ゲームウィンドウ","检查更新":"更新を確認","界面语言":"表示言語","游戏区服":"ゲームサーバー","国服":"中国本土","台服":"台湾","日服":"日本","下一次启动任务时生效":"次回のタスク開始時に適用"
};
const key="aptools.locale.v1";
export let language=localStorage.getItem(key)||"cn";
export function translate(s:string,code=language) {
  if(code==="tw") return tw(s);
  if(code==="jp") return s.replace(s.trim(),jp[s.trim()]??s.trim());
  return s;
}
const originals=new WeakMap<Text,{source:string;shown:string}>();
function render(node:Node) {
  if(node instanceof Text){
    if(!node.parentElement || node.parentElement.closest("script,style,textarea,code,pre,[contenteditable=true],[translate=no]"))return;
    const prior=originals.get(node);
    const source=prior && prior.shown===node.data ? prior.source : node.data;
    if(!/[\u3400-\u9fff]/.test(source)) return;
    const shown=translate(source);
    originals.set(node,{source,shown});
    if(node.data!==shown) node.data=shown;
  } else if(node instanceof Element){
    const walker=document.createTreeWalker(node,NodeFilter.SHOW_TEXT);
    while(walker.nextNode()) render(walker.currentNode);
  }
}
export function setLanguage(value:string) {
  language=value;
  localStorage.setItem(key,value);
  document.documentElement.lang=value==="jp"?"ja":value==="tw"?"zh-TW":"zh-CN";
  render(document.body);
}
new MutationObserver(records=>{
  if(language==="cn")return;
  for(const record of records) {
    if(record.type==="characterData")render(record.target);
    else record.addedNodes.forEach(render);
  }
}).observe(document.body,{childList:true,subtree:true,characterData:true});
window.addEventListener("storage",e=>{if(e.key===key && e.newValue)setLanguage(e.newValue)});
setLanguage(language);

