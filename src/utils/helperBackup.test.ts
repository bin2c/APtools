import { describe, expect, it } from "vitest";
import { pickNewBackup, snapshotBackups } from "./helperBackup";
import type { LocalBackupFile } from "@/types/gacha";

const file = (fileName: string, modifiedAt: string, sizeBytes = 100): LocalBackupFile => ({
  fileName,
  fullPath: `C:/backups/${fileName}`,
  sizeBytes,
  modifiedAt,
});

describe("helperBackup", () => {
  it("返回新增或改写的最新备份", () => {
    const before = snapshotBackups([file("a.json", "2026-12-01 10:00:00", 100)]);
    const after = [
      file("a.json", "2026-12-01 10:00:00", 100),
      file("b.json", "2026-12-13 09:00:00", 200),
      file("c.json", "2026-12-13 10:00:00", 300),
    ];
    expect(pickNewBackup(before, after)?.fileName).toBe("c.json");
  });

  it("同一文件被改写也算新备份", () => {
    const before = snapshotBackups([file("a.json", "2026-12-01 10:00:00", 100)]);
    const after = [file("a.json", "2026-12-01 10:00:00", 500)];
    expect(pickNewBackup(before, after)?.fileName).toBe("a.json");
  });

  it("没有变化时返回 null", () => {
    const list = [file("a.json", "2026-12-01 10:00:00", 100)];
    expect(pickNewBackup(snapshotBackups(list), list)).toBeNull();
  });
});
