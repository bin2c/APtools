# -*- coding: utf-8 -*-
"""抓取韩网概率公示页（azurpromilia.nexon.com/support/probability）的 5 个板块。

流程：
  1) headless Edge + CDP 渲染论坛板块页（5 条公告，前端渲染），拿到正文 HTML / 附件 / 明细链接；
  2) 明细概率表在 m.nexon.com/probability/{id}，是静态 HTML，直接 HTTP 抓；
  3) 展开 rowspan/colspan 后落 `public/probability.json` + `src/data/probability.ts`。

用法：
    python tools/fetch_probability.py            # 抓取并生成数据
    python tools/fetch_probability.py --probe    # 只打印结构，不落盘
    python tools/fetch_probability.py --no-browser   # 复用已缓存的板块 HTML（离线重跑解析）

依赖：python 3.9+、websockets、beautifulsoup4、lxml。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bs4 import BeautifulSoup

try:
    import websockets
except ImportError:  # pragma: no cover
    sys.exit("缺少依赖：pip install websockets beautifulsoup4 lxml")

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

BOARD_API = "https://azurpromilia.nexon.com/api/community/board/8067/threads?isGroup=false&paginationType=PAGING&pageSize=50&pageNo=1&blockSize=20&reqStr=npsnUser"
THREAD_URL = "https://azurpromilia.nexon.com/support/probability/{thread_id}"
PAGE_BASE = "https://m.nexon.com/probability/{page_id}?client_id=MTU0NTc4Ng&language=ko"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)
DEBUG_PORT = 9222
ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "tools" / ".cache" / "probability"
RAW = CACHE / "raw"

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]

# 板块顺序 = 官网列表顺序（新增板块按标题关键词映射，不再硬编码截断前 5 个）
SECTION_IDS = ["equip", "gacha", "starlink", "stats", "egg", "echo"]


def resolve_section_id(title: str, idx: int) -> str:
    if "장비" in title:
        return "equip"
    if "관측" in title:
        return "gacha"
    if "스타링크" in title:
        return "starlink"
    if "능력치" in title:
        return "stats"
    if "알 부화" in title:
        return "egg"
    if "에코" in title:
        return "echo"
    return SECTION_IDS[idx] if idx < len(SECTION_IDS) else f"section{idx}"


# 韩文 → 中文术语表（只翻确定的标签/标题，角色与物品名保留韩文原文）
TERMS: dict[str, str] = {
    # 板块标题
    "장비 제작 확률 정보 안내": "装备制作概率",
    "관측(픽업) 확률 정보 안내": "观测（UP）概率",
    "스타링크 포획 확률 정보 안내": "星链捕获概率",
    "키보 능력치 확률 정보 안내": "奇波能力值概率",
    "알 부화 키보 획득 확률 정보 안내": "蛋孵化奇波获取概率",
    "키보 획득 시 에코 획득 확률 정보 안내": "获取奇波时回声获取概率",
    # 新增明细页标题
    "[월하가인] 운명 관측 확률": "【月下佳人】命运观测概率",
    "[발도의 여운] 인연 관측 확률": "【拔刀的余韵】因缘观测概率",
    "환상의 스타링크 카드 확률": "幻想星链卡概率",
    "키보 알 옵션 부여 확률": "奇波蛋词条赋予概率",
    "장비 제작": "装备制作",
    "장비": "装备",
    "제작": "制作",
    "옵션": "词条",
    "부여": "赋予",
    "환상": "幻想",
    "운명": "命运",
    "인연": "因缘",
    # 表头 / 单元格
    "기본 확률": "基础概率",
    "4 성 이상 보장 회차": "四星以上保底",
    "확률 상승 · 확정 보장 미적용": "不含概率提升与保底",
    "5 성 기본 확률 적용 시": "按五星基础概率计算",
    "획득 대상": "获取对象",
    "등급": "星级",
    "유형": "类型",
    "확률": "概率",
    "콘텐츠": "内容",
    "모집 일정": "卡池期间",
    "확률 정보": "概率信息",
    "바로가기": "前往",
    "종류": "类型",
    "이름": "名称",
    "구분": "分类",
    "단계": "阶段",
    "항목": "项目",
    "수량": "数量",
    "비고": "备注",
    "캐릭터": "角色",
    "영자": "灵子",
    "키보": "奇波",
    "에코": "回声",
    "스타링크": "星链",
    "카드": "卡",
    "등급별": "按星级",
    "합계": "合计",
    "총합": "合计",
    "보장": "保底",
    "천장": "保底",
    "일반형": "普通型",
    "천장 적용형": "保底型",
    "알": "蛋",
    "부화": "孵化",
    "포획": "捕获",
    "획득": "获取",
    "능력치": "能力值",
    "인자": "因子",
    "하우징": "家园",
    "탈것": "坐骑",
    "속도": "速度",
    "별빛": "星彩",
    "이색": "异色",
    "월드 난이도": "世界难度",
    "탐험 레벨": "探索等级",
    "지역": "地区",
    "연결력": "连接力",
    "잔여 HP": "剩余 HP",
    "실패": "失败",
    "성공": "成功",
    "누적": "累计",
    "회차": "次数",
    "기본": "基础",
    "보너스": "加成",
    "분류": "分类",
    "색상": "颜色",
    "목록": "列表",
    "제공": "提供",
    "첨부파일": "附件",
    "공지 하단 첨부파일 제공": "见文末附件",
    # 明细表表头（长词在前，替换按长度排序）
    "알 부화 시 키보별 작업 종류 및 점수 범위": "蛋孵化时各奇波的工作种类与分数范围",
    "포획 시 키보별 에코 획득 확률": "捕获时各奇波的回声获取概率",
    "알별 기본 확률 · 종합 확률": "各蛋的基础概率·综合概率",
    "분류별 이색 · 별빛 부여 확률": "按分类的异色·星彩赋予概率",
    "누적 50 회 , 250 회 , 450 회 … ( 이후 200 회마다 )": "累计 50 / 250 / 450 抽…（此后每 200 抽）",
    "5 성 캐릭터 선택 보상 및 90 회 확정 보장": "五星角色自选奖励与 90 抽必得",
    "5 성 캐릭터 연속 89 회 미획득 후 다음 관측": "连续 89 抽未获五星后的下一抽",
    "선택 가능한 5 성 영자": "可选择的五星灵子",
    "5 성 확정 보장": "五星必得",
    "확정 보장 미적용": "不含必得保底",
    "기본 속도 800 의 계산 범위": "基础速度 800 的计算区间",
    "선택 보상": "自选奖励",
    "선천 인자 등급 확률": "先天因子等级概率",
    "획득 당시 해제한 최고 월드 레벨": "获取时已解锁的最高世界等级",
    "속도 보정 구간별 확률": "速度修正区间概率",
    "속도 보정 범위": "速度修正范围",
    "구간 선택 확률": "区间抽取概率",
    "종합 확률 ( 천장 포함 )": "综合概率（含保底）",
    "천장 조건": "保底条件",
    "보장 대상 키보": "保底目标奇波",
    "지급 에코": "给予回声",
    "획득한 키보": "已获得奇波",
    "획득 경로": "获取途径",
    "키보 · 알 분류": "奇波 / 蛋分类",
    "적용 조건 / 알 테두리 색상": "适用条件 / 蛋边框颜色",
    "알 테두리 색상": "蛋边框颜色",
    "적용 조건": "适用条件",
    "키보 분류": "奇波分类",
    "이색 부여 확률": "异色赋予概率",
    "별빛 부여 확률": "星彩赋予概率",
    "알 유형": "蛋类型",
    "알 이름": "蛋名称",
    "획득 키보": "获取奇波",
    "부화 키보": "孵化奇波",
    "작업 종류": "工作种类",
    "작업 수": "工作数量",
    "일반 ( 파랑 )": "普通（蓝）",
    "우수 ( 보라 )": "优秀（紫）",
    "희귀 ( 금색 )": "稀有（金）",
    "회색": "灰色",
    "반짝": "闪光",
    "일반형": "普通型",
    # 表体标签（高频）
    "미적용": "不适用",
    "적용": "适用",
    "천장 적용형": "保底型",
    "연속 5 회 미획득 후 확정 획득": "连续 5 次未获得后必定获得",
    "일반 키보": "普通奇波",
    "알 부화": "蛋孵化",
    "키보 포획": "奇波捕获",
    "보라색": "紫色",
    "금색": "金色",
    "파란색": "蓝色",
    "점화": "点火",
    "경작": "耕种",
    "벌목": "伐木",
    "채굴": "采矿",
    "시터": "看护",
    "물주기": "浇水",
    "원소": "元素",
    "새싹 골짜기": "新芽山谷",
    "하울링 평원": "呼啸平原",
    "플로톤": "普隆",
    "일반": "普通",
    "희귀": "稀有",
    "건강한": "健康的",
    "평범한": "普通的",
    "희귀한": "稀有的",
    "별빛 보장": "星彩保底",
    "선택": "选择",
    "보상": "奖励",
    "확정": "必定",
    "미획득": "未获得",
    "후": "后",
    "회": "次",
    "누적": "累计",
    "이후": "之后",
    "마다": "每次",
    "최고": "最高",
    "레벨": "等级",
    "해제한": "已解锁的",
    "월드": "世界",
    "기본 속도": "基础速度",
    "보정": "修正",
    "배": "倍",
    "점수": "分数",
    "구역": "区域",
    "지역": "地区",
    "조건": "条件",
    "종": "种",
}

# 明细页标题整句（抓到后补全；未命中的保留韩文）
PAGE_TITLE_TERMS: dict[str, str] = {
    "운명 관측": "命运观测",
    "인연 관측": "缘分观测",
    "질서 관측": "秩序观测",
    "영원 관측": "永恒观测",
    "도약 관측": "跃迁观测",
    "환상의 스타링크 카드": "幻想星链卡",
    "키보 종합 능력치": "奇波综合能力值",
    "키보 상세 능력치": "奇波详细能力值",
    "키보 인자 부여": "奇波因子赋予",
    "키보 인자 획득": "奇波因子获取",
    "키보 하우징 작업 능력치": "奇波家园工作能力值",
    "탈것 키보 속도": "坐骑奇波速度",
    "알 부화 시 획득 키보": "蛋孵化获取奇波",
    "키보 획득 시 에코 획득": "获取奇波时回声获取",
}

STAR_RE = re.compile(r"^(\d+)\s*성$")
DATE_RE = re.compile(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일")

# 标题里的词组替换（按长度从长到短应用，避免被短词先吃掉）
TITLE_PHRASES: dict[str, str] = {
    **PAGE_TITLE_TERMS,
    "관측 확률": "观测概率",
    "확률 정보": "概率信息",
    "환상의 스타링크 포획 확률": "幻想星链捕获概率",
    "분류별 이색 · 별빛 부여 확률": "按分类的异色·星彩赋予概率",
    "스타링크 포획 확률": "星链捕获概率",
    "알 부화 키보 획득 확률": "蛋孵化奇波获取概率",
    "키보 에코 획득 확률": "奇波回声获取概率",
    "확률": "概率",
}


def norm(text: str) -> str:
    return " ".join((text or "").split())


HANGUL_RE = re.compile(r"[가-힣]")
TERMS_BY_LEN = sorted(TERMS.items(), key=lambda kv: -len(kv[0]))


def translate(text: str) -> str | None:
    """整句 / 单元格级别的中文对照；翻不出就返回 None（UI 保留韩文）。"""
    t = norm(text)
    if not t:
        return None
    if t in TERMS:
        return TERMS[t]
    m = STAR_RE.match(t)
    if m:
        return f"{m.group(1)}星"
    if t in PAGE_TITLE_TERMS:
        return PAGE_TITLE_TERMS[t]
    # 词组组合型（如「월드 난이도 1」「5 성 캐릭터」）：整格替换完不能残留韩文
    out = t
    for ko, zh in TERMS_BY_LEN:
        if ko in out:
            out = out.replace(ko, zh)
    if HANGUL_RE.search(out):
        return None
    out = re.sub(r"\s{2,}", " ", out).strip()
    out = re.sub(r"\s+(?=[）)，,、/])", "", out)
    return out


def translate_title(text: str) -> str | None:
    """标题级翻译：先查整句，再按词组替换（不做逐词拼装，避免「奇波 因子 获取 概率」）。"""
    t = norm(text)
    if not t:
        return None
    if t in TERMS:
        return TERMS[t]
    if t in PAGE_TITLE_TERMS:
        return PAGE_TITLE_TERMS[t]
    out = t
    for ko, zh in sorted(TITLE_PHRASES.items(), key=lambda kv: -len(kv[0])):
        out = out.replace(ko, zh)
    if out == t:
        return None
    out = re.sub(r"\s{2,}", " ", out).strip()
    out = re.sub(r"\s+(?=[概率])", "", out)
    return out


def translate_note(text: str) -> str | None:
    """说明文字只翻「信息更新基准日」这句确定的。"""
    t = norm(text)
    m = DATE_RE.search(t)
    if not t.startswith("※") or not m:
        return None
    y, mo, d = m.groups()
    suffix = ""
    if "추가" in t:
        suffix = "（官方有追加说明）"
    return f"信息更新基准日：{y}-{int(mo):02d}-{int(d):02d}{suffix}"



# 韩服实体名 → 国服官方名（仅覆盖观测板块；来源见工具说明）
NAME_MAP: dict[str, str] = {'도산소옥': '涂山小玉',
    '멧사': '米砂',
    '모르윈': '末音',
    '파란타': '法兰塔',
    '루루카': '璐璐卡',
    '샬레': '夏儿',
    '아비': '阿比',
    '루비': '红宝石',
    '난향자': '兰香子',
    '캐시벨': '姬瑟贝露',
    '페페': '佩佩',
    '노노': '诺诺',
    '테라라': '忒拉拉',
    '심포리아': '西芙莉雅',
    '한요요': '寒悠悠',
    '릴리': '莉莉',
    '미티': '米蒂',
    '펭펭': '芃芃',
    '애니스': '艾妮丝',
    '카타루': '卡塔露',
    '메이플': '枫糖',
    '난향자 - 누구십니까 ?': '兰香子-来者何人',
    '노노 - 단단함이 곧 힘': '诺诺-汁石就是力量',
    '루루카 - 약초 풍년': '璐璐卡-药草大丰收',
    '루비 - 장난의 전주': '红宝石-恶作剧前奏',
    '릴리 - 디저트 타임': '莉莉-甜点时光',
    '메이플 - 미래의 스타': '枫糖-未来之星',
    '멧사 - 은밀한 시선': '米砂-暗中观察',
    '모르윈 - 별밤의 추억': '末音-星晚的追忆',
    '미티 - 비행 시험': '米蒂-飞行试验',
    '샬레 - 함께하는 것': '夏儿-陪伴',
    '심포리아 - 바람에 실린 소원': '西芙莉雅-风语之愿',
    '아비 - 먹어도 돼 ?': '阿比-可以吃吗',
    '애니스 - 하나도 안 아파': '艾妮丝-一点都不痛',
    '카타루 - 높이 오른 어린 키보': '卡塔露-攀高的幼崽',
    '캐시벨 - 메이드의 휴일': '姬瑟贝露-女仆的疗养日',
    '테라라 - 수렵의 자태': '忒拉拉-狩猎姿态',
    '파란타 - 귀환': '法兰塔-归来',
    '페페 - 알뜰살뜰': '佩佩-精打细算',
    '펭펭 - 무공이란 이런 것 !': '芃芃-功夫是这样的！',
    '한요요 - 우당탕탕 비행': '寒悠悠-失控飞行',
    '도산소옥 - 종이접기에 담긴 마음': '涂山小玉-折纸寄心',
    '도산소옥 - 꽃의 춤사위': '涂山小玉-花之舞步',
    '각자의 여정': '分道扬镳',
    '금단의 주문': '禁咒',
    '종반전': '残局',
    '늑대혼 토템': '狼魂图腾',
    '생명의 흙': '命土',
    '물의 정령': '水境之灵',
    '바람의 정령': '岚境之灵',
    '부엉이 토템': '夜鸮图腾',
    '밤의 축원': '宵祝',
    '화염의 정령': '焰境之灵',
    '회전 코어': '璇枢',
    '순박한 울림': '淳朴之音',
    '숲의 정령': '森境之灵',
    '암흑의 별꽃': '黯星花',
    '영혼의 인도': '魂引',
    '오곡의 풍년': '五谷丰登',
    '저주 인형': '屋嘟娃娃',
    '의심': '怀疑',
    '조그만 나무 조각': '小小木雕',
    '전승': '传承',
    '지난 이야기': '往事',
    '참매 토템': '苍鹰图腾',
    '고대의 비밀열쇠': '远古秘钥',
    '새로운 삶': '全新的人生',
    '천 시카의 꿈': '千希卡之梦',
    '충전 시간': '充能时间',
    '하늘 아래': '苍穹之下',
    '수행 중': '修行中',
    '영령 소환': '英灵召唤',
    '목록의 10 명 중 무작위 1 명': '列表中 10 名随机 1 名',
    '선택한 5 성 영자': '已选择的五星灵子',
    '직접 선택한 캐릭터 1 명': '自选角色 1 名',
    '영원 관측 획득 확률': '永恒观测获取概率',
    '캐릭터명': '角色名',
    '획득 대상명': '获取对象名',
    '선택 가능한 5 성 캐릭터 및 90 회 확정 보장 시 개별 획득 확률': '可选五星角色与 90 抽必得时的单角色获取概率'}



# 观测板块里另外几个五星灵子标题（国服公示图未单列，按语义直译）
NAME_MAP.update(
    {
        "달 아래의 미스터리": "月下之谜",
        "밤의 그리움": "夜之思念",
        "전부 정리하기 !": "全部整理！",
        "주방의 비밀": "厨房的秘密",
        "선택 가능한 5 성 영자": "可选五星灵子",
        "5 성 캐릭터 선택 보상 및 90 회 확정 보장": "五星角色自选奖励与 90 抽必得",
        "5 성 캐릭터 연속 89 회 미획득 후 다음 관측": "连续 89 抽未获五星后的下一抽",
        "누적 50 회 , 250 회 , 450 회 … ( 이후 200 회마다 )": "累计 50 / 250 / 450 抽…（此后每 200 抽）",
    }
)



# 观测板块的 5 个卡池：韩服名 → 国服名（国服：弦定/羁点/恒常/恒序/始源）
TERMS.update(
    {
        "[꽃의 언약] 운명 관측 확률": "弦定观测概率",
        "[붉은 실루엣] 인연 관측 확률": "羁点观测概率",
        "질서 관측 확률": "恒常观测概率",
        "영원 관측 확률": "恒序观测概率",
        "도약 관측 확률": "始源观测概率",
        "운명 관측": "弦定观测",
        "인연 관측": "羁点观测",
        "질서 관측": "恒常观测",
        "영원 관측": "恒序观测",
        "도약 관측": "始源观测",
    }
)

# --------------------------------------------------------------------------- 表格


def table_to_grid(table) -> tuple[list[list[str]], list[bool]]:
    """展开 rowspan / colspan，返回 (二维文本网格, 每行是否单格撑满整行)。"""
    occupied: dict[tuple[int, int], str] = {}
    spans: dict[tuple[int, int], int] = {}
    row_index = 0
    cell_seq = 0
    for tr in table.find_all("tr"):
        cells = tr.find_all(["td", "th"], recursive=False) or tr.find_all(["td", "th"])
        col = 0
        while (row_index, col) in occupied:
            col += 1
        for cell in cells:
            while (row_index, col) in occupied:
                col += 1
            text = norm(cell.get_text(" ", strip=True))
            rowspan = int(cell.get("rowspan") or 1)
            colspan = int(cell.get("colspan") or 1)
            cell_seq += 1
            for dr in range(rowspan):
                for dc in range(colspan):
                    occupied[(row_index + dr, col + dc)] = text
                    spans[(row_index + dr, col + dc)] = cell_seq
            col += colspan
        row_index += 1
    if not occupied:
        return [], []
    height = max(k[0] for k in occupied) + 1
    width = max(k[1] for k in occupied) + 1
    raw_rows = [[occupied.get((r, c), "") for c in range(width)] for r in range(height)]
    raw_spans = [len({spans[(r, c)] for c in range(width) if (r, c) in spans}) for r in range(height)]
    # 去掉全空行 / 全空列
    keep_rows = [r for r in range(height) if any(raw_rows[r])]
    keep_cols = [c for c in range(width) if any(raw_rows[r][c] for r in keep_rows)]
    rows = [[raw_rows[r][c] for c in keep_cols] for r in keep_rows]
    # 单格撑满整行 = 官方表格里的分组标题行
    single_span = [raw_spans[r] <= 1 for r in keep_rows]
    return rows, single_span


PERCENT_RE = re.compile(r"\d+(?:\.\d+)?\s*%")
MAX_HEADER_ROWS = 3


def header_row_count(rows: list[list[str]]) -> int:
    """第一个出现百分比的行之前都当表头；表头块过长（合并单元格堆出来的）时截断。

    整张表没有百分比（例：公告里的「卡池期间」索引表）时只把第 1 行当表头。
    """
    for idx, row in enumerate(rows):
        if any(PERCENT_RE.search(cell) for cell in row):
            if idx == 0:
                return 1
            return min(idx, MAX_HEADER_ROWS)
    return 1 if rows else 0


UNIT_RE = re.compile(r"^(\d+)\s*개$")
SCORE_RE = re.compile(r"^(\d+)\s*~\s*(\d+)\s*점$")
MULT_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*~\s*(\d+(?:\.\d+)?)\s*배$")
STAR_CELL_RE = re.compile(r"^(\d+)\s*성$")




# 奇波 / 蛋 / 回声名对照表（人工按语义对照国服图鉴，见 tools/kibo-name-map.json）
KIBO_NAME_MAP: dict[str, str] = {}
_kibo_map_path = ROOT / "tools" / "kibo-name-map.json"
if _kibo_map_path.exists():
    try:
        KIBO_NAME_MAP = {
            k: v
            for k, v in json.loads(_kibo_map_path.read_text(encoding="utf-8")).items()
            if not k.startswith("_")
        }
    except Exception as exc:  # noqa: BLE001
        print(f"⚠ 名字对照表读取失败：{exc}")

_NAME_SUFFIXES = ((" 에코", "回声"), (" 알", "蛋"), ("에코", "回声"))


def _map_single_name(part: str) -> str | None:
    """单个名字：先整名对照，再拆「X 蛋 / X 回声」后缀，最后按词拼（词全认识才拼）。"""
    c = norm(part)
    if not c:
        return None
    lookup = _name_lookup()
    if c in lookup:
        return lookup[c]
    for suffix, zh in _NAME_SUFFIXES:
        if c.endswith(suffix):
            base = norm(c[: -len(suffix)])
            mapped = _map_single_name(base)
            if mapped:
                return mapped + zh
    tokens = c.split()
    if len(tokens) > 1:
        mapped_tokens = [_name_lookup().get(t) for t in tokens]
        if all(mapped_tokens):
            return "".join(mapped_tokens)
    return None


def _map_name_cell(cell: str) -> str | None:
    c = norm(cell)
    if not c:
        return None
    single = _map_single_name(c)
    if single:
        return single
    parts = [p for p in re.split(r"\s*[,·]\s*", c) if p]
    if len(parts) > 1:
        mapped = [_map_single_name(p) for p in parts]
        if all(mapped):
            return "、".join(mapped)
    return None




# 名字/术语统一查表（TERMS 里也有地区、单位、颜色等词）
_NAME_LOOKUP: dict[str, str] = {}


def _name_lookup() -> dict[str, str]:
    global _NAME_LOOKUP
    if not _NAME_LOOKUP:
        _NAME_LOOKUP = {**TERMS, **KIBO_NAME_MAP, **NAME_MAP}
    return _NAME_LOOKUP


_SEG_KEYS: list[str] = []


def _seg_keys() -> list[str]:
    global _SEG_KEYS
    if not _SEG_KEYS:
        _SEG_KEYS = sorted(
            {k for k in _name_lookup()},
            key=len,
            reverse=True,
        )
    return _SEG_KEYS


def _segment_map(text: str) -> str | None:
    """把「새싹 골짜기 5 구역 그림자 계곡」这类短语按词典做最长匹配切分后整体翻译。

    只有整串都能被翻译（剩余只允许数字/拉丁/标点）才返回，避免译一半。
    """
    src = norm(text)
    if not src:
        return None
    keys = _seg_keys()
    out: list[str] = []
    i = 0
    while i < len(src):
        hit = None
        for key in keys:
            if src.startswith(key, i):
                hit = key
                break
        if hit:
            out.append(_name_lookup().get(hit) or hit)
            i += len(hit)
            continue
        ch = src[i]
        if HANGUL_RE.match(ch):
            return None
        out.append(ch)
        i += 1
    return norm("".join(out))


def translate_cell(cell: str) -> str:
    """表体逐格翻译：先查实体名对照表，再查术语；查不到（奇波/回声/蛋名）保持韩文。"""
    c = norm(cell)
    if not c:
        return cell
    hit_name = _segment_map(c) or _map_name_cell(c)
    if hit_name:
        return hit_name
    hit = translate(c)
    if hit:
        return hit
    m = UNIT_RE.match(c)
    if m:
        return f"{m.group(1)} 个"
    m = SCORE_RE.match(c)
    if m:
        return f"{m.group(1)}~{m.group(2)} 分"
    m = MULT_RE.match(c)
    if m:
        return f"{m.group(1)}~{m.group(2)} 倍"
    m = STAR_CELL_RE.match(c)
    if m:
        return f"{m.group(1)}星"
    # 兜底：把「N 점 / N 개 / N 배 / N 성 / N 종」这类带单位的格子统一成中文
    unit_fixed = c
    unit_fixed = re.sub(r"(\d+)\s*점", r"\1 分", unit_fixed)
    unit_fixed = re.sub(r"(\d+)\s*개", r"\1 个", unit_fixed)
    unit_fixed = re.sub(r"(\d+)\s*배", r"\1 倍", unit_fixed)
    unit_fixed = re.sub(r"(\d+)\s*성", r"\1星", unit_fixed)
    unit_fixed = re.sub(r"(\d+)\s*종", r"\1 种", unit_fixed)
    if HANGUL_RE.search(unit_fixed):
        return cell
    return unit_fixed


def build_table_from_grid(
    rows: list[list[str]],
    single_span: list[bool] | None = None,
    head_override: int | None = None,
) -> dict:
    head_n = header_row_count(rows) if head_override is None else max(0, min(head_override, len(rows)))
    translated = [[translate_cell(cell) for cell in row] for row in rows]
    header_zh = [[translate(cell) or "" for cell in row] for row in rows[:head_n]]
    if not any(cell for row in header_zh for cell in row):
        header_zh = None
    divider_rows = []
    if single_span:
        divider_rows = [i for i, flag in enumerate(single_span) if flag and i >= head_n]
    return {
        "headerRowCount": head_n,
        "headerZh": header_zh,
        "dividerRows": divider_rows,
        "rows": translated,
    }


def build_table(table) -> dict:
    rows, single_span = table_to_grid(table)
    return build_table_from_grid(rows, single_span)


LABEL_HINTS = (
    "分类", "列表", "数量", "名称", "概率", "速度", "类型", "条件", "获取", "阶段", "等级", "工种",
    "분류", "목록", "수량", "이름", "확률", "속도", "유형", "조건", "등급", "단계", "종류", "대상",
)


def _has_percent(row: list[str]) -> bool:
    return any(PERCENT_RE.search(c) for c in row)


def _looks_like_label_row(row: list[str]) -> bool:
    cells = [c for c in row if c.strip()]
    if not cells:
        return False
    if all(len(c) <= 20 for c in cells) and any(hint in " ".join(cells) for hint in LABEL_HINTS):
        return True
    # 没有关键词但每格都短、且是多段表头（如「기본 확률 / 4 성 이상 보장 회차」）
    return len(cells) <= 4 and all(len(c) <= 16 for c in cells)


def split_into_blocks(rows: list[list[str]], single_span: list[bool] | None) -> list[dict]:
    """官方一张 <table> 里常叠着好几段结构不同的表（如星链页：概率 / 数量 / 三份名单）。

    在「一格撑满整行」的标题行处切开；标题行单独存成 title，不参与表头，
    剩余行再按「有没有百分比 / 首行像不像表头」决定表头行数。
    """
    if not rows:
        return []
    flags = single_span or [False] * len(rows)
    bounds = [0]
    for i in range(1, len(rows)):
        if flags[i] and any(not flags[j] for j in range(bounds[-1], i)):
            bounds.append(i)
            continue
        if (
            not flags[i]
            and not _has_percent(rows[i])
            and _has_percent(rows[i - 1])
            and _looks_like_label_row(rows[i])
        ):
            bounds.append(i)
    bounds.append(len(rows))

    blocks: list[dict] = []
    for start, end in zip(bounds, bounds[1:]):
        chunk = rows[start:end]
        chunk_flags = flags[start:end]
        titles: list[str] = []
        idx = 0
        while idx < len(chunk) and chunk_flags[idx]:
            values = [c.strip() for c in chunk[idx] if c.strip()]
            if values:
                titles.append(max(set(values), key=values.count))
            idx += 1
        body = chunk[idx:]
        if not body:
            continue
        body_flags = chunk_flags[idx:]
        if any(PERCENT_RE.search(c) for row in body for c in row):
            head_n = header_row_count(body)
        else:
            head_n = 1 if _looks_like_label_row(body[0]) else 0
        table = build_table_from_grid(body, body_flags)
        if head_n != table["headerRowCount"]:
            table = build_table_from_grid(body, body_flags)
            table["headerRowCount"] = head_n
            table["headerZh"] = [[translate(c) or "" for c in r] for r in body[:head_n]] or None
            table["dividerRows"] = [
                i for i, flag in enumerate(body_flags[: len(body)]) if flag and i >= head_n
            ]
        # 表头 rowspan 会延续到紧跟的一行：该行若重复表头的前几列标签，就并进表头
        while head_n > 0 and len(body) > head_n:
            last_head = body[head_n - 1]
            nxt = body[head_n]
            dup = [
                ci
                for ci in range(min(len(last_head), len(nxt)))
                if nxt[ci] and nxt[ci] == last_head[ci]
            ]
            if len(dup) < 2:
                break
            for ci in dup:
                nxt[ci] = ""
            head_n += 1
        if head_n != table["headerRowCount"]:
            table = build_table_from_grid(body, body_flags, head_n)
        if titles:
            merged = " · ".join(titles)
            table["title"] = translate_cell(merged) if translate_cell(merged) else merged
        blocks.append(table)
    return blocks


def build_tables(table) -> list[dict]:
    rows, single_span = table_to_grid(table)
    return split_into_blocks(rows, single_span)


# --------------------------------------------------------------------------- HTTP


def http_get(url: str, cache_name: str | None = None, refresh: bool = False) -> str:
    if cache_name:
        path = RAW / cache_name
        if path.exists() and not refresh:
            return path.read_text(encoding="utf-8")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=45) as resp:
        text = resp.read().decode("utf-8", errors="replace")
    if cache_name:
        RAW.mkdir(parents=True, exist_ok=True)
        (RAW / cache_name).write_text(text, encoding="utf-8")
    return text


# --------------------------------------------------------------------------- CDP


EXTRACT_JS = r"""
(() => {
  const tables = [...document.querySelectorAll("table")].map((tb) => tb.outerHTML);
  const files = [...document.querySelectorAll("a.thread_files__link")].map((a) => ({
    name: (a.textContent || "").trim(),
    url: a.href,
  }));
  const detail = [...document.querySelectorAll("a[href*='m.nexon.com/probability/']")].map((a) => ({
    text: (a.textContent || "").trim(),
    url: a.href,
  }));
  const title = (document.querySelector("h1,h2,[class*=title]") || {}).textContent || document.title;
  return JSON.stringify({ title: (title || "").trim(), tables, files, detail });
})()
"""


class CdpSession:
    def __init__(self, ws):
        self.ws = ws
        self.msg_id = 0

    async def send(self, method: str, params: dict | None = None) -> dict:
        self.msg_id += 1
        mid = self.msg_id
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            raw = json.loads(await self.ws.recv())
            if raw.get("id") == mid:
                if "error" in raw:
                    raise RuntimeError(f"{method} 失败：{raw['error']}")
                return raw.get("result", {})

    async def drain(self, seconds: float) -> None:
        end = time.time() + seconds
        while time.time() < end:
            try:
                await asyncio.wait_for(self.ws.recv(), timeout=0.25)
            except asyncio.TimeoutError:
                continue

    async def evaluate(self, expression: str):
        res = await self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if res.get("exceptionDetails"):
            raise RuntimeError(json.dumps(res["exceptionDetails"], ensure_ascii=False)[:600])
        return res.get("result", {}).get("value")


def find_browser() -> str:
    for path in EDGE_CANDIDATES:
        if os.path.exists(path):
            return path
    found = shutil.which("msedge") or shutil.which("chrome")
    if not found:
        sys.exit("找不到 Edge / Chrome，请在 EDGE_CANDIDATES 里补路径。")
    return found


async def render_threads(thread_ids: list[str], wait: float = 7.0) -> dict[str, dict]:
    """用 headless Edge 渲染板块页，返回 {thread_id: {tables, files, detail}}。"""
    browser = find_browser()
    profile = Path(tempfile.mkdtemp(prefix="aptools-cdp-"))
    proc = subprocess.Popen(
        [
            browser,
            "--headless=new",
            f"--remote-debugging-port={DEBUG_PORT}",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-gpu",
            "--disable-extensions",
            "--lang=ko-KR",
            "--window-size=1440,2400",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    result: dict[str, dict] = {}
    try:
        deadline = time.time() + 30
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json/version", timeout=3) as r:
                    json.loads(r.read().decode())
                break
            except Exception:  # noqa: BLE001
                if time.time() > deadline:
                    raise RuntimeError("CDP 端点启动失败")
                await asyncio.sleep(0.4)

        for thread_id in thread_ids:
            url = THREAD_URL.format(thread_id=thread_id)
            req = urllib.request.Request(
                f"http://127.0.0.1:{DEBUG_PORT}/json/new?{urllib.parse.quote(url, safe='')}",
                method="PUT",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                target = json.loads(resp.read().decode())
            async with websockets.connect(target["webSocketDebuggerUrl"], max_size=64 * 1024 * 1024) as ws:
                session = CdpSession(ws)
                await session.send("Page.enable")
                await session.send("Runtime.enable")
                await session.drain(wait)
                payload = json.loads(await session.evaluate(EXTRACT_JS))
                result[thread_id] = payload
                print(f"  · 板块 {thread_id}：{len(payload['tables'])} 表 / {len(payload['detail'])} 明细链接 / {len(payload['files'])} 附件")
            try:
                urllib.request.urlopen(
                    urllib.request.Request(
                        f"http://127.0.0.1:{DEBUG_PORT}/json/close/{target['id']}", method="GET"
                    ),
                    timeout=5,
                ).read()
            except Exception:  # noqa: BLE001
                pass
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)
    return result


# --------------------------------------------------------------------------- 组装


def parse_detail_page(page_id: str, refresh: bool = False) -> dict:
    url = PAGE_BASE.format(page_id=page_id)
    html = http_get(url, cache_name=f"{page_id}.html", refresh=refresh)
    soup = BeautifulSoup(html, "lxml")
    brand = soup.select_one(".navbar-brand")
    title = norm(brand.get_text(" ", strip=True)) if brand else ""
    title = re.sub(r"\s*(Nexon)?\s*$", "", title).strip() or f"概率明细 {page_id}"

    container = soup.select_one("#excelDataList") or soup.body
    notes: list[dict] = []
    tables: list[dict] = []
    for table in container.find_all("table"):
        tables.extend(build_tables(table))
    # 去掉嵌套在表格里的说明重复：说明取表格外的文本行
    for table in container.find_all("table"):
        table.decompose()
    for chunk in container.find_all(["div", "p", "li"]):
        if chunk.find(["div", "p", "li", "table"]):
            continue
        text = norm(chunk.get_text(" ", strip=True))
        if len(text) >= 6 and all(n["ko"] != text for n in notes):
            notes.append({"ko": text, "zh": translate_note(text)})
    # 韩文规则原文不再进数据：界面上只保留「官方公告」入口，避免整屏韩文
    notes = [n for n in notes if n["zh"]]

    print(f"    - 明细 {page_id}：{title[:40]} / {len(tables)} 表 / {len(notes)} 条说明")
    return {
        "id": page_id,
        "titleKo": title,
        "titleZh": translate_title(title),
        "url": url,
        "notes": notes,
        "tables": tables,
        "rows": sum(len(t["rows"]) for t in tables),
    }


def extract_thread(thread_id: str, title: str, payload: dict) -> dict:
    tables: list[dict] = []
    for raw_html in payload.get("tables", []):
        soup = BeautifulSoup(raw_html, "lxml")
        for table in soup.find_all("table"):
            grid, single_span = table_to_grid(table)
            if len(grid) >= 2:
                tables.extend(split_into_blocks(grid, single_span))

    # 明细链接：按顺序去重，标签用链接文字（바로가기 / 见文末附件）
    detail_links: list[dict] = []
    seen: set[str] = set()
    for link in payload.get("detail", []):
        url = link.get("url") or ""
        m = re.search(r"/probability/(\d+)", url)
        if not m:
            continue
        page_id = m.group(1)
        if page_id in seen:
            continue
        seen.add(page_id)
        detail_links.append({"pageId": page_id, "labelKo": norm(link.get("text")) or "바로가기", "url": url})

    files: list[dict] = []
    for item in payload.get("files", []):
        raw_name = norm(item.get("name"))
        if not raw_name:
            continue
        # 渲染后的链接文字是「文件名 + 体积」，例如 xxx.xlsx84.1KB
        m = re.match(r"^(.*?\.(?:xlsx?|pdf|zip|html?|csv))\s*([\d.]+\s*[KMG]B)?", raw_name, re.I)
        name = m.group(1) if m else raw_name
        size = (m.group(2) or "").replace(" ", "") if m else ""
        files.append({"nameKo": name, "sizeKo": size, "url": item.get("url")})
    return {"titleKo": title, "tables": tables, "links": detail_links, "files": files}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", help="只打印统计，不写数据文件")
    ap.add_argument("--refresh", action="store_true", help="忽略 tools/.cache 里的旧页面")
    ap.add_argument("--no-browser", action="store_true", help="复用 cache 的板块渲染结果")
    args = ap.parse_args()

    CACHE.mkdir(parents=True, exist_ok=True)
    RAW.mkdir(parents=True, exist_ok=True)

    print("① 读取板块列表 …")
    board = json.loads(http_get(BOARD_API))
    threads = board.get("threads", [])
    thread_list = [(str(t["threadId"]), norm(t["title"])) for t in threads]
    total_threads = len(thread_list)
    print(f"   共发现 {total_threads} 个板块")

    rendered_path = CACHE / "threads_rendered.json"
    if args.no_browser and rendered_path.exists():
        rendered = json.loads(rendered_path.read_text(encoding="utf-8"))
        print(f"   复用已渲染缓存：{rendered_path.name}")
    else:
        print(f"② 用 headless Edge 渲染 {total_threads} 个板块页（约 45 秒）…")
        rendered = asyncio.run(render_threads([tid for tid, _ in thread_list]))
        rendered_path.write_text(json.dumps(rendered, ensure_ascii=False), encoding="utf-8")

    sections = []
    for idx, (thread_id, title) in enumerate(thread_list):
        payload = rendered.get(thread_id, {})
        print(f"③ 组装板块 {idx + 1}/{total_threads}：{title}")
        section = extract_thread(thread_id, title, payload)
        section["id"] = resolve_section_id(title, idx)
        section["threadId"] = thread_id
        section["titleZh"] = translate_title(title)
        section["threadUrl"] = THREAD_URL.format(thread_id=thread_id)
        pages = []
        for link in section.pop("links"):
            try:
                pages.append(parse_detail_page(link["pageId"], refresh=args.refresh))
            except Exception as exc:  # noqa: BLE001
                print(f"    ✗ 明细 {link['pageId']} 抓取失败：{exc}")
        section["pages"] = pages
        sections.append(section)

    total_rows = sum(
        p["rows"] for s in sections for p in s["pages"]
    ) + sum(sum(len(t["rows"]) for t in s["tables"]) for s in sections)
    payload = {
        "generatedAt": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        "generatedDate": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d"),
        "source": "azurpromilia.nexon.com/support/probability",
        "sourceUrl": "https://azurpromilia.nexon.com/support/probability",
        "note": "韩文原文由官网抓取，中文仅对照官方术语；角色/物品名保留韩文。",
        "sections": sections,
    }
    print(f"④ 合计 {sum(len(s['pages']) for s in sections)} 个明细页 / {total_rows} 行表格数据")
    if args.probe:
        for s in sections:
            print(f"  [{s['id']}] {s['titleKo']} → {len(s['tables'])} 表 / {len(s['pages'])} 页 / {len(s['files'])} 附件")
        return 0

    out_json = ROOT / "public" / "probability.json"
    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"✓ 写出 {out_json.relative_to(ROOT)}（{out_json.stat().st_size // 1024} KB）")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
