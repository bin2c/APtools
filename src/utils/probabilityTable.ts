import type { ProbabilityTable } from "@/data/probability";

export const PERCENT_PATTERN = /\d+(?:\.\d+)?\s*%/;

/** 百分比单元格（用于右对齐、等宽数字） */
export function isPercentCell(cell: string): boolean {
  return PERCENT_PATTERN.test(cell ?? "");
}

/**
 * 表体里的「小标题行」：整行没有任何百分比，通常是合并单元格堆出来的分组名
 * （例：观察概率表里的「선택 가능한 5 성 영자」、工作能力值表里的「월드 레벨 1」）。
 */
export function isDividerRow(row: string[]): boolean {
  if (row.length === 0) return false;
  if (row.some((cell) => isPercentCell(cell))) return false;
  return row.some((cell) => cell.trim().length > 0);
}

/** 表头行数安全夹取：数据缺字段 / 坏值时不会把整张表当表头 */
export function clampHeaderRowCount(table: ProbabilityTable): number {
  const total = table.rows.length;
  if (total === 0) return 0;
  const raw = Number.isFinite(table.headerRowCount) ? Math.floor(table.headerRowCount) : 1;
  return Math.min(Math.max(0, raw), total - 1);
}

export function splitTable(table: ProbabilityTable): { header: string[][]; body: string[][] } {
  const headCount = clampHeaderRowCount(table);
  return {
    header: table.rows.slice(0, headCount),
    body: table.rows.slice(headCount),
  };
}

export interface MergedCell {
  text: string;
  span: number;
  /** 合并后在原始行里的起始列（取表头中文对照要用） */
  startCol: number;
}

/**
 * 官方表格是 Excel 直接粘进 HTML 的，colspan 展开后同一段文字会重复出现在多列里。
 * 合并相邻同文单元格，渲染时不至于满屏重复。
 */
export function mergeRepeatedCells(row: string[]): MergedCell[] {
  const out: MergedCell[] = [];
  let col = 0;
  for (const cell of row) {
    const last = out[out.length - 1];
    if (last && last.text === cell) {
      last.span += 1;
    } else {
      out.push({ text: cell, span: 1, startCol: col });
    }
    col += 1;
  }
  return out;
}

/** 表头单元格的中文对照（没有就返回空串，UI 只显示韩文） */
export function headerZhAt(table: ProbabilityTable, rowIndex: number, colIndex: number): string {
  const row = table.headerZh?.[rowIndex];
  if (!row) return "";
  return row[colIndex] ?? "";
}

/**
 * 分组标题行：优先用抓取时记录的 dividerRows（官方表格里一格撑满整行）；
 * 老数据没有这个字段时退回「整行没有百分比」的启发式判断。
 */
export function dividerRowSet(table: ProbabilityTable, bodyStart: number): Set<number> {
  if (Array.isArray(table.dividerRows)) {
    return new Set(table.dividerRows);
  }
  const out = new Set<number>();
  table.rows.slice(bodyStart).forEach((row, index) => {
    if (isDividerRow(row)) out.add(bodyStart + index);
  });
  return out;
}

/** 行内过滤：任一单元格包含关键词即保留；空关键词保留全部。返回带原始下标的条目，供分组行判读。 */
export function filterRowEntries(
  rows: string[][],
  keyword: string,
): Array<{ row: string[]; index: number }> {
  const kw = keyword.trim().toLowerCase();
  const entries = rows.map((row, index) => ({ row, index }));
  if (!kw) return entries;
  return entries.filter((entry) =>
    entry.row.some((cell) => cell.toLowerCase().includes(kw)),
  );
}
