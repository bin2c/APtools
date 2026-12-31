/** 韩网概率公示数据结构（数据由 tools/fetch_probability.py 抓取，运行时从 /probability.json 读取）。 */

export interface ProbabilityTable {
  /** 分段标题（官方一张表里叠了多段时用） */
  title?: string;
  /** 前 N 行是表头 */
  headerRowCount: number;
  /** 表头对应的中文对照，缺失的格子为空串；整表都没翻出来时为 null */
  headerZh: string[][] | null;
  /** 官方表格里「一格撑满整行」的分组标题行下标（相对 rows，不含表头） */
  dividerRows?: number[];
  rows: string[][];
}

export interface ProbabilityNote {
  ko: string;
  zh: string | null;
}

export interface ProbabilityPage {
  id: string;
  titleKo: string;
  titleZh: string | null;
  url: string;
  notes: ProbabilityNote[];
  tables: ProbabilityTable[];
  rows: number;
}

export interface ProbabilityFile {
  nameKo: string;
  sizeKo: string;
  url: string;
}

export interface ProbabilitySection {
  /** gacha / starlink / stats / egg / echo */
  id: string;
  threadId: string;
  titleKo: string;
  titleZh: string | null;
  threadUrl: string;
  tables: ProbabilityTable[];
  files: ProbabilityFile[];
  pages: ProbabilityPage[];
}

export interface ProbabilityData {
  generatedAt: string;
  generatedDate: string;
  source: string;
  sourceUrl: string;
  note: string;
  sections: ProbabilitySection[];
}

export const PROBABILITY_DATA_URL = "/probability.json";

let cached: ProbabilityData | null = null;

export async function loadProbabilityData(): Promise<ProbabilityData> {
  if (cached) return cached;
  const res = await fetch(PROBABILITY_DATA_URL, { cache: "no-cache" });
  if (!res.ok) {
    throw new Error(`读取概率数据失败（HTTP ${res.status}）`);
  }
  const data = (await res.json()) as ProbabilityData;
  if (!Array.isArray(data.sections) || data.sections.length === 0) {
    throw new Error("概率数据为空，请重新运行 tools/fetch_probability.py");
  }
  cached = data;
  return data;
}

/** 板块中文标题优先，缺翻译时退回韩文 */
export function sectionTitle(section: ProbabilitySection): string {
  return section.titleZh || section.titleKo;
}

export function pageTitle(page: ProbabilityPage): string {
  return page.titleZh || page.titleKo;
}

export function sectionRowCount(section: ProbabilitySection): number {
  return section.pages.reduce((acc, page) => acc + page.rows, 0);
}
