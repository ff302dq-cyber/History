#!/usr/bin/env python3
"""盲派看盘事实包生成器 v1.2（只用标准库，不联网）。

输入四柱（不负责从公历排四柱：节气换月与真太阳时请用万年历 / 排盘 App 定好，
再把四柱交给本脚本）。输出一份 Markdown 事实包：十神、藏干、宾主体用、禄刃原身、
虚实指标、天干地支全部作用关系（带位置与远近）、墓库、旬空（年柱 + 日柱两查）、
驿马、自合柱、夹、拱、连根警示、大运、流年引动扫描。

脚本只列“事实”，不下吉凶结论。结论由看盘的人按 SKILL.md 流程去断。

用法示例：
  python3 paipan_facts.py --pillars "戊辰 己未 庚午 丁亥" --gender 男
  python3 paipan_facts.py --pillars "壬午 甲辰 乙卯 甲申" --gender 男 \
      --birth-year 1942 --qiyun 3 --liunian 2026 --liunian 2027
"""
from __future__ import annotations

import argparse
import itertools
import sys

# ───────────────────────── 基础表 ─────────────────────────
STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
JIAZI = [STEMS[i % 10] + BRANCHES[i % 12] for i in range(60)]

STEM_ELEM = dict(zip(STEMS, "木木火火土土金金水水"))
BRANCH_ELEM = dict(zip(BRANCHES, "水土木木土火火土金金土水"))
YANG = set("甲丙戊庚壬子寅辰午申戌")

HIDDEN = {  # 本气在前
    "子": "癸", "丑": "己癸辛", "寅": "甲丙戊", "卯": "乙", "辰": "戊乙癸",
    "巳": "丙戊庚", "午": "丁己", "未": "己丁乙", "申": "庚壬戊", "酉": "辛",
    "戌": "戊辛丁", "亥": "壬甲",
}
GEN = {"木": "火", "火": "土", "土": "金", "金": "水", "水": "木"}
CTRL = {"木": "土", "土": "水", "水": "火", "火": "金", "金": "木"}

LU = dict(zip(STEMS, "寅卯巳午巳午申酉亥子"))
YANGREN = {"甲": "卯", "丙": "午", "戊": "午", "庚": "酉", "壬": "子"}
YUANSHEN = {"寅": "甲", "卯": "乙", "巳": "丙", "午": "丁", "申": "庚", "酉": "辛", "亥": "壬", "子": "癸"}
TOMB = {"辰": "水", "戌": "火", "未": "木", "丑": "金"}
CHANGSHENG = {"木": "亥", "火": "寅", "金": "巳", "水": "申"}
SIZHENG_OF = {"水": "子", "火": "午", "木": "卯", "金": "酉"}

NAYIN_NAMES = ["海中金", "炉中火", "大林木", "路旁土", "剑锋金", "山头火", "涧下水", "城头土",
               "白蜡金", "杨柳木", "泉中水", "屋上土", "霹雳火", "松柏木", "长流水", "沙中金",
               "山下火", "平地木", "壁上土", "金箔金", "覆灯火", "天河水", "大驿土", "钗钏金",
               "桑柘木", "大溪水", "沙中土", "天上火", "石榴木", "大海水"]
NAYIN = {JIAZI[i]: NAYIN_NAMES[i // 2] for i in range(60)}

POS = ["年", "月", "日", "时"]
PALACE = {
    "年": "祖上-长辈-远方｜少年(约1-18)｜身体:腿足四肢",
    "月": "父母兄弟-单位-同事领导-学业｜青年(约18-35)｜身体:躯干",
    "日": "日干=我；日支=配偶宫-现居-私产｜中年(约35-55)｜身体:脏腑心脑",
    "时": "子女-晚辈学生下属-门户-车｜晚年(约55后)｜身体:头面官窍",
}

# ── 天干关系
STEM_HE = {frozenset("甲己"): "土", frozenset("乙庚"): "金", frozenset("丙辛"): "水",
           frozenset("丁壬"): "木", frozenset("戊癸"): "火"}
STEM_CHONG = [frozenset(p) for p in ("甲庚", "乙辛", "丙壬", "丁癸")]

# ── 地支关系（本派口径）
LIUHE = {frozenset("子丑"): "合中带克-合制(略逊)", frozenset("寅亥"): "合制效率较低",
         frozenset("卯戌"): "合中带克-合制(次高)", frozenset("辰酉"): "合制效率较低",
         frozenset("巳申"): "合中带克-合制(最高)", frozenset("午未"): "相生之合-不作制论"}
ANHE = {frozenset("寅丑"): "暗合(寅丑,略差)", frozenset("午亥"): "暗合(午亥,次高)",
        frozenset("卯申"): "暗合(卯申,次高)"}
SANHE = [("申子辰", "水"), ("亥卯未", "木"), ("寅午戌", "火"), ("巳酉丑", "金")]
SANHUI = [("寅卯辰", "木"), ("巳午未", "火"), ("申酉戌", "金"), ("亥子丑", "水")]
CHONG = {frozenset("子午"): "子午冲(须一方之党压倒另一方)", frozenset("卯酉"): "卯酉冲(须一方之党压倒另一方-金克木单向)",
         frozenset("寅申"): "寅申冲(效率次高-金克木单向)", frozenset("巳亥"): "巳亥冲(效率次高)",
         frozenset("辰戌"): "辰戌冲(库冲-开库/制库-效率最高档)", frozenset("丑未"): "丑未冲(库冲-开库/制库-效率最高档)"}
CHUAN = {frozenset("子未"): "子未穿(相克带穿-最重-可相制)", frozenset("卯辰"): "卯辰穿(相克带穿-最重-可相制)",
         frozenset("酉戌"): "酉戌穿(相克带穿-最重-可相制)", frozenset("丑午"): "丑午穿(相生来穿-力大-可相制)",
         frozenset("寅巳"): "寅巳穿(相生来穿-只伤不制)", frozenset("申亥"): "申亥穿(最弱-相生不能制)"}
PO = {frozenset("子卯"): "子卯破(本派以破论-非刑)", frozenset("卯午"): "卯午破"}
XING3 = ["寅巳申", "丑未戌"]
XING2_LIB = {frozenset("未戌"): "未戌刑(刑库-效率最高档)", frozenset("丑戌"): "丑戌刑(刑库-效率最高档)"}
GONG = [("亥未", "卯", "木"), ("寅戌", "午", "火"), ("巳丑", "酉", "金"), ("申辰", "子", "水")]
ZIHE = {"丁亥": "地支能合克天干", "己亥": "地支能合克天干", "辛巳": "地支能合克天干",
        "癸巳": "地支能合克天干", "壬午": "自合", "甲午": "自合", "戊子": "自合",
        "丙戌": "须逢未刑方论自合", "壬戌": "须逢未刑方论自合"}
LIANGEN = {"丁巳", "丙午", "丁未", "乙亥", "乙卯", "甲寅", "甲辰", "乙未", "庚申", "辛酉", "辛丑"}
JUE = {frozenset("子巳"): "子巳（水绝于巳）", frozenset("亥午"): "亥午（火绝于亥）",
       frozenset("酉寅"): "酉寅（木绝于酉）", frozenset("卯申"): "卯申（木绝于申）"}
WUHU = {"甲": "丙", "己": "丙", "乙": "戊", "庚": "戊", "丙": "庚", "辛": "庚", "丁": "壬", "壬": "壬", "戊": "甲", "癸": "甲"}
MONTH_START = ["2/4", "3/6", "4/5", "5/6", "6/6", "7/7", "8/8", "9/8", "10/8", "11/7", "12/7", "次年1/6"]
YIMA = {"申": "寅", "子": "寅", "辰": "寅", "寅": "申", "午": "申", "戌": "申",
        "巳": "亥", "酉": "亥", "丑": "亥", "亥": "巳", "卯": "巳", "未": "巳"}

# OCR / 手误形近字
FIX_BRANCH = {"已": "巳", "己": "巳", "戍": "戌", "末": "未", "西": "酉", "牛": "午", "印": "卯"}
FIX_STEM = {"已": "己", "巳": "己"}


# ───────────────────────── 计算函数 ─────────────────────────
def shishen(day: str, x: str) -> str:
    de, xe = STEM_ELEM[day], STEM_ELEM[x]
    same = (day in YANG) == (x in YANG)
    if de == xe:
        return "比肩" if same else "劫财"
    if GEN[de] == xe:
        return "食神" if same else "伤官"
    if GEN[xe] == de:
        return "偏印" if same else "正印"
    if CTRL[de] == xe:
        return "偏财" if same else "正财"
    return "七杀" if same else "正官"


def tiyong(ss: str) -> str:
    if ss in ("比肩", "劫财", "正印", "偏印"):
        return "体"
    if ss in ("正财", "偏财", "正官", "七杀"):
        return "用"
    return "偏体(可体可用)" if ss == "食神" else "偏用(可体可用)"


def xunkong(pillar: str) -> str:
    i = JIAZI.index(pillar)
    head = i - i % 10
    nxt = JIAZI[(head + 10) % 60][1]
    b = BRANCHES.index(nxt)
    return BRANCHES[b] + BRANCHES[(b + 1) % 12], JIAZI[head]


def year_ganzhi(y: int) -> str:
    return JIAZI[(y - 4) % 60]


def dist_word(i: int, j: int) -> str:
    d = abs(i - j)
    return "紧贴" if d == 1 else ("同柱" if d == 0 else ("隔一柱" if d == 2 else "遥隔"))


def normalize(raw: str):
    notes = []
    parts = raw.replace("，", " ").replace(",", " ").split()
    if len(parts) == 1 and len(parts[0]) == 8:
        parts = [parts[0][i:i + 2] for i in range(0, 8, 2)]
    if len(parts) != 4 or any(len(p) != 2 for p in parts):
        sys.exit("四柱格式不对：请写成“甲子 乙丑 丙寅 丁卯”这样四组干支。")
    out = []
    for k, p in enumerate(parts):
        s, b = p[0], p[1]
        if s not in STEMS and s in FIX_STEM:
            notes.append(f"{POS[k]}干“{s}”按形近字校正为“{FIX_STEM[s]}”")
            s = FIX_STEM[s]
        if b not in BRANCHES and b in FIX_BRANCH:
            notes.append(f"{POS[k]}支“{b}”按形近字校正为“{FIX_BRANCH[b]}”")
            b = FIX_BRANCH[b]
        if s not in STEMS or b not in BRANCHES:
            sys.exit(f"{POS[k]}柱“{p}”不是合法干支，请核对。")
        if (s in YANG) != (b in YANG):
            sys.exit(f"{POS[k]}柱“{s}{b}”阴阳不配（阳干只配阳支），四柱可能抄错了。")
        out.append(s + b)
    return out, notes


# ───────────────────────── 关系扫描 ─────────────────────────
def stem_relations(items):
    """items: list of (label, stem, idx)；idx 用于远近（大运流年记为 None）。"""
    rows = []
    for (la, a, ia), (lb, b, ib) in itertools.combinations(items, 2):
        if a == b:
            continue
        d = dist_word(ia, ib) if ia is not None and ib is not None else "运岁"
        key = frozenset(a + b)
        if key in STEM_HE:
            rows.append(f"{la}{a}-{lb}{b}　五合（{d}）——只论合不论化；阳干合阴为“合财”、阴干合阳为“合官”")
        if key in STEM_CHONG:
            rows.append(f"{la}{a}-{lb}{b}　天干四冲（{d}）——克且主变动；谁冲走谁、谁受损看判干冲必查的根气对比")
        ea, eb = STEM_ELEM[a], STEM_ELEM[b]
        for x, ex, lx, y, ey, ly in ((a, ea, la, b, eb, lb), (b, eb, lb, a, ea, la)):
            if CTRL[ex] == ey and key not in STEM_CHONG:
                kind = "阳克阳-有情之克(制而可用)" if (x in YANG and y in YANG) else "带伤之克"
                rows.append(f"{lx}{x} 克 {ly}{y}（{d}）——{kind}")
    return rows


def branch_relations(items):
    """items: list of (label, branch, idx)。"""
    rows = []
    for (la, a, ia), (lb, b, ib) in itertools.combinations(items, 2):
        d = dist_word(ia, ib) if ia is not None and ib is not None else "运岁"
        if a == b:
            if a in "辰午酉亥":
                rows.append(f"{la}{a}-{lb}{b}　同字（本派：辰午酉亥自刑不应验）")
            continue
        key = frozenset(a + b)
        for table, tag in ((LIUHE, "六合"), (ANHE, ""), (CHONG, ""), (CHUAN, ""), (PO, ""), (XING2_LIB, "")):
            if key in table:
                rows.append(f"{la}{a}-{lb}{b}　{(tag + '-') if tag else ''}{table[key]}（{d}）")
        for trio, el in SANHE:
            if a in trio and b in trio:
                mid = trio[1]
                if mid in (a, b):
                    rows.append(f"{la}{a}-{lb}{b}　半合{el}局（中神{mid}，{d}）——气归中神")
        for pair, missing, el in GONG:
            if key == frozenset(pair):
                rows.append(f"{la}{a}-{lb}{b}　拱{el}局（虚拱{missing}，{d}）——只增势不计功；运岁补上{missing}即由虚转实")
    return rows


def triple_scan(branches_all):
    """branches_all: list of (label, branch)。查三刑、三合、三会是否三字俱全。"""
    have = {}
    for lab, b in branches_all:
        have.setdefault(b, []).append(lab)
    rows = []
    for trio in XING3:
        present = [c for c in trio if c in have]
        if len(present) == 3:
            rows.append(f"三刑齐：{trio}（" + "、".join(f"{c}@{'/'.join(have[c])}" for c in trio) + "）——三字俱现，刑意明显")
        elif len(present) == 2:
            rows.append(f"三刑缺一：见{''.join(present)}，缺{''.join(c for c in trio if c not in have)}——两字按穿/冲/合单论，等运岁补齐")
    for trio, el in SANHE:
        if all(c in have for c in trio):
            rows.append(f"三合{el}局全：{trio}")
    for trio, el in SANHUI:
        if all(c in have for c in trio):
            rows.append(f"三会{el}方全：{trio}（只成势成党，不算做功、不计功量）")
    return rows


def tomb_scan(pillars, day):
    rows = []
    stems = [(POS[i], p[0]) for i, p in enumerate(pillars)]
    brs = [(POS[i], p[1]) for i, p in enumerate(pillars)]
    for i, (lab, b) in enumerate(brs):
        if b not in TOMB:
            continue
        el = TOMB[b]
        ten = [shishen(day, s) for s in STEMS if STEM_ELEM[s] == el]
        stored = "/".join(sorted(set(t[-2:] if len(t) > 2 else t for t in ten)))
        rows.append(f"{lab}支{b}＝{el}之墓库（对日主而言收的是：{stored}）")
        # 长生点见墓 = 入墓；四正见墓 = 拱局
        cs, sz = CHANGSHENG[el], SIZHENG_OF[el]
        for lab2, b2 in brs:
            if lab2 == lab:
                continue
            if b2 == cs:
                rows.append(f"　└ {lab2}支{b2}（{el}长生点）见{b}墓 → 入墓")
            if b2 == sz:
                rows.append(f"　└ {lab2}支{b2}（{el}四正）见{b}墓 → 当拱局看，不作入墓")
        for lab2, s2 in stems:
            if STEM_ELEM[s2] == el:
                if lab2 == lab:
                    rows.append(f"　└ {lab2}干{s2}坐{b}：天干坐墓，不算入墓")
                else:
                    rows.append(f"　└ {lab2}干{s2}属{el}，与{b}库同盘（是否入墓看远近与其他作用）")
        for lab2, b2 in brs:
            if lab2 != lab and BRANCH_ELEM[b2] == el and b2 not in (cs, sz):
                rows.append(f"　└ {lab2}支{b2}同属{el}，与{b}库同盘（入墓/出墓看远近、合冲与运岁）")
        cnt = sum(1 for _, b2 in brs if BRANCH_ELEM[b2] == el) + sum(1 for _, s2 in stems if STEM_ELEM[s2] == el)
        if cnt >= 2:
            rows.append(f"　└ {el}字在局中见{cnt}个：符合“多而墓之”的条件，需结合远近判断")
        opener = {"辰": "戌", "戌": "辰", "丑": "未", "未": "丑"}[b]
        if any(b2 == opener for _, b2 in brs):
            rows.append(f"　└ 局中有{opener}冲{b}：墓库被冲开（开库/制库）")
        elif b in "丑未" and "戌" in [x for _, x in brs]:
            rows.append(f"　└ 局中有戌刑{b}：刑库（开动）")
        elif b == "戌" and any(x in "丑未" for _, x in brs):
            pass
        else:
            rows.append(f"　└ 原局无冲刑开此库：库闭，库中之物待运岁冲开方可取用")
    if "丑" in [b for _, b in brs] or "未" in [b for _, b in brs]:
        if "辰" in [b for _, b in brs]:
            rows.append("注：丑未皆可入辰墓（入墓五原则之五）")
    return rows


def root_and_support(pillars, day):
    rows = []
    br_hidden = [(POS[i], p[1], HIDDEN[p[1]]) for i, p in enumerate(pillars)]
    for i, p in enumerate(pillars):
        s = p[0]
        el = STEM_ELEM[s]
        roots = [f"{lab}支{b}" + ("(本气)" if STEM_ELEM[h[0]] == el else "(余气)")
                 for lab, b, h in br_hidden if any(STEM_ELEM[x] == el for x in h)]
        gens = []
        for j, q in enumerate(pillars):
            if j != i and GEN[STEM_ELEM[q[0]]] == el and abs(j - i) == 1:
                gens.append(f"{POS[j]}干{q[0]}")
        if GEN[BRANCH_ELEM[p[1]]] == el:
            gens.append(f"坐下{p[1]}")
        if roots and gens:
            state = "有根有生→实"
        elif roots:
            state = "有根→偏实"
        elif gens:
            state = "无根有生→偏虚"
        else:
            state = "无根无生→虚透"
        rows.append(f"{POS[i]}干{s}（{shishen(day, s) if i != 2 else '日主'}）：根={('、'.join(roots) or '无')}；贴身之生={('、'.join(gens) or '无')}　〔{state}〕")
    return rows


def wood_life(pillars):
    rows = []
    allb = [p[1] for p in pillars]
    alls = [p[0] for p in pillars]
    water = any(s in "壬癸" for s in alls) or any(b in "子亥" for b in allb)
    for i, p in enumerate(pillars):
        if p[0] in "甲乙":
            root = any("甲" in HIDDEN[b] or "乙" in HIDDEN[b] for b in allb)
            tag = "活木(有根有水)" if root and water else "死木倾向(" + ("无根" if not root else "") + ("无水" if not water else "") + ")"
            rows.append(f"{POS[i]}干{p[0]}：{tag}")
    return rows


def dayun_list(pillars, gender, n, qiyun, birth_year):
    forward = (pillars[0][0] in YANG) == (gender == "男")
    idx = JIAZI.index(pillars[1])
    out = []
    for k in range(1, n + 1):
        gz = JIAZI[(idx + k) % 60] if forward else JIAZI[(idx - k) % 60]
        if qiyun is not None:
            a0 = qiyun + (k - 1) * 10
            span = f"{a0}-{a0 + 9}岁"
            if birth_year:
                span += f"（约{birth_year + a0}-{birth_year + a0 + 9}年）"
        else:
            span = "（起运岁数未给）"
        out.append((gz, span))
    return forward, out


def party(chars, elem):
    """chars: 一组干支字。同党：同五行之字，加上生它之字（地支取本气）。只列字，不打分。"""
    same, gen = [], []
    for c in chars:
        e = STEM_ELEM[c] if c in STEMS else STEM_ELEM[HIDDEN[c][0]]
        if e == elem:
            same.append(c)
        elif GEN[e] == elem:
            gen.append(c)
    return same, gen


def chong_support(chars, a, b):
    ea, eb = STEM_ELEM[HIDDEN[a][0]], STEM_ELEM[HIDDEN[b][0]]
    sa, ga = party(chars, ea)
    sb, gb = party(chars, eb)
    def side(x, e, same, gen):
        return f"{x}({e})党 同类{'、'.join(same) or '无'} 生扶{'、'.join(gen) or '无'}"
    return (f"判冲必查：{side(a, ea, sa, ga)}　vs　{side(b, eb, sb, gb)}"
            "（含冲者自身；双方党势自己比，悬殊才论冲坏，否则读冲动、冲起）")


def stem_power(stem, stems, branches):
    """天干的根和生扶。stems / branches: [(标签, 字)]，原局和在场的运岁一起给。
    根只认地支藏干里同五行的干；印是生，算生扶不算根。只列字，不打分，强弱交给模型比。"""
    el = STEM_ELEM[stem]
    roots, helps = [], []
    for lab, b in branches:
        hid = HIDDEN[b]
        if STEM_ELEM[hid[0]] == el:
            roots.append(f"{lab}{b}(本气)")
        elif any(STEM_ELEM[h] == el for h in hid[1:]):
            roots.append(f"{lab}{b}(余气)")
        elif GEN[STEM_ELEM[hid[0]]] == el:
            helps.append(f"{lab}{b}")
    for lab, s2 in stems:
        if STEM_ELEM[s2] == el:
            helps.append(f"{lab}{s2}(同类)")
        elif GEN[STEM_ELEM[s2]] == el:
            helps.append(f"{lab}{s2}")
    return roots, helps


def stem_clash_support(a, la, b, lb, stems, branches):
    """天干冲的根气对比：stems 里要去掉冲的双方自己"""
    others = [(l, x) for l, x in stems if (l, x) not in ((la, a), (lb, b))]
    ra, ha = stem_power(a, others, branches)
    rb, hb = stem_power(b, others, branches)
    def side(lab, x, r, h):
        return f"{lab}{x}({STEM_ELEM[x]}) 根={'、'.join(r) or '无'} 生扶={'、'.join(h) or '无'}"
    return (f"判干冲必查：{side(la, a, ra, ha)}　vs　{side(lb, b, rb, hb)}"
            "（双方根气自己比：悬殊时强的一方冲走弱的一方，弱方才受损；势均读双方都动）")


def si_state(stems, brs):
    if "巳" not in brs:
        return None
    wood = any(s in "甲乙" for s in stems) or any(b in "寅卯" for b in brs)
    cy = [b for b in brs if b in "丑酉"]
    if cy and not wood:
        return "巳火双重性：见" + "".join(cy) + "而少木生 → 倾向归顺于金（不克金）"
    if wood and not cy:
        return "巳火双重性：有木生、无丑酉 → 克金"
    if wood and cy:
        return "巳火双重性：木生与丑酉并见 → 两说，需看远近与运岁（运能让巳变脸）"
    return "巳火双重性：无木生、无丑酉 → 力量平平，看运岁"


def lingshuo(items):
    """另说关系：本派主断不认，只列出供对照。items: (label, branch)"""
    rows = []
    for (la, a), (lb, b) in itertools.combinations(items, 2):
        key = frozenset(a + b)
        if key in JUE:
            rows.append(f"{la}{a}-{lb}{b}　绝：{JUE[key]}（苏派、面授笔记用；段派主断不认）")
        if key == frozenset("子巳"):
            rows.append(f"{la}{a}-{lb}{b}　藏干戊癸合（传统暗合；段派不认，全藏干合会让66组里30组成暗合）")
    return rows


# ───────────────────────── 输出 ─────────────────────────
def build(args):
    pillars, notes = normalize(args.pillars)
    day = pillars[2][0]
    L = []
    w = L.append
    w(f"# 盲派看盘事实包　{' '.join(pillars)}　（{args.gender}命）")
    w("")
    w("> 本包只列事实，不下吉凶。四柱以用户给定为准：CONFIRMED BY USER, DO NOT RECALCULATE。")
    if notes:
        w("> 形近字校正：" + "；".join(notes))
    w("")

    w("## 一、盘面")
    w("")
    w("| 柱 | 干支 | 天干十神 | 天干体用 | 地支藏干（十神） | 纳音 | 宫位 |")
    w("|---|---|---|---|---|---|---|")
    for i, p in enumerate(pillars):
        s, b = p
        ss = "日主" if i == 2 else shishen(day, s)
        ty = "主(我)" if i == 2 else tiyong(ss)
        hid = "、".join(f"{h}{shishen(day, h)}" for h in HIDDEN[b])
        w(f"| {POS[i]} | {p} | {ss} | {ty} | {b}：{hid} | {NAYIN[p]} | {PALACE[POS[i]]} |")
    w("")

    w("## 二、宾主分层")
    w("")
    w("- 第一层：日干为主，年月时三干为宾。")
    w("- 第二层：日柱为主（我与配偶＝我的家），年、月、时柱为宾。")
    w("- 第三层：日、时柱为主（小家庭），年、月柱为宾。")
    w("- 第四层：四柱为主，大运流年为宾。")
    zhu = []
    for i in (2, 3):
        b = pillars[i][1]
        zhu.append(f"{POS[i]}支{b}藏" + "、".join(f"{h}{shishen(day, h)}" for h in HIDDEN[b]))
    zhu.insert(0, f"时干{pillars[3][0]}{shishen(day, pillars[3][0])}")
    w("- 主位（日支＋时柱）所含：" + "；".join(zhu))
    cai_guan = []
    for i, p in enumerate(pillars):
        for kind, chars in (("干", p[0]), ("支", HIDDEN[p[1]])):
            for c in chars:
                if i == 2 and kind == "干":
                    continue
                ss = shishen(day, c)
                if ss in ("正财", "偏财", "正官", "七杀"):
                    seat = "主位" if i >= 2 else "宾位"
                    vis = "透" if kind == "干" else "藏"
                    cai_guan.append(f"{ss}{c}@{POS[i]}{kind}（{seat}-{vis}）")
    w("- 财官落点：" + ("；".join(cai_guan) if cai_guan else "原局无财官（含藏干）"))
    w("")

    w("## 三、禄-刃-原身-干支互通")
    w("")
    brs = [p[1] for p in pillars]
    stems = [p[0] for p in pillars]
    w(f"- 日主{day}之禄＝{LU[day]}：" + ("、".join(f"{POS[i]}支" for i, b in enumerate(brs) if b == LU[day]) or "原局不见"))
    if day in YANGREN:
        w(f"- 日主{day}之羊刃＝{YANGREN[day]}：" + ("、".join(f"{POS[i]}支" for i, b in enumerate(brs) if b == YANGREN[day]) or "原局不见"))
    else:
        w("- 阴干无羊刃")
    for i, s in enumerate(stems):
        hits = [POS[j] + "支" for j, b in enumerate(brs) if b == LU[s]]
        if hits:
            w(f"- {POS[i]}干{s}之禄{LU[s]}见于" + "、".join(hits) + "（干入支行权）")
    for j, b in enumerate(brs):
        ys = YUANSHEN.get(b)
        if ys and ys in stems:
            w(f"- {POS[j]}支{b}之原身{ys}透于" + "、".join(POS[i] + "干" for i, s in enumerate(stems) if s == ys) + "（支在干做事）")
    if day in "丙戊" and "巳" in brs or day in "丁己" and "午" in brs:
        w("- 丙戊同禄巳、丁己同禄午：半通禄关系需留意（兄弟般亲缘，财有我份）")
    if day == "丁" and "未" in brs:
        w("- 丁见未：半个禄")
    if day == "癸" and "丑" in brs:
        w("- 癸见丑：半个禄")
    w("- 辰戌丑未无原身")
    w("")

    w("## 四、天干虚实指标")
    w("")
    for r in root_and_support(pillars, day):
        w("- " + r)
    for r in wood_life(pillars):
        w("- 木之死活：" + r)
    w("")

    w("## 五、原局作用关系")
    w("")
    sitems = [(POS[i] + "干", p[0], i) for i, p in enumerate(pillars)]
    bitems = [(POS[i] + "支", p[1], i) for i, p in enumerate(pillars)]
    srel = stem_relations(sitems)
    brel = branch_relations(bitems)
    w("**天干**")
    w("")
    for r in srel or ["无合冲克"]:
        w("- " + r)
    w("")
    w("**地支**")
    w("")
    for r in brel or ["无两两作用"]:
        w("- " + r)
    for r in triple_scan([(POS[i] + "支", p[1]) for i, p in enumerate(pillars)]):
        w("- " + r)
    allchars = stems + brs
    chart_st = [(POS[i] + "干", x) for i, x in enumerate(stems)]
    chart_br = [(POS[i] + "支", x) for i, x in enumerate(brs)]
    for i, j in itertools.combinations(range(4), 2):
        if frozenset(stems[i] + stems[j]) in STEM_CHONG:
            w(f"- {POS[i]}干{stems[i]}-{POS[j]}干{stems[j]}　" + stem_clash_support(
                stems[i], POS[i] + "干", stems[j], POS[j] + "干", chart_st, chart_br))
    for i, j in itertools.combinations(range(4), 2):
        if frozenset(brs[i] + brs[j]) in CHONG:
            w(f"- {POS[i]}支{brs[i]}-{POS[j]}支{brs[j]}　" + chong_support(allchars, brs[i], brs[j]))
    st = si_state(stems, brs)
    if st:
        w("- " + st)
    w("")
    ls = lingshuo([(POS[i] + "支", b) for i, b in enumerate(brs)])
    if ls:
        w("**另说关系（主断不用，仅对照）**")
        w("")
        for r in ls:
            w("- " + r)
        w("")
    w("**干支同柱 / 自合 / 夹 / 同字**")
    w("")
    for i, p in enumerate(pillars):
        if p in ZIHE:
            w(f"- {POS[i]}柱{p}：自合柱（{ZIHE[p]}）")
    for i in (1, 2):
        if brs[i - 1] == brs[i + 1] and brs[i - 1] != brs[i]:
            w(f"- {POS[i - 1]}{POS[i + 1]}两{brs[i - 1]}夹{POS[i]}支{brs[i]}：围拱或围制之意（先看十神关系定拱定制）")
    for b in set(brs):
        idx = [i for i, x in enumerate(brs) if x == b]
        if len(idx) >= 2:
            tag = "年时同字包局（包住月日两柱；包住之字若不被制，此层只给半信）" if idx[0] == 0 and idx[-1] == 3 else "同字重见"
            w(f"- {'、'.join(POS[i] + '支' for i in idx)}皆{b}：{tag}")
    w("")

    w("## 六、墓库")
    w("")
    for r in tomb_scan(pillars, day) or ["原局无辰戌丑未"]:
        w("- " + r)
    w("")

    w("## 七、旬空（年柱、日柱两查）")
    w("")
    for i in (0, 2):
        kong, head = xunkong(pillars[i])
        hit = [f"{POS[j]}支{b}" for j, b in enumerate(brs) if b in kong]
        w(f"- {POS[i]}柱{pillars[i]}属{head}旬，空{kong}：" + ("落空者 " + "、".join(hit) if hit else "本盘四支不落"))
    w("- 提醒：落空先查“有无被填实的条件”（有根有生、被合、被刑冲引动、运岁填实），再决定是否按务虚/减等读。")
    w("")

    w("## 八、驿马")
    w("")
    for i in (0, 2):
        m = YIMA[brs[i]]
        hit = [f"{POS[j]}支" for j, b in enumerate(brs) if b == m]
        w(f"- 以{POS[i]}支{brs[i]}起：驿马在{m}，" + ("见于" + "、".join(hit) if hit else "原局不见（运岁见之亦动）"))
    w("- 驿马逢合则停")
    w("")

    w("## 九、边界警示")
    w("")
    if pillars[2] in LIANGEN:
        w(f"- ⚠ 日柱{pillars[2]}属连根之柱：其字被冲制则伤身，做功论在此让位于生死边界；运岁直冲此柱之年标红线，只提示不宜大动作，不下病寿断语。")
    else:
        w("- 日柱不在连根清单内（仍需人工检查透干相生的“连体”）")
    w("")

    if args.gender:
        fwd, dy = dayun_list(pillars, args.gender, args.dayun_count, args.qiyun, args.birth_year)
        w("## 十、大运")
        w("")
        w(f"- 排法：{'顺排' if fwd else '逆排'}（{pillars[0][0]}{'阳' if pillars[0][0] in YANG else '阴'}年{args.gender}命）")
        if args.qiyun is None:
            w("- 起运岁数未给：请从排盘 App 抄起运岁数，用 --qiyun 传入，才能对上年份。")
        w("")
        w("| 步 | 大运 | 十神(干/支本气) | 年龄 | 与原局主要作用 |")
        w("|---|---|---|---|---|")
        for k, (gz, span) in enumerate(dy, 1):
            rel = summarize_trigger(pillars, gz, label="运")
            w(f"| {k} | {gz} | {shishen(day, gz[0])}/{shishen(day, HIDDEN[gz[1]][0])} | {span} | {rel} |")
        w("")

        if args.liunian:
            w("## 十一、流年引动扫描")
            w("")
            for y in args.liunian:
                ln = year_ganzhi(y)
                cur = None
                if args.qiyun is not None and args.birth_year:
                    age = y - args.birth_year
                    k = (age - args.qiyun) // 10
                    if 0 <= k < len(dy):
                        cur = dy[k][0]
                w(f"### {y} {ln}（以立春换年）" + (f"　所在大运 {cur}" if cur else ""))
                w("")
                for r in trigger(pillars, ln, "流年", [("大运", cur)]):
                    w("- " + r)
                w("")

        if args.liuyue:
            w("## 十二、流月扫描")
            w("")
            w("> 月界按节气近似日期（前后差一天），临界日请对照万年历。")
            w("")
            for y in args.liuyue:
                ln = year_ganzhi(y)
                for mz, start in month_pillars(y):
                    cur = None
                    if args.qiyun is not None and args.birth_year:
                        k = (y - args.birth_year - args.qiyun) // 10
                        if 0 <= k < len(dy):
                            cur = dy[k][0]
                    w(f"### {y} {mz}月（约{start}起）")
                    w("")
                    for r in trigger(pillars, mz, "流月", [("大运", cur), ("流年", ln)]):
                        w("- " + r)
                    w("")
    w("---")
    w("脚本到此为止。下一步按 SKILL.md：宾主 → 体用 → 找功 → 净度 → 功量 → 取象四门 → 运岁 → 存疑与待校准清单。")
    return "\n".join(L)


def pair_relations(pillars, extra_stem, extra_branch, label):
    """只算原局四柱与某一运岁字之间的关系。"""
    rows = []
    for i, p in enumerate(pillars):
        rows += stem_relations([(POS[i] + "干", p[0], i), (label, extra_stem, None)])
        rows += branch_relations([(POS[i] + "支", p[1], i), (label, extra_branch, None)])
    return rows


def summarize_trigger(pillars, gz, label):
    short = []
    for r in pair_relations(pillars, gz[0], gz[1], label):
        short.append(r.split("（")[0].split("——")[0].replace("　", " "))
    return "；".join(short[:6]) or "无明显合冲刑穿"


def trigger(pillars, gz, label, ctx):
    """运岁引动扫描。gz: 该流年／流月干支；ctx: [(标签, 干支)]，作为同时在场的大运、流年。"""
    day = pillars[2][0]
    ctx = [(l, g) for l, g in ctx if g]
    rows = [f"{label}{gz}：干{shishen(day, gz[0])}，支本气{shishen(day, HIDDEN[gz[1]][0])}"]
    rows += pair_relations(pillars, gz[0], gz[1], label)
    for l, g in ctx:
        rows += stem_relations([(l, g[0], None), (label, gz[0], None)])
        rows += branch_relations([(l, g[1], None), (label, gz[1], None)])
    chart_b = [(POS[i] + "支", p[1]) for i, p in enumerate(pillars)]
    base_items = chart_b + [(l, g[1]) for l, g in ctx]
    base = set(triple_scan(base_items))
    for r in triple_scan(base_items + [(label, gz[1])]):
        if r not in base and "缺一" not in r:
            rows.append("★ 运岁补齐：" + r)
    allchars = [p[0] for p in pillars] + [p[1] for p in pillars] + [g[0] for _, g in ctx] + [g[1] for _, g in ctx] + [gz[0], gz[1]]
    for i, p in enumerate(pillars):
        if frozenset(p[1] + gz[1]) in CHONG:
            rows.append(f"{label}{gz[1]}冲{POS[i]}支{p[1]}　" + chong_support(allchars, p[1], gz[1]))
    all_st = [(POS[i] + "干", p[0]) for i, p in enumerate(pillars)] + [(l, g[0]) for l, g in ctx] + [(label, gz[0])]
    all_br = [(POS[i] + "支", p[1]) for i, p in enumerate(pillars)] + [(l, g[1]) for l, g in ctx] + [(label, gz[1])]
    yun = {l for l, _ in ctx} | {label}
    for (la, a), (lb, b) in itertools.combinations(all_st, 2):
        if frozenset(a + b) in STEM_CHONG and (la in yun or lb in yun):
            rows.append(f"{la}{a}冲{lb}{b}　" + stem_clash_support(a, la, b, lb, all_st, all_br))
    for x in lingshuo(chart_b + [(label, gz[1])]):
        if label in x:
            rows.append("另说：" + x)
    hidden_only = {h for p in pillars for h in HIDDEN[p[1]]} - {p[0] for p in pillars}
    if gz[0] in hidden_only:
        where = [POS[i] + "支" for i, p in enumerate(pillars) if gz[0] in HIDDEN[p[1]]]
        rows.append(f"虚实转换：{label}{gz[0]}透出原局只藏于{'、'.join(where)}之字（由藏转透之应期）")
    brs = [p[1] for p in pillars]
    for i in (0, 2):
        kong, _ = xunkong(pillars[i])
        chart_kong = [b for b in brs if b in kong]
        if gz[1] in chart_kong:
            rows.append(f"填实：原局落{POS[i]}柱旬空之{gz[1]}，逢{label}同字填实")
        elif gz[1] in kong:
            solve = [f"{POS[j]}支{b}" for j, b in enumerate(brs)
                     if frozenset(b + gz[1]) in LIUHE or frozenset(b + gz[1]) in ANHE or frozenset(b + gz[1]) in CHONG]
            rows.append(f"带空：{label}{gz[1]}本身落{POS[i]}柱旬空（原局无此字可填）；"
                        + (f"被{'、'.join(solve)}合／冲，可解空" if solve else "原局无合冲解之，偏虚"))
    for pair, missing, el in GONG:
        if all(c in brs for c in pair) and gz[1] == missing:
            rows.append(f"拱局补实：原局{pair}虚拱之{missing}由{label}补上，{el}局由虚转实")
    if gz[1] == LU[day]:
        rows.append("日主之禄到位")
    if YANGREN.get(day) == gz[1]:
        rows.append("日主羊刃到位")
    if pillars[2] in LIANGEN and frozenset(pillars[2][1] + gz[1]) in CHONG:
        rows.append(f"⚠ {label}冲连根日柱{pillars[2]}：红线，只提示不宜大动作")
    return rows


def month_pillars(year):
    ys = year_ganzhi(year)[0]
    s0 = STEMS.index(WUHU[ys])
    order = "寅卯辰巳午未申酉戌亥子丑"
    return [(STEMS[(s0 + k) % 10] + order[k], MONTH_START[k]) for k in range(12)]


def main():
    ap = argparse.ArgumentParser(description="盲派看盘事实包")
    ap.add_argument("--pillars", required=True, help="四柱，如“戊辰 己未 庚午 丁亥”")
    ap.add_argument("--gender", required=True, choices=["男", "女"])
    ap.add_argument("--birth-year", type=int, help="出生公历年（用于把大运岁数换成年份）")
    ap.add_argument("--qiyun", type=int, help="起运岁数（从排盘 App 抄）")
    ap.add_argument("--dayun-count", type=int, default=8)
    ap.add_argument("--liunian", type=int, action="append", help="要扫描的流年，可多次给出")
    ap.add_argument("--liuyue", type=int, action="append", help="要逐月扫描的年份（立春起十二个月），可多次给出")
    args = ap.parse_args()
    print(build(args))


if __name__ == "__main__":
    main()
