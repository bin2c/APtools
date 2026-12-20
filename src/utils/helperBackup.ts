import type { LocalBackupFile } from "@/types/gacha";

export type BackupSnapshot = Record<string, string>;

/** 记录当前备份集合，用于判断小助手是否生成了新文件/新写入。 */
export function snapshotBackups(list: LocalBackupFile[]): BackupSnapshot {
  return Object.fromEntries(
    list.map((b) => [b.fileName, `${b.modifiedAt}|${b.sizeBytes}`]),
  );
}

/** 选出相对于快照新增或改写的备份，按修改时间从新到旧。 */
export function pickNewBackup(
  before: BackupSnapshot,
  after: LocalBackupFile[],
): LocalBackupFile | null {
  const changed = after.filter(
    (b) => before[b.fileName] !== `${b.modifiedAt}|${b.sizeBytes}`,
  );
  changed.sort((a, b) => b.modifiedAt.localeCompare(a.modifiedAt));
  return changed[0] ?? null;
}
