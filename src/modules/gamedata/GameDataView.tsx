import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  ChevronDown,
  Database,
  ExternalLink,
  FileSpreadsheet,
  Grid2x2,
  Loader2,
  Paperclip,
  RefreshCw,
  Search,
  Table2,
} from "lucide-react";
import { openUrl } from "@tauri-apps/plugin-opener";
import {
  loadProbabilityData,
  sectionRowCount,
  sectionTitle,
  pageTitle,
  type ProbabilityData,
  type ProbabilityPage,
  type ProbabilitySection,
} from "@/data/probability";
import { isTauriRuntime } from "@/services/nativeBridge";
import { ProbabilityTableView } from "@/modules/gamedata/ProbabilityTableView";
import { AttributeChartPanel } from "@/modules/gamedata/AttributeChartPanel";

function openExternal(url: string) {
  const trimmed = (url ?? "").trim();
  if (!trimmed) return;
  if (isTauriRuntime()) {
    void openUrl(trimmed);
  } else {
    window.open(trimmed, "_blank", "noopener,noreferrer");
  }
}

type DataTab = "attribute" | "probability";

const SECTION_LABELS: Record<string, string> = {
  gacha: "1",
  starlink: "2",
  stats: "3",
  egg: "4",
  echo: "5",
};

export function GameDataView() {
  const [tab, setTab] = useState<DataTab>("attribute");
  const [data, setData] = useState<ProbabilityData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeSectionId, setActiveSectionId] = useState<string>("gacha");
  const [activePageId, setActivePageId] = useState<string | null>(null);
  const [keyword, setKeyword] = useState("");
  const [notesOpen, setNotesOpen] = useState(false);

  const load = useMemo(
    () => async () => {
      setLoading(true);
      setError(null);
      try {
        const next = await loadProbabilityData();
        setData(next);
        setActiveSectionId((prev) =>
          next.sections.some((s) => s.id === prev) ? prev : next.sections[0]?.id ?? "gacha",
        );
      } catch (err) {
        setError(String(err instanceof Error ? err.message : err));
      } finally {
        setLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    if (tab === "probability" && !data && !loading && !error) {
      void load();
    }
  }, [tab, data, loading, error, load]);

  const activeSection: ProbabilitySection | null = useMemo(() => {
    if (!data) return null;
    return data.sections.find((s) => s.id === activeSectionId) ?? data.sections[0] ?? null;
  }, [data, activeSectionId]);

  const activePage: ProbabilityPage | null = useMemo(() => {
    if (!activeSection) return null;
    return activeSection.pages.find((p) => p.id === activePageId) ?? activeSection.pages[0] ?? null;
  }, [activeSection, activePageId]);

  const handleSelectSection = (id: string) => {
    setActiveSectionId(id);
    setActivePageId(null);
    setKeyword("");
    setNotesOpen(false);
  };

  const handleSelectPage = (id: string) => {
    setActivePageId(id);
    setKeyword("");
    setNotesOpen(false);
  };

  const pageRows = activePage?.tables[0]?.rows.length ?? 0;
  const showFilter = pageRows > 40;

  return (
    <div className="h-full w-full flex flex-col overflow-hidden bg-[var(--bg-canvas)] px-6 py-5 gap-4">
      {/* 顶部标题 */}
      <div className="shrink-0 flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-subtle)] pb-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-[var(--bg-active)] border border-[var(--border-subtle)] flex items-center justify-center text-[var(--accent)]">
            <Database size={20} />
          </div>
          <div>
            <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-tight">
              游戏数据
            </h1>
            <p className="text-[13px] text-[var(--text-secondary)] mt-0.5">
              属性克制关系图 + 韩网概率公示（观测 / 星链 / 能力值 / 蛋孵化 / 回声 5 个板块）
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {data && (
            <span className="text-[12px] text-[var(--text-muted)]">
              抓取于 {data.generatedAt}
            </span>
          )}
          <button
            type="button"
            onClick={() => openExternal("https://azurpromilia.nexon.com/support/probability")}
            className="h-9 px-3.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] hover:bg-[var(--bg-elevated)] text-[13px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer"
          >
            <ExternalLink size={14} />
            概率公示官网
          </button>
        </div>
      </div>

      {/* 模块内 tab */}
      <div className="shrink-0 flex items-center gap-1.5">
        {(
          [
            { id: "attribute", label: "属性克制", icon: Grid2x2 },
            { id: "probability", label: "概率公示", icon: Table2 },
          ] as const
        ).map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className={`h-8 px-3.5 rounded-lg border text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer ${
                active
                  ? "bg-[var(--accent)] text-[var(--accent-fg)] border-[var(--accent)]"
                  : "bg-[var(--bg-panel)] text-[var(--text-secondary)] border-[var(--border-subtle)] hover:text-[var(--text-primary)]"
              }`}
            >
              <Icon size={14} />
              <span>{item.label}</span>
            </button>
          );
        })}
      </div>

      {tab === "attribute" && <AttributeChartPanel />}

      {tab === "probability" && (
        <div className="flex-1 min-h-0 flex flex-col gap-3">
          {loading && (
            <div className="flex-1 flex flex-col items-center justify-center gap-2 text-[13px] text-[var(--text-muted)]">
              <Loader2 size={20} className="animate-spin" />
              正在读取概率表…
            </div>
          )}

          {error && !loading && (
            <div
              className="rounded-xl border px-4 py-3 flex items-start gap-2.5 text-[13px]"
              style={{ borderColor: "var(--danger)", backgroundColor: "var(--danger-soft)" }}
            >
              <AlertCircle size={16} className="mt-0.5 shrink-0" style={{ color: "var(--danger)" }} />
              <div className="flex-1 min-w-0">
                <div className="font-semibold text-[var(--text-primary)]">概率数据读取失败</div>
                <div className="text-[var(--text-secondary)] mt-0.5 break-all">{error}</div>
                <div className="text-[12px] text-[var(--text-muted)] mt-1">
                  数据来自 public/probability.json，可用 tools/fetch_probability.py 重新抓取
                </div>
              </div>
              <button
                type="button"
                onClick={() => void load()}
                className="h-8 px-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[12.5px] font-medium inline-flex items-center gap-1.5 cursor-pointer shrink-0"
              >
                <RefreshCw size={13} />
                重试
              </button>
            </div>
          )}

          {!loading && !error && data && activeSection && (
            <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 gap-4 overflow-hidden">
              {/* 左：5 个板块 */}
              <aside className="lg:col-span-3 h-full rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] flex flex-col overflow-hidden shrink-0">
                <div className="px-3.5 py-2.5 border-b border-[var(--border-subtle)] text-[12px] font-semibold text-[var(--text-muted)] shrink-0">
                  概率板块（共 {data.sections.length} 个）
                </div>
                <div className="flex-1 min-h-0 overflow-y-auto p-2 space-y-1.5">
                  {data.sections.map((section) => {
                    const active = section.id === activeSection.id;
                    return (
                      <button
                        key={section.id}
                        type="button"
                        onClick={() => handleSelectSection(section.id)}
                        className={`w-full text-left rounded-xl border px-2.5 py-2 cursor-pointer ${
                          active ? "" : "hover:bg-[var(--bg-hover)]"
                        }`}
                        style={{
                          backgroundColor: active ? "var(--bg-active)" : "transparent",
                          borderColor: active ? "var(--accent)" : "var(--border-subtle)",
                        }}
                      >
                        <div className="flex items-start gap-2">
                          <span
                            className="w-5 h-5 rounded-md text-[11px] font-bold flex items-center justify-center shrink-0 mt-0.5"
                            style={{
                              backgroundColor: active ? "var(--accent)" : "var(--bg-elevated)",
                              color: active ? "var(--accent-fg)" : "var(--text-secondary)",
                            }}
                          >
                            {SECTION_LABELS[section.id] ?? "·"}
                          </span>
                          <span className="min-w-0">
                            <span className="block text-[13px] font-semibold text-[var(--text-primary)] leading-snug">
                              {sectionTitle(section)}
                            </span>
                            <span className="block text-[11px] text-[var(--text-muted)] leading-snug mt-0.5">
                              {section.titleKo}
                            </span>
                            <span className="block text-[11px] text-[var(--text-secondary)] mt-1 tabular">
                              {section.pages.length} 个明细页 · {sectionRowCount(section)} 行
                              {section.files.length > 0 ? ` · ${section.files.length} 个附件` : ""}
                            </span>
                          </span>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </aside>

              {/* 右：明细页 */}
              <section className="lg:col-span-9 h-full min-h-0 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] flex flex-col overflow-hidden">
                <div className="px-4 py-3 border-b border-[var(--border-subtle)] shrink-0 space-y-2.5">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h2 className="text-[15px] font-bold text-[var(--text-primary)] leading-snug">
                        {sectionTitle(activeSection)}
                      </h2>
                      <p className="text-[11.5px] text-[var(--text-muted)] mt-0.5">
                        {activeSection.titleKo}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => openExternal(activeSection.threadUrl)}
                      className="h-8 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[12px] font-medium text-[var(--text-secondary)] inline-flex items-center gap-1.5 cursor-pointer shrink-0"
                    >
                      <ExternalLink size={13} />
                      官方公告
                    </button>
                  </div>

                  {activeSection.tables.length > 0 && (
                    <ProbabilityTableView table={activeSection.tables[0]} />
                  )}

                  {activeSection.pages.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5">
                      {activeSection.pages.map((page) => {
                        const active = page.id === activePage?.id;
                        return (
                          <button
                            key={page.id}
                            type="button"
                            onClick={() => handleSelectPage(page.id)}
                            className={`h-7.5 px-2.5 rounded-lg border text-[12px] font-medium cursor-pointer ${
                              active
                                ? "bg-[var(--accent)] text-[var(--accent-fg)] border-[var(--accent)]"
                                : "bg-[var(--bg-elevated)] text-[var(--text-secondary)] border-[var(--border-subtle)] hover:text-[var(--text-primary)]"
                            }`}
                          >
                            {pageTitle(page)}
                          </button>
                        );
                      })}
                    </div>
                  )}

                  {activeSection.files.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 text-[12px]">
                      <span className="inline-flex items-center gap-1 text-[var(--text-muted)]">
                        <Paperclip size={12} />
                        官方附件
                      </span>
                      {activeSection.files.map((file) => (
                        <button
                          key={file.url}
                          type="button"
                          onClick={() => openExternal(file.url)}
                          className="h-7 px-2 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[11.5px] text-[var(--text-secondary)] inline-flex items-center gap-1 cursor-pointer"
                          title={file.nameKo}
                        >
                          <FileSpreadsheet size={12} />
                          <span className="max-w-[190px] truncate">{file.nameKo}</span>
                          {file.sizeKo && (
                            <span className="text-[var(--text-muted)]">{file.sizeKo}</span>
                          )}
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {activePage ? (
                  <>
                    <div className="px-4 py-2 flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] shrink-0">
                      <div className="min-w-0">
                        <span className="text-[13px] font-semibold text-[var(--text-primary)]">
                          {pageTitle(activePage)}
                        </span>
                        {activePage.titleZh && (
                          <span className="text-[11.5px] text-[var(--text-muted)] ml-2">
                            {activePage.titleKo}
                          </span>
                        )}
                        <span className="text-[11.5px] text-[var(--text-muted)] ml-2 tabular">
                          {activePage.rows} 行
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        {showFilter && (
                          <div className="relative">
                            <Search className="w-3.5 h-3.5 text-[var(--text-muted)] absolute left-2.5 top-1/2 -translate-y-1/2" />
                            <input
                              type="text"
                              value={keyword}
                              onChange={(event) => setKeyword(event.target.value)}
                              placeholder="筛行（角色名 / 概率）"
                              className="h-7.5 w-[190px] pl-8 pr-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[12px] text-[var(--text-primary)]"
                            />
                          </div>
                        )}
                        <button
                          type="button"
                          onClick={() => openExternal(activePage.url)}
                          className="h-7.5 px-2.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[11.5px] font-medium text-[var(--text-secondary)] inline-flex items-center gap-1 cursor-pointer"
                        >
                          <ExternalLink size={12} />
                          原文
                        </button>
                      </div>
                    </div>

                    <div className="flex-1 min-h-0 overflow-hidden px-4 py-3 flex flex-col gap-2.5">
                      <div className="flex-1 min-h-0 overflow-hidden">
                        <ProbabilityTableView
                          table={activePage.tables[0]}
                          keyword={keyword}
                        />
                      </div>

                      {activePage.notes.length > 0 && (
                        <div className="shrink-0">
                          <button
                            type="button"
                            onClick={() => setNotesOpen((prev) => !prev)}
                            className="h-7 px-2 rounded-md text-[12px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] inline-flex items-center gap-1 cursor-pointer"
                          >
                            <ChevronDown
                              size={13}
                              className={notesOpen ? "rotate-180 transition-transform" : "transition-transform"}
                            />
                            官方说明（韩文原文，{activePage.notes.length} 条）
                          </button>
                          {notesOpen && (
                            <ul className="mt-1 max-h-[150px] overflow-y-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 space-y-1.5 text-[11.5px] text-[var(--text-secondary)] leading-relaxed select-text">
                              {activePage.notes.map((note, index) => (
                                <li key={`${index}-${note.ko.slice(0, 12)}`} className="flex gap-1.5">
                                  <span className="text-[var(--text-muted)] shrink-0">{index + 1}.</span>
                                  <span className="min-w-0">
                                    {note.zh && (
                                      <span className="block text-[var(--text-primary)]">{note.zh}</span>
                                    )}
                                    <span className="block">{note.ko}</span>
                                  </span>
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      )}
                    </div>
                  </>
                ) : (
                  <div className="flex-1 flex items-center justify-center text-[13px] text-[var(--text-muted)]">
                    该板块暂无可展开的明细页（详见官方公告或附件）
                  </div>
                )}
              </section>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
