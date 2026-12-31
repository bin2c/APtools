// Pure 8192-space map coordinates for random chest reference points (no third-party routes).
// Used in Route Editor's dedicated Random Chest page as visual reference pins for self-recording.

export type ChestRegionId = "xysg" | "fls";

export interface ChestCatalogPoint {
  id: string;
  index: number;
  region: ChestRegionId;
  cx: number;
  cy: number;
  beacon: string;
  beaconName: string;
}

export const CHEST_CATALOG_POINTS: ChestCatalogPoint[] = [
  {
    "id": "chest_xysg_01",
    "index": 1,
    "region": "xysg",
    "cx": 2977.8,
    "cy": 5984.9,
    "beacon": "1000001",
    "beaconName": "狼嚎平原·星脉节点"
  },
  {
    "id": "chest_xysg_02",
    "index": 2,
    "region": "xysg",
    "cx": 2649.6,
    "cy": 5758.7,
    "beacon": "1000001",
    "beaconName": "灰石遗迹·简易节点"
  },
  {
    "id": "chest_xysg_03",
    "index": 3,
    "region": "xysg",
    "cx": 3576.2,
    "cy": 5899.7,
    "beacon": "1000001",
    "beaconName": "残迹深涧·简易节点"
  },
  {
    "id": "chest_xysg_04",
    "index": 4,
    "region": "xysg",
    "cx": 3996.0,
    "cy": 6357.4,
    "beacon": "1000012",
    "beaconName": "残迹深涧·简易节点"
  },
  {
    "id": "chest_xysg_05",
    "index": 5,
    "region": "xysg",
    "cx": 4044.6,
    "cy": 6804.7,
    "beacon": "1000012",
    "beaconName": "残迹深涧·简易节点"
  },
  {
    "id": "chest_xysg_06",
    "index": 6,
    "region": "xysg",
    "cx": 4384.1,
    "cy": 6623.9,
    "beacon": "1000012",
    "beaconName": "残迹深涧·简易节点"
  },
  {
    "id": "chest_xysg_07",
    "index": 7,
    "region": "xysg",
    "cx": 4520.0,
    "cy": 5496.2,
    "beacon": "1001003",
    "beaconName": "沐风小径·简易节点"
  },
  {
    "id": "chest_xysg_08",
    "index": 8,
    "region": "xysg",
    "cx": 4568.5,
    "cy": 5674.0,
    "beacon": "1001003",
    "beaconName": "沐风小径·简易节点"
  },
  {
    "id": "chest_xysg_09",
    "index": 9,
    "region": "xysg",
    "cx": 4843.5,
    "cy": 5868.9,
    "beacon": "1001003",
    "beaconName": "倚风林地·星脉节点"
  },
  {
    "id": "chest_xysg_10",
    "index": 10,
    "region": "xysg",
    "cx": 4514.5,
    "cy": 5857.6,
    "beacon": "1001003",
    "beaconName": "沐风小径·简易节点"
  },
  {
    "id": "chest_xysg_11",
    "index": 11,
    "region": "xysg",
    "cx": 4661.2,
    "cy": 5792.8,
    "beacon": "1001003",
    "beaconName": "沐风小径·简易节点"
  },
  {
    "id": "chest_xysg_12",
    "index": 12,
    "region": "xysg",
    "cx": 4984.8,
    "cy": 5170.2,
    "beacon": "1000002",
    "beaconName": "倚风林地·星脉节点"
  },
  {
    "id": "chest_xysg_13",
    "index": 13,
    "region": "xysg",
    "cx": 3934.9,
    "cy": 5091.1,
    "beacon": "1000013",
    "beaconName": "沐风小径·简易节点"
  },
  {
    "id": "chest_xysg_14",
    "index": 14,
    "region": "xysg",
    "cx": 4263.9,
    "cy": 5037.9,
    "beacon": "1000013",
    "beaconName": "沐风小径·简易节点"
  },
  {
    "id": "chest_xysg_15",
    "index": 15,
    "region": "xysg",
    "cx": 3729.0,
    "cy": 5651.9,
    "beacon": "1001002",
    "beaconName": "残迹深涧·简易节点"
  },
  {
    "id": "chest_xysg_16",
    "index": 16,
    "region": "xysg",
    "cx": 3202.2,
    "cy": 5158.5,
    "beacon": "1001002",
    "beaconName": "灰石遗迹·简易节点"
  },
  {
    "id": "chest_xysg_17",
    "index": 17,
    "region": "xysg",
    "cx": 3480.0,
    "cy": 4869.6,
    "beacon": "1001002",
    "beaconName": "灰石遗迹·简易节点"
  },
  {
    "id": "chest_xysg_18",
    "index": 18,
    "region": "xysg",
    "cx": 3842.1,
    "cy": 5096.7,
    "beacon": "1001002",
    "beaconName": "沐风小径·简易节点"
  },
  {
    "id": "chest_xysg_19",
    "index": 19,
    "region": "xysg",
    "cx": 2638.4,
    "cy": 5341.2,
    "beacon": "1000011",
    "beaconName": "灰石遗迹·简易节点"
  },
  {
    "id": "chest_xysg_20",
    "index": 20,
    "region": "xysg",
    "cx": 2218.5,
    "cy": 5322.7,
    "beacon": "1000011",
    "beaconName": "灰石遗迹·简易节点"
  },
  {
    "id": "chest_xysg_21",
    "index": 21,
    "region": "xysg",
    "cx": 2657.1,
    "cy": 4244.6,
    "beacon": "1000003",
    "beaconName": "雾叶密林·星脉节点"
  },
  {
    "id": "chest_xysg_22",
    "index": 22,
    "region": "xysg",
    "cx": 2745.2,
    "cy": 3974.3,
    "beacon": "1000003",
    "beaconName": "雾叶密林·星脉节点"
  },
  {
    "id": "chest_xysg_23",
    "index": 23,
    "region": "xysg",
    "cx": 2425.9,
    "cy": 4089.8,
    "beacon": "1000003",
    "beaconName": "雾叶密林·星脉节点"
  },
  {
    "id": "chest_xysg_24",
    "index": 24,
    "region": "xysg",
    "cx": 2863.5,
    "cy": 3911.4,
    "beacon": "1001004",
    "beaconName": "雾叶密林·星脉节点"
  },
  {
    "id": "chest_xysg_25",
    "index": 25,
    "region": "xysg",
    "cx": 2823.5,
    "cy": 3505.5,
    "beacon": "1001004",
    "beaconName": "雾叶密林·星脉节点"
  },
  {
    "id": "chest_xysg_26",
    "index": 26,
    "region": "xysg",
    "cx": 2533.0,
    "cy": 3514.1,
    "beacon": "1001004",
    "beaconName": "雾叶密林·星脉节点"
  },
  {
    "id": "chest_xysg_27",
    "index": 27,
    "region": "xysg",
    "cx": 1205.9,
    "cy": 3790.4,
    "beacon": "1001005",
    "beaconName": "雾叶密林·星脉节点"
  },
  {
    "id": "chest_xysg_28",
    "index": 28,
    "region": "xysg",
    "cx": 1535.0,
    "cy": 3633.8,
    "beacon": "1001005",
    "beaconName": "雾叶密林·星脉节点"
  },
  {
    "id": "chest_xysg_29",
    "index": 29,
    "region": "xysg",
    "cx": 3749.8,
    "cy": 2502.3,
    "beacon": "1000005",
    "beaconName": "迹影崖谷·星脉节点"
  },
  {
    "id": "chest_xysg_30",
    "index": 30,
    "region": "xysg",
    "cx": 2889.9,
    "cy": 1765.5,
    "beacon": "1000005",
    "beaconName": "帝那图姆·简易节点"
  },
  {
    "id": "chest_xysg_31",
    "index": 31,
    "region": "xysg",
    "cx": 3702.1,
    "cy": 2684.0,
    "beacon": "1000005",
    "beaconName": "迹影崖谷·星脉节点"
  },
  {
    "id": "chest_xysg_32",
    "index": 32,
    "region": "xysg",
    "cx": 3735.0,
    "cy": 847.5,
    "beacon": "1000017",
    "beaconName": "幽湾白陵·简易节点"
  },
  {
    "id": "chest_xysg_33",
    "index": 33,
    "region": "xysg",
    "cx": 4159.2,
    "cy": 1831.6,
    "beacon": "1000015",
    "beaconName": "唤雷遗迹·简易节点"
  },
  {
    "id": "chest_xysg_34",
    "index": 34,
    "region": "xysg",
    "cx": 5289.0,
    "cy": 2625.8,
    "beacon": "1001001",
    "beaconName": "唤雷遗迹·简易节点"
  },
  {
    "id": "chest_xysg_35",
    "index": 35,
    "region": "xysg",
    "cx": 5226.8,
    "cy": 3464.0,
    "beacon": "1001001",
    "beaconName": "风障山坞·简易节点"
  },
  {
    "id": "chest_xysg_36",
    "index": 36,
    "region": "xysg",
    "cx": 5285.4,
    "cy": 3540.7,
    "beacon": "1001001",
    "beaconName": "风障山坞·简易节点"
  },
  {
    "id": "chest_xysg_37",
    "index": 37,
    "region": "xysg",
    "cx": 5362.1,
    "cy": 4146.9,
    "beacon": "1000014",
    "beaconName": "风障山坞·简易节点"
  },
  {
    "id": "chest_xysg_38",
    "index": 38,
    "region": "xysg",
    "cx": 6251.1,
    "cy": 3704.7,
    "beacon": "1000014",
    "beaconName": "缘岩山地·星脉节点"
  },
  {
    "id": "chest_xysg_39",
    "index": 39,
    "region": "xysg",
    "cx": 6471.6,
    "cy": 3902.4,
    "beacon": "1000014",
    "beaconName": "缘岩山地·星脉节点"
  },
  {
    "id": "chest_xysg_40",
    "index": 40,
    "region": "xysg",
    "cx": 5720.2,
    "cy": 3840.2,
    "beacon": "1000014",
    "beaconName": "风障山坞·简易节点"
  },
  {
    "id": "chest_xysg_41",
    "index": 41,
    "region": "xysg",
    "cx": 6201.1,
    "cy": 5256.5,
    "beacon": "1000004",
    "beaconName": "倚风林地·星脉节点"
  },
  {
    "id": "chest_fls_01",
    "index": 1,
    "region": "fls",
    "cx": 1967.5,
    "cy": 4078.8,
    "beacon": "1010007",
    "beaconName": "缤纷巡游团·简易节点"
  },
  {
    "id": "chest_fls_02",
    "index": 2,
    "region": "fls",
    "cx": 1681.8,
    "cy": 4129.6,
    "beacon": "1010007",
    "beaconName": "缤纷巡游团·简易节点"
  },
  {
    "id": "chest_fls_03",
    "index": 3,
    "region": "fls",
    "cx": 1528.0,
    "cy": 3901.3,
    "beacon": "1010007",
    "beaconName": "缤纷巡游团·简易节点"
  },
  {
    "id": "chest_fls_04",
    "index": 4,
    "region": "fls",
    "cx": 2315.3,
    "cy": 5261.5,
    "beacon": "1010004",
    "beaconName": "迷迹森林·星脉节点"
  },
  {
    "id": "chest_fls_05",
    "index": 5,
    "region": "fls",
    "cx": 1359.2,
    "cy": 5060.1,
    "beacon": "1010004",
    "beaconName": "花林幽境·简易节点"
  },
  {
    "id": "chest_fls_06",
    "index": 6,
    "region": "fls",
    "cx": 1139.4,
    "cy": 5521.1,
    "beacon": "1010004",
    "beaconName": "花林幽境·简易节点"
  },
  {
    "id": "chest_fls_07",
    "index": 7,
    "region": "fls",
    "cx": 2748.3,
    "cy": 4826.4,
    "beacon": "1010004",
    "beaconName": "迷迹森林·星脉节点"
  },
  {
    "id": "chest_fls_08",
    "index": 8,
    "region": "fls",
    "cx": 2857.0,
    "cy": 5243.8,
    "beacon": "1010004",
    "beaconName": "迷迹森林·星脉节点"
  },
  {
    "id": "chest_fls_09",
    "index": 9,
    "region": "fls",
    "cx": 2922.0,
    "cy": 5577.1,
    "beacon": "1010004",
    "beaconName": "迷迹森林·星脉节点"
  },
  {
    "id": "chest_fls_10",
    "index": 10,
    "region": "fls",
    "cx": 4771.3,
    "cy": 6446.1,
    "beacon": "1010009",
    "beaconName": "壬阳关·简易节点"
  },
  {
    "id": "chest_fls_11",
    "index": 11,
    "region": "fls",
    "cx": 3963.3,
    "cy": 6271.9,
    "beacon": "1010009",
    "beaconName": "终战之痕·星脉节点"
  },
  {
    "id": "chest_fls_12",
    "index": 12,
    "region": "fls",
    "cx": 4311.4,
    "cy": 5806.2,
    "beacon": "1010005",
    "beaconName": "终战之痕·星脉节点"
  },
  {
    "id": "chest_fls_13",
    "index": 13,
    "region": "fls",
    "cx": 4640.9,
    "cy": 5957.2,
    "beacon": "1010005",
    "beaconName": "终战之痕·星脉节点"
  },
  {
    "id": "chest_fls_14",
    "index": 14,
    "region": "fls",
    "cx": 4814.5,
    "cy": 5553.7,
    "beacon": "1010005",
    "beaconName": "终战之痕·星脉节点"
  },
  {
    "id": "chest_fls_15",
    "index": 15,
    "region": "fls",
    "cx": 3785.5,
    "cy": 5718.2,
    "beacon": "1011004",
    "beaconName": "终战之痕·星脉节点"
  },
  {
    "id": "chest_fls_16",
    "index": 16,
    "region": "fls",
    "cx": 3419.0,
    "cy": 4693.5,
    "beacon": "1011002",
    "beaconName": "贡多洛镇·简易节点"
  },
  {
    "id": "chest_fls_17",
    "index": 17,
    "region": "fls",
    "cx": 3276.2,
    "cy": 5040.5,
    "beacon": "1011002",
    "beaconName": "迷迹森林·星脉节点"
  },
  {
    "id": "chest_fls_18",
    "index": 18,
    "region": "fls",
    "cx": 3905.8,
    "cy": 5174.6,
    "beacon": "1011002",
    "beaconName": "终战之痕·星脉节点"
  },
  {
    "id": "chest_fls_19",
    "index": 19,
    "region": "fls",
    "cx": 4438.3,
    "cy": 5053.1,
    "beacon": "1011002",
    "beaconName": "终战之痕·星脉节点"
  },
  {
    "id": "chest_fls_20",
    "index": 20,
    "region": "fls",
    "cx": 4722.5,
    "cy": 4726.4,
    "beacon": "1011002",
    "beaconName": "贡多洛镇·简易节点"
  },
  {
    "id": "chest_fls_21",
    "index": 21,
    "region": "fls",
    "cx": 3337.4,
    "cy": 4270.5,
    "beacon": "1011002",
    "beaconName": "贡多洛镇·简易节点"
  },
  {
    "id": "chest_fls_22",
    "index": 22,
    "region": "fls",
    "cx": 3816.5,
    "cy": 4368.6,
    "beacon": "1010001",
    "beaconName": "贡多洛镇·简易节点"
  },
  {
    "id": "chest_fls_23",
    "index": 23,
    "region": "fls",
    "cx": 4468.4,
    "cy": 3551.4,
    "beacon": "1010001",
    "beaconName": "贡多洛镇·简易节点"
  },
  {
    "id": "chest_fls_24",
    "index": 24,
    "region": "fls",
    "cx": 3101.2,
    "cy": 3288.3,
    "beacon": "1010003",
    "beaconName": "弗利斯城·星脉节点"
  },
  {
    "id": "chest_fls_25",
    "index": 25,
    "region": "fls",
    "cx": 3115.1,
    "cy": 3624.3,
    "beacon": "1010003",
    "beaconName": "弗利斯城·星脉节点"
  },
  {
    "id": "chest_fls_26",
    "index": 26,
    "region": "fls",
    "cx": 3159.5,
    "cy": 3890.7,
    "beacon": "1010003",
    "beaconName": "弗利斯城·星脉节点"
  },
  {
    "id": "chest_fls_27",
    "index": 27,
    "region": "fls",
    "cx": 3680.8,
    "cy": 3847.8,
    "beacon": "1010003",
    "beaconName": "贡多洛镇·简易节点"
  },
  {
    "id": "chest_fls_28",
    "index": 28,
    "region": "fls",
    "cx": 3457.0,
    "cy": 3449.7,
    "beacon": "1010003",
    "beaconName": "弗利斯城·星脉节点"
  },
  {
    "id": "chest_fls_29",
    "index": 29,
    "region": "fls",
    "cx": 3503.3,
    "cy": 3080.4,
    "beacon": "1010003",
    "beaconName": "弗利斯城·星脉节点"
  },
  {
    "id": "chest_fls_30",
    "index": 30,
    "region": "fls",
    "cx": 3615.3,
    "cy": 2606.9,
    "beacon": "1010003",
    "beaconName": "融冬湖·星脉节点"
  },
  {
    "id": "chest_fls_31",
    "index": 31,
    "region": "fls",
    "cx": 4386.9,
    "cy": 2758.5,
    "beacon": "1010010",
    "beaconName": "执言者祭坛·简易节点"
  },
  {
    "id": "chest_fls_32",
    "index": 32,
    "region": "fls",
    "cx": 4450.0,
    "cy": 2911.0,
    "beacon": "1010010",
    "beaconName": "执言者祭坛·简易节点"
  },
  {
    "id": "chest_fls_33",
    "index": 33,
    "region": "fls",
    "cx": 4670.9,
    "cy": 2947.0,
    "beacon": "1010010",
    "beaconName": "执言者祭坛·简易节点"
  },
  {
    "id": "chest_fls_34",
    "index": 34,
    "region": "fls",
    "cx": 5078.8,
    "cy": 2624.8,
    "beacon": "1010010",
    "beaconName": "执言者祭坛·简易节点"
  },
  {
    "id": "chest_fls_35",
    "index": 35,
    "region": "fls",
    "cx": 5160.1,
    "cy": 2243.7,
    "beacon": "1010010",
    "beaconName": "执言者祭坛·简易节点"
  },
  {
    "id": "chest_fls_36",
    "index": 36,
    "region": "fls",
    "cx": 6442.5,
    "cy": 1675.8,
    "beacon": "1011003",
    "beaconName": "执言者祭坛·简易节点"
  },
  {
    "id": "chest_fls_37",
    "index": 37,
    "region": "fls",
    "cx": 5978.4,
    "cy": 2137.8,
    "beacon": "1011003",
    "beaconName": "执言者祭坛·简易节点"
  },
  {
    "id": "chest_fls_38",
    "index": 38,
    "region": "fls",
    "cx": 4285.0,
    "cy": 1997.8,
    "beacon": "1010010",
    "beaconName": "执言者祭坛·简易节点"
  },
  {
    "id": "chest_fls_39",
    "index": 39,
    "region": "fls",
    "cx": 4017.0,
    "cy": 1686.9,
    "beacon": "1010010",
    "beaconName": "融冬湖·星脉节点"
  },
  {
    "id": "chest_fls_40",
    "index": 40,
    "region": "fls",
    "cx": 4051.6,
    "cy": 2248.1,
    "beacon": "1010010",
    "beaconName": "执言者祭坛·简易节点"
  },
  {
    "id": "chest_fls_41",
    "index": 41,
    "region": "fls",
    "cx": 4050.3,
    "cy": 2237.9,
    "beacon": "1010010",
    "beaconName": "执言者祭坛·简易节点"
  },
  {
    "id": "chest_fls_42",
    "index": 42,
    "region": "fls",
    "cx": 3944.0,
    "cy": 2286.6,
    "beacon": "1010010",
    "beaconName": "执言者祭坛·简易节点"
  },
  {
    "id": "chest_fls_43",
    "index": 43,
    "region": "fls",
    "cx": 3948.9,
    "cy": 2289.2,
    "beacon": "1010010",
    "beaconName": "执言者祭坛·简易节点"
  },
  {
    "id": "chest_fls_44",
    "index": 44,
    "region": "fls",
    "cx": 3501.8,
    "cy": 2212.1,
    "beacon": "1010002",
    "beaconName": "融冬湖·星脉节点"
  },
  {
    "id": "chest_fls_45",
    "index": 45,
    "region": "fls",
    "cx": 3723.4,
    "cy": 2109.5,
    "beacon": "1010002",
    "beaconName": "融冬湖·星脉节点"
  },
  {
    "id": "chest_fls_46",
    "index": 46,
    "region": "fls",
    "cx": 2978.4,
    "cy": 1326.4,
    "beacon": "1010011",
    "beaconName": "融冬飞瀑·简易节点"
  },
  {
    "id": "chest_fls_47",
    "index": 47,
    "region": "fls",
    "cx": 2668.9,
    "cy": 1644.2,
    "beacon": "1010011",
    "beaconName": "护林员之家·简易节点"
  },
  {
    "id": "chest_fls_48",
    "index": 48,
    "region": "fls",
    "cx": 2879.1,
    "cy": 2012.1,
    "beacon": "1010011",
    "beaconName": "融冬湖·星脉节点"
  },
  {
    "id": "chest_fls_49",
    "index": 49,
    "region": "fls",
    "cx": 2181.8,
    "cy": 2005.7,
    "beacon": "1010006",
    "beaconName": "护林员之家·简易节点"
  },
  {
    "id": "chest_fls_50",
    "index": 50,
    "region": "fls",
    "cx": 2474.1,
    "cy": 2628.7,
    "beacon": "1010006",
    "beaconName": "护林员之家·简易节点"
  },
  {
    "id": "chest_fls_51",
    "index": 51,
    "region": "fls",
    "cx": 2375.0,
    "cy": 3451.2,
    "beacon": "1010003",
    "beaconName": "弗利斯城·星脉节点"
  }
];

export function chestPointsByRegion(region: string): ChestCatalogPoint[] {
  if (region !== "xysg" && region !== "fls") return [];
  return CHEST_CATALOG_POINTS.filter((p) => p.region === region);
}
