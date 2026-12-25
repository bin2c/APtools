import { RefreshCw } from "lucide-react";
import { refreshWikiData, useWikiRefreshScope, type WikiScope } from "@/services/wikiData";
import { useAppStore } from "@/stores/useAppStore";

export function WikiDataUpdateButton({ scope }: { scope: WikiScope }) {
  const refreshing = useWikiRefreshScope();
  const notify = useAppStore((state) => state.notify);
  const appendLog = useAppStore((state) => state.appendLog);

  const update = async () => {
    try {
      const result = await refreshWikiData(scope);
      const extras: string[] = [];
      if (result.homesteadEntries) extras.push(`家园 ${result.homesteadEntries} 条`);
      if (result.mountEntries && scope !== "mount") extras.push(`坐骑 ${result.mountEntries} 条`);
      const message = "已更新 " + result.entries + " 条资料"
        + (extras.length ? "（含 " + extras.join(" · ") + "）" : "")
        + (result.images ? " · " + result.images + " 张图片" : "")
        + (result.fallbackImages ? " · BWIKI 补图 " + result.fallbackImages + " 张" : "")
        + (result.missingImages ? " · " + result.missingImages + " 张继续用内置图或占位图" : "");
      notify(message);
      if (result.warnings.length) appendLog("system", result.warnings.join("；"), "warn");
    } catch (error) {
      notify("资料更新失败，已保留已有资料：" + String(error));
    }
  };

  return (
    <button
      type="button"
      onClick={() => void update()}
      disabled={refreshing !== null}
      title="优先读取星原档案室，缺图时查询 BWIKI"
      className="h-9 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[13px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer hover:bg-[var(--bg-elevated)] disabled:cursor-wait disabled:opacity-60"
    >
      <RefreshCw size={14} className={refreshing === scope ? "animate-spin" : ""} aria-hidden="true" />
      {refreshing === scope ? "更新中…" : "更新数据"}
    </button>
  );
}
