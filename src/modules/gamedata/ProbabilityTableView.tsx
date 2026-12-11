import { useMemo } from "react";
import type { ProbabilityTable } from "@/data/probability";
import {
  dividerRowSet,
  filterRowEntries,
  isPercentCell,
  mergeRepeatedCells,
  splitTable,
} from "@/utils/probabilityTable";

interface ProbabilityTableViewProps {
  table: ProbabilityTable;
  /** 行过滤关键词（只过滤表体，表头不动） */
  keyword?: string;
  /** 由外层统一滚动时使用：不自己撑满高度、不使用 sticky 表头 */
  embedded?: boolean;
}

/**
 * 官方概率表是 Excel 直接粘出来的宽表：表头多行、colspan 重复、还夹着分组标题行。
 * 这里统一按「多行表头 + 表体（含分组行）」渲染，避免每张表写一套。
 */
export function ProbabilityTableView({ table, keyword = "", embedded = false }: ProbabilityTableViewProps) {
  const { header, body } = useMemo(() => splitTable(table), [table]);
  const dividerRows = useMemo(() => dividerRowSet(table, header.length), [table, header.length]);
  const visibleBody = useMemo(() => filterRowEntries(body, keyword), [body, keyword]);
  const columnCount = useMemo(
    () => Math.max(1, ...table.rows.map((row) => row.length)),
    [table.rows],
  );

  if (table.rows.length === 0) {
    return <div className="p-4 text-[13px] text-[var(--text-muted)]">该表暂无数据</div>;
  }

  return (
    <div
      className={`rounded-xl border border-[var(--border-subtle)] ${
        embedded ? "overflow-visible" : "h-full min-h-0 overflow-auto"
      }`}
    >
      {table.title && (
        <div
          className={`${
            embedded ? "" : "sticky top-0 z-20"
          } px-2.5 py-1.5 text-[12px] font-semibold text-[var(--text-primary)] border-b border-[var(--border-subtle)]`}
          style={{ backgroundColor: "var(--bg-active)" }}
        >
          {table.title}
        </div>
      )}
      <table className="w-full border-collapse text-[12.5px]">
        <thead className={embedded ? "" : "sticky top-0 z-10"}>
          {header.map((row, rowIndex) => {
            const merged = mergeRepeatedCells(row);
            const above = rowIndex > 0 ? mergeRepeatedCells(header[rowIndex - 1]) : [];
            return (
              <tr key={`h-${rowIndex}`} style={{ backgroundColor: "var(--bg-elevated)" }}>
                {merged.map((cell) => {
                  // rowspan 展开会让上一行的表头在本行重复，重复的不再写字
                  const repeated = above.some(
                    (prev) => prev.startCol === cell.startCol && prev.text === cell.text,
                  );
                  return (
                    <th
                      key={`h-${rowIndex}-${cell.startCol}`}
                      colSpan={cell.span}
                      className="px-2.5 py-2 text-center align-middle font-semibold text-[var(--text-primary)] border-b border-[var(--border-subtle)] whitespace-pre-wrap"
                    >
                      {repeated ? null : cell.text}
                    </th>
                  );
                })}
              </tr>
            );
          })}
        </thead>
        <tbody>
          {visibleBody.length === 0 && (
            <tr>
              <td
                colSpan={columnCount}
                className="px-3 py-6 text-center text-[13px] text-[var(--text-muted)]"
              >
                没有匹配「{keyword}」的行
              </td>
            </tr>
          )}
          {visibleBody.map(({ row, index: absoluteIndex }) => {
            // 表头 rowspan 会延续到第一行数据里，重复的标签不再渲染
            const headerTail = header.length > 0 ? mergeRepeatedCells(header[header.length - 1]) : [];
            const repeatHeaderCell = (startCol: number, text: string) =>
              absoluteIndex === header.length &&
              headerTail.some((cell) => cell.startCol === startCol && cell.text === text);
            if (dividerRows.has(absoluteIndex)) {
              const label = [...new Set(row.filter((cell) => cell.trim()))].join(" · ");
              return (
                <tr
                  key={`d-${absoluteIndex}`}
                  style={{ backgroundColor: "var(--accent-soft)" }}
                  className="border-b border-[var(--border-subtle)]"
                >
                  <td
                    colSpan={columnCount}
                    className="px-2.5 py-1.5 font-semibold text-[12px] text-[var(--accent)]"
                  >
                    {label}
                  </td>
                </tr>
              );
            }
            return (
              <tr
                key={`r-${absoluteIndex}`}
                className="border-b border-[var(--border-subtle)] last:border-b-0 hover:bg-[var(--bg-hover)]"
              >
                {mergeRepeatedCells(row).map((cell) => {
                  const isRepeat = repeatHeaderCell(cell.startCol, cell.text);
                  const percent = isPercentCell(cell.text);
                  return (
                    <td
                      key={`r-${absoluteIndex}-${cell.startCol}`}
                      colSpan={cell.span}
                      className={`px-3 py-2 align-middle whitespace-pre-wrap ${
                        percent
                          ? "text-right tabular text-[var(--text-primary)]"
                          : "text-left text-[var(--text-primary)]"
                      }`}
                    >
                      {isRepeat ? (
                        <span className="text-[var(--text-muted)]">—</span>
                      ) : (
                        cell.text || <span className="text-[var(--text-muted)]">—</span>
                      )}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
