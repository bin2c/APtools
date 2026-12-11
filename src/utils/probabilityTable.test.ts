import { describe, expect, it } from "vitest";
import type { ProbabilityTable } from "@/data/probability";
import {
  clampHeaderRowCount,
  dividerRowSet,
  filterRowEntries,
  headerZhAt,
  isDividerRow,
  isPercentCell,
  mergeRepeatedCells,
  splitTable,
} from "./probabilityTable";

const TABLE: ProbabilityTable = {
  headerRowCount: 2,
  headerZh: [
    ["", "", "", ""],
    ["获取对象", "星级", "类型", "概率"],
  ],
  rows: [
    ["기본 확률", "기본 확률", "기본 확률", "기본 확률"],
    ["획득 대상", "등급", "유형", "확률"],
    ["도산소옥", "5 성", "캐릭터", "0.800000%"],
    ["메이플", "4 성", "캐릭터", "1.500000%"],
    ["선택 가능한 5 성 영자", "선택 가능한 5 성 영자", "선택 가능한 5 성 영자", "선택 가능한 5 성 영자"],
    ["노노", "4 성", "캐릭터", "0.187500%"],
  ],
};

describe("probabilityTable", () => {
  it("识别百分比单元格", () => {
    expect(isPercentCell("0.800000%")).toBe(true);
    expect(isPercentCell("12 %")).toBe(true);
    expect(isPercentCell("도산소옥")).toBe(false);
    expect(isPercentCell("")).toBe(false);
  });

  it("把没有百分比的行当分组小标题", () => {
    expect(isDividerRow(["선택 가능한 5 성 영자", "선택 가능한 5 성 영자"])).toBe(true);
    expect(isDividerRow(["노노", "4 성", "0.187500%"])).toBe(false);
    expect(isDividerRow(["", ""])).toBe(false);
  });

  it("表头行数越界时夹取，避免整张表被当表头", () => {
    expect(clampHeaderRowCount(TABLE)).toBe(2);
    expect(clampHeaderRowCount({ ...TABLE, headerRowCount: 99 })).toBe(TABLE.rows.length - 1);
    expect(clampHeaderRowCount({ ...TABLE, headerRowCount: -3 })).toBe(0);
    expect(clampHeaderRowCount({ ...TABLE, headerRowCount: Number.NaN })).toBe(1);
    expect(clampHeaderRowCount({ ...TABLE, rows: [] })).toBe(0);
  });

  it("按 headerRowCount 切表头与表体", () => {
    const { header, body } = splitTable(TABLE);
    expect(header).toHaveLength(2);
    expect(body).toHaveLength(4);
    expect(body[0][0]).toBe("도산소옥");
  });

  it("合并相邻同文单元格并记录起始列", () => {
    const merged = mergeRepeatedCells(["기본 확률", "기본 확률", "확률", "확률"]);
    expect(merged).toEqual([
      { text: "기본 확률", span: 2, startCol: 0 },
      { text: "확률", span: 2, startCol: 2 },
    ]);
  });

  it("表头中文对照按原始列取", () => {
    expect(headerZhAt(TABLE, 1, 0)).toBe("获取对象");
    expect(headerZhAt(TABLE, 1, 3)).toBe("概率");
    expect(headerZhAt(TABLE, 0, 1)).toBe("");
    expect(headerZhAt(TABLE, 9, 9)).toBe("");
    expect(headerZhAt({ ...TABLE, headerZh: null }, 1, 0)).toBe("");
  });

  it("按关键词过滤表体行，并保留原始行下标", () => {
    const { body } = splitTable(TABLE);
    expect(filterRowEntries(body, "")).toHaveLength(4);
    expect(filterRowEntries(body, "")[0].index).toBe(0);
    expect(filterRowEntries(body, "노노")).toEqual([
      { row: ["노노", "4 성", "캐릭터", "0.187500%"], index: 3 },
    ]);
    expect(filterRowEntries(body, "0.187")).toHaveLength(1);
    expect(filterRowEntries(body, "不存在")).toHaveLength(0);
  });

  it("优先用数据里的 dividerRows，缺字段时退回启发式", () => {
    const withFlags: ProbabilityTable = { ...TABLE, dividerRows: [2] };
    expect([...dividerRowSet(withFlags, 2)]).toEqual([2]);
    const legacy: ProbabilityTable = { ...TABLE, dividerRows: undefined };
    // TABLE 表体第 2 行是「선택 가능한 5 성 영자」重复整行，没有百分比
    expect([...dividerRowSet(legacy, 2)]).toEqual([4]);
    expect([...dividerRowSet({ ...TABLE, dividerRows: [] }, 2)]).toEqual([]);
  });
});
