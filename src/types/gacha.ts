export type GachaCategoryCode = 1 | 2 | 8 | 9 | 10;

export interface GachaCategoryMeta {
  code: GachaCategoryCode;
  name: string;
  shortName: string;
  pityLimit: number;
  expectedPity: number;
  kindLabel: string;
}

export const GACHA_CATEGORIES: GachaCategoryMeta[] = [
  { code: 1, name: "弦定观测", shortName: "角色限定", pityLimit: 90, expectedPity: 58.3, kindLabel: "角色 UP" },
  { code: 2, name: "羁点观测", shortName: "灵子限定", pityLimit: 90, expectedPity: 58.3, kindLabel: "灵子 UP" },
  { code: 9, name: "角色常驻", shortName: "角色常驻", pityLimit: 90, expectedPity: 58.3, kindLabel: "常驻池" },
  { code: 10, name: "灵子常驻", shortName: "灵子常驻", pityLimit: 90, expectedPity: 58.3, kindLabel: "常驻池" },
  { code: 8, name: "新手观测", shortName: "新手池", pityLimit: 50, expectedPity: 25, kindLabel: "新手优惠" },
];

export const CATEGORY_NAME_MAP: Record<number, string> = {
  1: "弦定观测",
  2: "羁点观测",
  8: "新手观测",
  9: "角色常驻",
  10: "灵子常驻",
};

export interface GachaRecord {
  uid: string;
  recordId: string;
  rewardIndex: number;
  gachaType: number;
  poolId: number;
  poolName: string;
  itemType: number; // 1 = 角色, 9 = 灵子
  itemId: number;
  itemName: string;
  stars: number; // 3 / 4 / 5
  pulledAtUnix: number;
  displayTimeUtc8: string;
  source: string;
}

export interface GachaAccountSummary {
  uid: string;
  totalCount: number;
  fiveStarCount: number;
  latestTimeUtc8: string | null;
}

export interface GachaImportResult {
  uid: string;
  inserted: number;
  skipped: number;
  totalInAccount: number;
}

export interface LocalBackupFile {
  fileName: string;
  fullPath: string;
  sizeBytes: number;
  modifiedAt: string;
}

export interface GachaHelperInfo {
  installed: boolean;
  exePath: string;
  backupDir: string;
}

export interface GachaOcrStatus {
  running: boolean;
  state: string;
  page: number;
  collected: number;
  message: string;
}

export interface FiveStarPull {
  recordId: string;
  rewardIndex: number;
  itemId: number;
  itemName: string;
  itemType: number;
  poolName: string;
  gachaType: number;
  pityUsed: number;
  pullNumber: number;
  displayTimeUtc8: string;
}

export interface LuckTitleBadge {
  title: string;
  subtitle: string;
  color: string;
  bg: string;
  border: string;
}

export interface PoolAnalysis {
  category: GachaCategoryMeta;
  totalPulls: number;
  fiveStarCount: number;
  fourStarCount: number;
  threeStarCount: number;
  fiveStarRate: number;
  fourStarRate: number;
  currentPity: number;
  remainingToHardPity: number;
  avgFiveStarPity: number | null;
  expectedFiveStarPity: number;
  expectedFiveStarCount: number;
  minFiveStarPity: number | null;
  maxFiveStarPity: number | null;
  luckTitle: LuckTitleBadge;
  fiveStarHistory: FiveStarPull[];
}

export interface GachaOverviewAnalysis {
  totalPulls: number;
  fiveStarCount: number;
  fourStarCount: number;
  threeStarCount: number;
  overallFiveStarRate: number;
  overallAvgFiveStarPity: number | null;
  overallExpectedFiveStarPity: number;
  overallExpectedFiveStarCount: number;
  overallLuckTitle: LuckTitleBadge;
  pools: PoolAnalysis[];
  allFiveStarsChrono: FiveStarPull[];
}
