import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Copy,
  MapPin,
  Save,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import type { AutomationRegion, AutomationRoute } from "@/types/automation";
import {
  buildAiFixPrompt,
  buildAiRoutePrompt,
  parseAiRouteResponse,
} from "./aiRouteCodec";
import { RouteMapPreview } from "./RouteMapPreview";
import { CANVAS_SIZE } from "./routeEditorMath";
import { routeSegments } from "./routeV2Codec";
import { countRouteWaypoints, REGION_NAME_MAP } from "./subRouteCatalog";
import { findBeaconLabel, useTeleportCatalog } from "./teleportCatalog";

export interface AiRouteModalProps {
  open: boolean;
  defaultRegion: AutomationRegion;
  defaultKind: "route" | "shiny";
  existingRoutes: AutomationRoute[];
  onClose: () => void;
  onImportRoutes: (routes: AutomationRoute[]) => Promise<void> | void;
  notify: (msg: string) => void;
}

const REGIONS: Array<{ id: AutomationRegion; label: string }> = [
  { id: "xysg", label: "新芽山谷" },
  { id: "fls", label: "弗利斯" },
  { id: "xll", label: "夏露露村" },
];

export function AiRouteModal({
  open,
  defaultRegion,
  defaultKind,
  existingRoutes,
  onClose,
  onImportRoutes,
  notify,
}: AiRouteModalProps) {
  const teleportCatalog = useTeleportCatalog();
  const [region, setRegion] = useState<AutomationRegion>(defaultRegion);
  const [kind, setKind] = useState<"route" | "shiny">(defaultKind);
  const [userGoal, setUserGoal] = useState("");
  const [pinnedPoints, setPinnedPoints] = useState<Array<{ x: number; y: number }>>([]);
  const [rawReply, setRawReply] = useState("");
  const [copiedPrompt, setCopiedPrompt] = useState(false);
  const [showPromptPreview, setShowPromptPreview] = useState(false);
  const [saving, setSaving] = useState(false);
  const [mapImg, setMapImg] = useState<HTMLImageElement | null>(null);
  const pickerCanvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    if (!open) return;
    setRegion(defaultRegion);
    setKind(defaultKind);
  }, [defaultKind, defaultRegion, open]);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    const img = new Image();
    img.onload = () => {
      if (alive) setMapImg(img);
    };
    img.onerror = () => {
      if (alive) setMapImg(null);
    };
    img.src = `/map-assets/overview/${region}.webp`;
    return () => {
      alive = false;
    };
  }, [open, region]);

  const regionTeleports = useMemo(() => teleportCatalog[region] ?? [], [region, teleportCatalog]);
  const existingIds = useMemo(() => existingRoutes.map((r) => r.id), [existingRoutes]);

  const promptText = useMemo(
    () =>
      buildAiRoutePrompt({
        region,
        kind,
        userGoal,
        teleports: regionTeleports,
        pinnedPoints,
      }),
    [kind, pinnedPoints, region, regionTeleports, userGoal],
  );

  const parsed = useMemo(() => {
    if (!rawReply.trim()) return null;
    return parseAiRouteResponse(rawReply, {
      teleportsByRegion: teleportCatalog,
      existingIds,
      fallbackRegion: region,
      fallbackKind: kind,
    });
  }, [existingIds, kind, rawReply, region, teleportCatalog]);

  const primaryRoute = parsed?.routes[0] ?? null;

  // Draw clickable coordinate picker map when no parsed route is previewing yet
  useEffect(() => {
    if (!open || primaryRoute) return;
    const canvas = pickerCanvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const size = 420;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.round(size * dpr);
    canvas.height = Math.round(size * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    ctx.fillStyle = "#0f172a";
    ctx.fillRect(0, 0, size, size);
    if (mapImg) {
      ctx.drawImage(mapImg, 0, 0, size, size);
    }

    // Draw teleport beacons
    for (const tp of regionTeleports) {
      const px = (tp.x / CANVAS_SIZE) * size;
      const py = (tp.y / CANVAS_SIZE) * size;
      ctx.beginPath();
      ctx.arc(px, py, 4.5, 0, Math.PI * 2);
      ctx.fillStyle = "#38bdf8";
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = "#0f172a";
      ctx.stroke();
    }

    // Draw user-picked reference polyline & numbered pins
    if (pinnedPoints.length >= 2) {
      ctx.save();
      ctx.strokeStyle = "rgba(15,23,42,0.78)";
      ctx.lineWidth = 5;
      ctx.beginPath();
      pinnedPoints.forEach((pt, idx) => {
        const px = (pt.x / CANVAS_SIZE) * size;
        const py = (pt.y / CANVAS_SIZE) * size;
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.stroke();
      ctx.strokeStyle = "#f59e0b";
      ctx.lineWidth = 2.6;
      ctx.setLineDash([6, 4]);
      ctx.stroke();
      ctx.restore();
    }
    pinnedPoints.forEach((pt, idx) => {
      const px = (pt.x / CANVAS_SIZE) * size;
      const py = (pt.y / CANVAS_SIZE) * size;
      ctx.beginPath();
      ctx.arc(px, py, 8, 0, Math.PI * 2);
      ctx.fillStyle = "#f59e0b";
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = "#0f172a";
      ctx.stroke();
      ctx.fillStyle = "#0f172a";
      ctx.font = "bold 10px sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(String(idx + 1), px, py + 0.5);
    });
  }, [mapImg, open, pinnedPoints, primaryRoute, regionTeleports]);

  if (!open) return null;

  const handleCopyPrompt = async () => {
    try {
      await navigator.clipboard.writeText(promptText);
      setCopiedPrompt(true);
      notify("已复制 AI 路线规范与本区真实传送点坐标，直接粘贴给任意 AI 即可");
      window.setTimeout(() => setCopiedPrompt(false), 2000);
    } catch {
      notify("复制失败，请展开提示词手动复制");
      setShowPromptPreview(true);
    }
  };

  const handleCopyFix = async () => {
    if (!parsed?.error) return;
    try {
      await navigator.clipboard.writeText(buildAiFixPrompt(parsed.error));
      notify("已复制纠错提示，直接发回给 AI 修正即可");
    } catch {
      notify("复制纠错提示失败");
    }
  };

  const handleCopyNormalizedJson = async () => {
    if (!parsed || parsed.routes.length === 0) return;
    try {
      const payload = parsed.routes.length === 1 ? parsed.routes[0] : { routes: parsed.routes };
      await navigator.clipboard.writeText(JSON.stringify(payload, null, 2));
      notify("已复制标准路线 JSON，可直接分享给其他玩家");
    } catch {
      notify("复制失败");
    }
  };

  const handleSave = async () => {
    if (!parsed || parsed.routes.length === 0 || saving) return;
    setSaving(true);
    try {
      await onImportRoutes(parsed.routes);
      setRawReply("");
      setPinnedPoints([]);
      onClose();
    } finally {
      setSaving(false);
    }
  };

  const handleMapClick = (event: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const x = Math.round(((event.clientX - rect.left) / rect.width) * CANVAS_SIZE * 10) / 10;
    const y = Math.round(((event.clientY - rect.top) / rect.height) * CANVAS_SIZE * 10) / 10;
    setPinnedPoints((prev) => [
      ...prev.slice(-11),
      { x: Math.max(0, Math.min(CANVAS_SIZE, x)), y: Math.max(0, Math.min(CANVAS_SIZE, y)) },
    ]);
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-xs p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-[1040px] max-h-[88vh] rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-panel)] shadow-2xl flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-5 py-3.5 border-b border-[var(--border-subtle)] flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <Sparkles className="w-5 h-5 text-[var(--accent)] shrink-0" />
            <div className="min-w-0">
              <h2 className="text-[16px] font-bold text-[var(--text-primary)] truncate">
                AI 自定义路线
              </h2>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="w-8 h-8 rounded-lg border border-[var(--border-subtle)] flex items-center justify-center text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--accent)] cursor-pointer shrink-0"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body: Left 2-step form, Right interactive map */}
        <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 overflow-hidden">
          <div className="lg:col-span-7 p-5 overflow-y-auto space-y-4 border-r border-[var(--border-subtle)]">
            {/* Step 1 */}
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[13px] font-semibold text-[var(--text-primary)]">
                  第 1 步 · 生成提示词
                </span>
                <span className="text-[11px] text-[var(--text-muted)] tabular">
                  {regionTeleports.length} 个传送点
                </span>
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div className="space-y-1">
                  <span className="text-[11.5px] text-[var(--text-secondary)]">目标地图</span>
                  <div className="grid grid-cols-3 gap-1.5">
                    {REGIONS.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => {
                          setRegion(item.id);
                          setPinnedPoints([]);
                        }}
                        className={`h-8 rounded-lg border text-[12px] font-medium cursor-pointer ${
                          region === item.id
                            ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                            : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)]"
                        }`}
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="space-y-1">
                  <span className="text-[11.5px] text-[var(--text-secondary)]">路线用途</span>
                  <div className="grid grid-cols-2 gap-1.5">
                    <button
                      type="button"
                      onClick={() => setKind("route")}
                      className={`h-8 rounded-lg border text-[12px] font-medium cursor-pointer ${
                        kind === "route"
                          ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)]"
                      }`}
                    >
                      自动跑图 / 扫星彩
                    </button>
                    <button
                      type="button"
                      onClick={() => setKind("shiny")}
                      className={`h-8 rounded-lg border text-[12px] font-medium cursor-pointer ${
                        kind === "shiny"
                          ? "border-[var(--accent)] bg-[var(--bg-active)] text-[var(--accent)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)]"
                      }`}
                    >
                      自动刷闪 / 清怪
                    </button>
                  </div>
                </div>
              </div>

              <textarea
                rows={2}
                value={userGoal}
                onChange={(e) => setUserGoal(e.target.value)}
                placeholder="用大白话写下你的需求（可选），例如：从灰石遗迹起飞扫西区奇波，再传送幽湾白陵下坐骑清一圈怪..."
                className="w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2 text-[12.5px] text-[var(--text-primary)] resize-none focus:outline-none focus:border-[var(--accent)]"
              />

              {pinnedPoints.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span className="text-[var(--text-muted)] flex items-center gap-1">
                    <MapPin className="w-3 h-3 text-amber-400" />
                    已选参考坐标：
                  </span>
                  {pinnedPoints.map((pt, idx) => (
                    <span
                      key={`${pt.x}-${pt.y}-${idx}`}
                      className="px-2 py-0.5 rounded-full bg-amber-500/15 border border-amber-500/35 text-amber-300 tabular"
                    >
                      #{idx + 1} ({Math.round(pt.x)}, {Math.round(pt.y)})
                    </span>
                  ))}
                  <button
                    type="button"
                    onClick={() => setPinnedPoints([])}
                    className="ml-auto text-[11px] text-[var(--text-muted)] hover:text-[var(--danger)] flex items-center gap-0.5 cursor-pointer"
                  >
                    <Trash2 className="w-3 h-3" /> 清空点位
                  </button>
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => void handleCopyPrompt()}
                  className="h-9 px-4 rounded-xl text-[13px] font-semibold flex items-center gap-1.5 cursor-pointer"
                  style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
                >
                  {copiedPrompt ? <Check className="w-4 h-4" /> : <Copy className="w-4 h-4" />}
                  {copiedPrompt ? "已复制！去粘贴给任意 AI" : "一键复制规范发给任意 AI"}
                </button>
                <button
                  type="button"
                  onClick={() => setShowPromptPreview((v) => !v)}
                  className="h-9 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  {showPromptPreview ? "收起提示词" : "查看提示词内容"}
                </button>
              </div>

              {showPromptPreview && (
                <pre className="max-h-40 overflow-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-2.5 text-[11px] leading-relaxed text-[var(--text-secondary)] whitespace-pre-wrap">
                  {promptText}
                </pre>
              )}
            </div>

            {/* Step 2 */}
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3.5 space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[13px] font-semibold text-[var(--text-primary)]">
                  第 2 步 · 粘贴 AI 的完整回复（自动提取并校验）
                </span>
                {rawReply && (
                  <button
                    type="button"
                    onClick={() => setRawReply("")}
                    className="text-[11.5px] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    清空
                  </button>
                )}
              </div>

              <textarea
                rows={7}
                value={rawReply}
                onChange={(e) => setRawReply(e.target.value)}
                placeholder="直接把 AI 回复的整段内容（包含文字说明和 ```json ... ``` 代码块）粘贴到这里，支持自动匹配中文传送点名、补齐缺失字段并在右侧实时预览..."
                className="w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2 text-[12px] font-mono text-[var(--text-primary)] focus:outline-none focus:border-[var(--accent)]"
              />

              {parsed && parsed.error && (
                <div className="rounded-lg border border-[var(--danger)]/50 bg-[var(--danger)]/10 px-3 py-2.5 space-y-2">
                  <div className="flex items-start gap-2 text-[12px] text-[var(--danger)]">
                    <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                    <span>{parsed.error}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleCopyFix()}
                    className="h-7 px-2.5 rounded-md border border-[var(--danger)]/50 bg-[var(--bg-canvas)] text-[11.5px] font-medium text-[var(--text-primary)] hover:border-[var(--danger)] flex items-center gap-1 cursor-pointer"
                  >
                    <Copy className="w-3 h-3" /> 一键复制纠错提示发回 AI
                  </button>
                </div>
              )}

              {parsed && !parsed.error && primaryRoute && (
                <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2.5 space-y-1.5 text-[12px]">
                  <div className="flex items-center gap-2 font-semibold text-emerald-400">
                    <CheckCircle2 className="w-4 h-4 shrink-0" />
                    <span>
                      校验通过：共 {parsed.routes.length} 条路线 · 「{primaryRoute.name}」
                    </span>
                  </div>
                  <div className="text-[11.5px] text-[var(--text-secondary)] flex flex-wrap gap-x-3 gap-y-1">
                    <span>地图：{REGION_NAME_MAP[primaryRoute.region]}</span>
                    <span>类型：{primaryRoute.type === "shiny" ? "自动刷闪" : "自动跑图"}</span>
                    <span>
                      分段：{routeSegments(primaryRoute).length} 段 / {countRouteWaypoints(primaryRoute)} 路点
                    </span>
                    {primaryRoute.startTeleportId && (
                      <span>
                        起点：{findBeaconLabel(teleportCatalog, primaryRoute.region, primaryRoute.startTeleportId)}
                      </span>
                    )}
                  </div>
                  {parsed.notes.length > 0 && (
                    <ul className="text-[11px] text-[var(--text-muted)] list-disc list-inside space-y-0.5">
                      {parsed.notes.slice(0, 4).map((note, idx) => (
                        <li key={idx}>{note}</li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Right: Live Route Map Preview OR Click-to-Pick Reference Map */}
          <div className="lg:col-span-5 p-4 flex flex-col gap-2.5 bg-[var(--bg-canvas)] overflow-hidden">
            {primaryRoute ? (
              <div className="flex-1 min-h-0 flex flex-col">
                <RouteMapPreview
                  region={primaryRoute.region}
                  splitMode={false}
                  selectedSubRouteIds={[]}
                  routes={parsed?.routes ?? []}
                  singleRoute={primaryRoute}
                />
              </div>
            ) : (
              <div className="flex-1 min-h-0 flex flex-col gap-2">
                <div className="flex items-center justify-between text-[12px]">
                  <span className="font-semibold text-[var(--text-primary)]">
                    {REGION_NAME_MAP[region]} · 参考点
                  </span>
                </div>
                <div className="flex-1 min-h-0 flex items-center justify-center rounded-xl border border-[var(--border-subtle)] bg-[#0f172a] overflow-hidden p-2">
                  <canvas
                    ref={pickerCanvasRef}
                    onClick={handleMapClick}
                    className="max-w-full max-h-full aspect-square cursor-crosshair rounded-lg"
                  />
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Footer */}
        <div className="px-5 py-3 border-t border-[var(--border-subtle)] flex flex-wrap items-center justify-end gap-2 bg-[var(--bg-elevated)]">
          <div className="flex items-center gap-2">
            {primaryRoute && (
              <button
                type="button"
                onClick={() => void handleCopyNormalizedJson()}
                className="h-9 px-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[12.5px] font-medium text-[var(--text-primary)] hover:border-[var(--accent)] flex items-center gap-1.5 cursor-pointer"
              >
                <Copy className="w-3.5 h-3.5" /> 复制标准 JSON
              </button>
            )}
            <button
              type="button"
              disabled={!primaryRoute || saving}
              onClick={() => void handleSave()}
              className="h-9 px-4 rounded-xl text-[13px] font-semibold flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
              style={{ backgroundColor: "var(--accent)", color: "var(--accent-fg)" }}
            >
              <Save className="w-4 h-4" />
              {saving ? "保存中..." : "保存路线并立即选中"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
