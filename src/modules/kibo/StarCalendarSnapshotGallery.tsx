import { useEffect, useMemo, useState } from "react";
import { FolderCog, FolderOpen, Images, Maximize2, RefreshCw, RotateCcw, ShieldAlert, X } from "lucide-react";
import { starSnapshotBridge } from "@/services/starSnapshotBridge";
import { useAppStore } from "@/stores/useAppStore";
import type { StarCalendarSnapshot, StarSnapshotDirInfo } from "@/types/app";
import { REGION_LABELS, type RegionId } from "@/types/map";
import {
  classifyStarSnapshotSource,
  formatStarSnapshotNote,
  type StarSnapshotSourceKind,
} from "@/utils/starCalendar";

interface StarCalendarSnapshotGalleryProps {
  gameDay: string;
  snapshots: StarCalendarSnapshot[];
  onRefresh: () => void;
}

function regionLabel(region: string): string {
  return REGION_LABELS[region as RegionId] ?? region;
}

function displayTime(value: string): string {
  return value ? value.replace("T", " ").slice(0, 19) : "—";
}

export function StarCalendarSnapshotGallery({
  gameDay,
  snapshots,
  onRefresh,
}: StarCalendarSnapshotGalleryProps) {
  const notify = useAppStore((s) => s.notify);
  const [dataUrls, setDataUrls] = useState<Record<number, string>>({});
  const [failed, setFailed] = useState<Record<number, boolean>>({});
  const [loading, setLoading] = useState(false);
  const [modal, setModal] = useState<StarCalendarSnapshot | null>(null);
  const [dirInfo, setDirInfo] = useState<StarSnapshotDirInfo | null>(null);
  const [pickingDir, setPickingDir] = useState(false);
  const [sourceFilter, setSourceFilter] = useState<"all" | StarSnapshotSourceKind>("all");
  const [fpCount, setFpCount] = useState<number>(0);
  const [reportingId, setReportingId] = useState<number | null>(null);

  const counts = useMemo(() => {
    let route = 0;
    let shiny = 0;
    for (const s of snapshots) {
      const k = classifyStarSnapshotSource(s.routeName);
      if (k === "shiny") shiny += 1;
      else if (k === "route") route += 1;
    }
    return { total: snapshots.length, route, shiny };
  }, [snapshots]);

  const visibleSnapshots = useMemo(() => {
    if (sourceFilter === "all") return snapshots;
    return snapshots.filter((s) => classifyStarSnapshotSource(s.routeName) === sourceFilter);
  }, [snapshots, sourceFilter]);

  useEffect(() => {
    void starSnapshotBridge.getStarSnapshotDir().then((info) => {
      if (info) setDirInfo(info);
    }).catch(() => {});
    void starSnapshotBridge.getFalsePositiveSummary().then((summary) => {
      setFpCount(summary.count);
    }).catch(() => {});
  }, []);

  useEffect(() => {
    let active = true;
    setLoading(snapshots.length > 0);
    Promise.all(
      snapshots.map(async (snap) => {
        try {
          const url = await starSnapshotBridge.readStarSnapshotDataUrl(snap.filePath);
          return { id: snap.id, url, ok: Boolean(url) };
        } catch {
          return { id: snap.id, url: "", ok: false };
        }
      }),
    ).then((results) => {
      if (!active) return;
      const nextUrls: Record<number, string> = {};
      const nextFailed: Record<number, boolean> = {};
      for (const item of results) {
        if (item.ok) nextUrls[item.id] = item.url;
        else nextFailed[item.id] = true;
      }
      setDataUrls(nextUrls);
      setFailed(nextFailed);
      setLoading(false);
    });
    return () => {
      active = false;
    };
  }, [snapshots]);

  useEffect(() => {
    if (!modal) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setModal(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [modal]);

  const handleOpenFolder = async () => {
    try {
      await starSnapshotBridge.openStarSnapshotsDir();
    } catch (err) {
      notify(`打开本地快照文件夹失败：${String(err)}`);
    }
  };

  const handlePickFolder = async () => {
    setPickingDir(true);
    try {
      const next = await starSnapshotBridge.pickStarSnapshotDir();
      if (next) {
        setDirInfo(next);
        notify(`快照存放目录已更新为：${next.path}`);
        onRefresh();
      }
    } catch (err) {
      notify(`设置快照存放目录失败：${String(err)}`);
    } finally {
      setPickingDir(false);
    }
  };

  const handleResetFolder = async () => {
    try {
      const next = await starSnapshotBridge.setStarSnapshotDir(null);
      if (next) {
        setDirInfo(next);
        notify("已恢复默认快照存放目录");
        onRefresh();
      }
    } catch (err) {
      notify(`恢复默认目录失败：${String(err)}`);
    }
  };

  const handleReportFalsePositive = async (snap: StarCalendarSnapshot) => {
    setReportingId(snap.id);
    try {
      const res = await starSnapshotBridge.reportFalsePositive(snap.id);
      setFpCount(res.ruleCount);
      if (modal?.id === snap.id) setModal(null);
      const scopes = [
        "同类画面特征",
        res.reinforcedMapZone ? "该地图区域" : null,
        res.reinforcedScreenZone ? "该屏幕位置" : null,
      ].filter(Boolean).join(" + ");
      notify(`已标记误报并强化识别（${scopes}，已学习 ${res.ruleCount} 条规则）`);
      onRefresh();
    } catch (err) {
      notify(`标记误报失败：${String(err)}`);
    } finally {
      setReportingId(null);
    }
  };

  const handleClearFalsePositives = async () => {
    if (!window.confirm("清空全部已学习的误报强化规则？")) return;
    try {
      await starSnapshotBridge.clearFalsePositives();
      setFpCount(0);
      notify("已清空误报强化规则");
    } catch (err) {
      notify(`清空失败：${String(err)}`);
    }
  };

  return (
    <div className="shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] shadow-[var(--shadow-card)] px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Images size={16} className="text-[#B48CFF]" />
          <span className="text-[13.5px] font-semibold text-[var(--text-primary)]">
            {gameDay} · 星彩地图快照
          </span>
          <span className="text-[12px] text-[var(--text-muted)]">
            {snapshots.length > 0 ? `共 ${snapshots.length} 张` : "暂无"}
          </span>
          {fpCount > 0 && (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full border border-[var(--warning)]/40 bg-[var(--warning-soft)] text-[11px] font-semibold text-[var(--warning)]">
              <ShieldAlert size={11} />
              已强化 {fpCount} 条误报
              <button
                type="button"
                onClick={() => void handleClearFalsePositives()}
                className="ml-0.5 underline opacity-80 hover:opacity-100 cursor-pointer"
                title="清空已学习的误报规则"
              >
                清空
              </button>
            </span>
          )}
          {snapshots.length > 0 && (
            <div className="ml-1 inline-flex items-center gap-1">
              {(
                [
                  { id: "all", label: `全部 ${counts.total}` },
                  { id: "route", label: `扫图 ${counts.route}` },
                  { id: "shiny", label: `刷闪完成 ${counts.shiny}` },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setSourceFilter(tab.id)}
                  className={`h-6.5 px-2 rounded-md text-[11.5px] font-medium cursor-pointer ${
                    sourceFilter === tab.id
                      ? "bg-[var(--bg-active)] text-[var(--accent)]"
                      : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onRefresh}
            className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] inline-flex items-center gap-1 cursor-pointer"
          >
            <RefreshCw size={13} />
            刷新
          </button>
          <button
            type="button"
            disabled={pickingDir}
            onClick={() => void handlePickFolder()}
            className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
            title={dirInfo ? `当前存放路径：${dirInfo.path}` : "选择自定义快照存放目录"}
          >
            <FolderCog size={13} />
            自定义目录
          </button>
          {dirInfo?.isCustom && (
            <button
              type="button"
              onClick={() => void handleResetFolder()}
              className="h-8 px-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[11.5px] text-[var(--text-muted)] hover:text-[var(--text-primary)] inline-flex items-center gap-1 cursor-pointer"
              title="恢复默认快照存放目录"
            >
              <RotateCcw size={12} />
              默认
            </button>
          )}
          <button
            type="button"
            onClick={() => void handleOpenFolder()}
            className="h-8 px-3 rounded-lg border border-[var(--star-border)] bg-[var(--star-soft)] text-[12px] font-medium text-[var(--star)] hover:brightness-95 inline-flex items-center gap-1.5 cursor-pointer"
          >
            <FolderOpen size={13} />
            打开本地快照文件夹
          </button>
        </div>
      </div>
      {dirInfo && (
        <div className="mt-1.5 text-[11px] text-[var(--text-muted)] truncate" title={dirInfo.path}>
          存放路径：{dirInfo.path}
        </div>
      )}

      {visibleSnapshots.length === 0 ? (
        <div className="mt-2 text-[12px] text-[var(--text-muted)]">
          {snapshots.length === 0 ? "当天暂无快照" : "当前筛选分类下暂无快照"}
        </div>
      ) : (
        <div className="mt-3 flex gap-3 overflow-x-auto pb-1">
          {visibleSnapshots.map((snap) => {
            const url = dataUrls[snap.id];
            const meta = formatStarSnapshotNote(snap.routeName);
            const isShiny = meta.kind === "shiny";
            const isReporting = reportingId === snap.id;
            return (
              <div
                key={snap.id}
                className="group w-[224px] shrink-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] overflow-hidden text-left hover:border-[var(--star-border)] transition-colors flex flex-col"
              >
                <button
                  type="button"
                  onClick={() => url && setModal(snap)}
                  title="点击放大查看"
                  className="relative w-full h-[118px] bg-[#101622] flex items-center justify-center overflow-hidden cursor-pointer"
                >
                  {url ? (
                    <img src={url} alt={`${regionLabel(snap.region)} 星彩地图快照`} className="w-full h-full object-cover group-hover:scale-[1.03] transition-transform" />
                  ) : (
                    <span className="text-[11.5px] text-[var(--text-muted)]">
                      {failed[snap.id] ? "快照文件不可用" : loading ? "正在读取..." : "暂无预览"}
                    </span>
                  )}
                  <span className="absolute top-1.5 left-1.5 px-2 py-0.5 rounded-full bg-black/65 text-[11px] font-medium text-[#FFE08A]">
                    {regionLabel(snap.region)} · {snap.markerCount} 处星彩
                  </span>
                  <span
                    className="absolute bottom-1.5 left-1.5 px-2 py-0.5 rounded-full text-[10.5px] font-semibold"
                    style={
                      isShiny
                        ? { backgroundColor: "rgba(245, 158, 11, 0.92)", color: "#111827" }
                        : { backgroundColor: "rgba(99, 102, 241, 0.88)", color: "#FFFFFF" }
                    }
                  >
                    {meta.badge}
                  </span>
                  {url && (
                    <span className="absolute top-1.5 right-1.5 w-6 h-6 rounded-lg bg-black/60 text-white flex items-center justify-center opacity-0 group-hover:opacity-100 transition-opacity">
                      <Maximize2 size={13} />
                    </span>
                  )}
                </button>
                <div className="px-2.5 py-2 flex items-end justify-between gap-1.5">
                  <div className="min-w-0">
                    <div className="text-[12px] font-medium text-[var(--text-primary)] truncate" title={meta.note}>
                      {meta.note}
                    </div>
                    <div className="mt-0.5 text-[11px] text-[var(--text-muted)] tabular">
                      {displayTime(snap.createdAt)}
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={isReporting}
                    onClick={() => void handleReportFalsePositive(snap)}
                    title="标记为误报：删除此条记录并加入负样本强化该区域与同类画面识别"
                    className="shrink-0 h-6.5 px-2 rounded-md border border-[var(--danger)]/40 bg-[var(--danger-soft,rgba(239,68,68,0.08))] text-[11px] font-semibold text-[var(--danger)] hover:bg-[var(--danger)] hover:text-white inline-flex items-center gap-1 cursor-pointer disabled:opacity-50 transition-colors"
                  >
                    <ShieldAlert size={11} />
                    {isReporting ? "处理中" : "误报"}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {modal && dataUrls[modal.id] && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="星彩地图快照高清预览"
          onClick={() => setModal(null)}
          className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-6"
        >
          <div className="relative max-w-[94vw] max-h-[92vh] flex flex-col items-center gap-2" onClick={(e) => e.stopPropagation()}>
            <img
              src={dataUrls[modal.id]}
              alt={`${regionLabel(modal.region)} 星彩地图快照`}
              className="max-w-[92vw] max-h-[82vh] rounded-xl shadow-2xl border border-white/20 object-contain"
            />
            <div className="flex flex-wrap items-center justify-center gap-2">
              <div className="text-[12.5px] text-[#E2E8F0] bg-black/55 px-3 py-1 rounded-full">
                {modal.gameDay} · {formatStarSnapshotNote(modal.routeName).note} · {regionLabel(modal.region)} · 发现 {modal.markerCount} 处星彩 · 保存于 {displayTime(modal.createdAt)}
              </div>
              <button
                type="button"
                disabled={reportingId === modal.id}
                onClick={() => void handleReportFalsePositive(modal)}
                className="h-8 px-3.5 rounded-full bg-red-600 hover:bg-red-500 text-white text-[12.5px] font-semibold inline-flex items-center gap-1.5 shadow-lg cursor-pointer disabled:opacity-50"
              >
                <ShieldAlert size={14} />
                {reportingId === modal.id ? "正在强化..." : "标记误报并强化识别"}
              </button>
            </div>
            <button
              type="button"
              onClick={() => setModal(null)}
              aria-label="关闭预览"
              className="absolute -top-3 -right-3 w-9 h-9 rounded-full bg-white text-slate-900 shadow-lg flex items-center justify-center hover:bg-slate-200 cursor-pointer"
            >
              <X size={18} />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
