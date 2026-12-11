#!/usr/bin/env python3
"""子平事实包生成器（只用标准库，不联网）。

输入四柱 + 性别（四柱可先用同目录 paipan.py 从公历生日排出）。输出 Markdown 事实包：
  一  四柱总表（十神、藏干、长生）
  二  月令与季候（旺相休囚死、寒暖燥湿）
  三  透干通根表（每个天干的根）
  四  日主强弱四维证据（得令 / 得地 / 得生 / 得助，附克泄耗力量）
  五  取格降级链 → 格局候选 + 成败要点自检
  六  特殊格筛查（专旺 / 从格 / 化气，只提示疑似）
  七  调候查表（穷通宝鉴十干十二月，原局有无）
  八  干支作用（合冲刑害破，合不等于化）
  九  神煞（取象辅助，不独立成断）
  十  大运逐步三问素材、流年引动扫描

脚本只列事实与候选，不下用神定论、不断吉凶。结论由看盘的人按 SKILL.md 流程裁决。

用法：
  python3 ziping_facts.py --pillars "辛巳 庚寅 甲子 己巳" --gender 女
  python3 ziping_facts.py --pillars "庚戌 乙酉 庚子 甲申" --gender 男 \
      --birth-year 1990 --qiyun 3 --liunian 2026 --liunian 2027
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
JIAZI = [STEMS[i % 10] + BRANCHES[i % 12] for i in range(60)]
STEM_ELEM = dict(zip(STEMS, "木木火火土土金金水水"))
BRANCH_ELEM = dict(zip(BRANCHES, "水土木木土火火土金金土水"))
YANG_STEM = set("甲丙戊庚壬")
YANG_BRANCH = set("子寅辰午申戌")
HIDDEN = {  # 本气在前，其后中气、余气
    "子": "癸", "丑": "己癸辛", "寅": "甲丙戊", "卯": "乙", "辰": "戊乙癸",
    "巳": "丙戊庚", "午": "丁己", "未": "己丁乙", "申": "庚壬戊", "酉": "辛",
    "戌": "戊辛丁", "亥": "壬甲",
}
QI_NAME = ["本气", "中气", "余气"]
QI_WEIGHT = [1.0, 0.5, 0.3]
GEN = {"木": "火", "火": "土", "土": "金", "金": "水", "水": "木"}
CTRL = {"木": "土", "土": "水", "水": "火", "火": "金", "金": "木"}
GEN_BY = {v: k for k, v in GEN.items()}
CTRL_BY = {v: k for k, v in CTRL.items()}
POS = ["年", "月", "日", "时"]

STAGES = ["长生", "沐浴", "冠带", "临官", "帝旺", "衰", "病", "死", "墓", "绝", "胎", "养"]
CS_START = {"甲": "亥", "丙": "寅", "戊": "寅", "庚": "巳", "壬": "申",
            "乙": "午", "丁": "酉", "己": "酉", "辛": "子", "癸": "卯"}
YANG_OF = {"乙": "甲", "丁": "丙", "己": "戊", "辛": "庚", "癸": "壬"}
LU = dict(zip(STEMS, "寅卯巳午巳午申酉亥子"))
YANGREN = {"甲": "卯", "丙": "午", "戊": "午", "庚": "酉", "壬": "子"}

STEM_HE = {frozenset("甲己"): "土", frozenset("乙庚"): "金", frozenset("丙辛"): "水",
           frozenset("丁壬"): "木", frozenset("戊癸"): "火"}
STEM_CHONG = [frozenset(p) for p in ("甲庚", "乙辛", "丙壬", "丁癸")]
LIUHE = {frozenset("子丑"): "土", frozenset("寅亥"): "木", frozenset("卯戌"): "火",
         frozenset("辰酉"): "金", frozenset("巳申"): "水", frozenset("午未"): "火土"}
SANHE = [("申子辰", "水"), ("亥卯未", "木"), ("寅午戌", "火"), ("巳酉丑", "金")]
SANHUI = [("寅卯辰", "木"), ("巳午未", "火"), ("申酉戌", "金"), ("亥子丑", "水")]
CHONG = [frozenset(p) for p in ("子午", "丑未", "寅申", "卯酉", "辰戌", "巳亥")]
HAI = [frozenset(p) for p in ("子未", "丑午", "寅巳", "卯辰", "申亥", "酉戌")]
PO = [frozenset(p) for p in ("子酉", "卯午", "寅亥", "巳申", "辰丑", "戌未")]
XING3 = ["寅巳申", "丑戌未"]
ZIXING = set("辰午酉亥")

SEASON = {**dict.fromkeys("寅卯辰", "春"), **dict.fromkeys("巳午未", "夏"),
          **dict.fromkeys("申酉戌", "秋"), **dict.fromkeys("亥子丑", "冬")}
GE_NAME = {"正官": "正官格", "七杀": "七杀格（偏官格）", "正财": "正财格", "偏财": "偏财格",
           "正印": "正印格（印绶格）", "偏印": "偏印格", "食神": "食神格", "伤官": "伤官格"}

# 成败要点（真诠顺逆思路的速查，只做“原局有没有”自检，不代替裁决）
GE_CHECK = {
    "正官": [("财", "财生官（相神）", "+"), ("印", "印护官、化伤", "+"),
             ("伤官", "伤官见官（破）", "-"), ("七杀", "官杀混杂（浊）", "-")],
    "七杀": [("食神", "食神制杀", "+"), ("印", "印化杀", "+"), ("合杀", "合杀（见下方天干五合）", "?"),
             ("财", "财党杀（无制时为病）", "-")],
    "正财": [("官杀", "财旺生官", "+"), ("食伤", "食伤生财", "+"), ("印", "财格佩印（须不相碍）", "?"),
             ("比劫", "比劫夺财（破）", "-")],
    "偏财": [("官杀", "财旺生官", "+"), ("食伤", "食伤生财", "+"), ("印", "财格佩印（须不相碍）", "?"),
             ("比劫", "比劫夺财（破）", "-")],
    "正印": [("官杀", "官杀生印", "+"), ("比劫", "身印两旺时须泄", "?"), ("食伤", "印旺用食伤泄秀", "?"),
             ("财", "财坏印（破，比劫可救）", "-")],
    "偏印": [("官杀", "官杀生印", "+"), ("财", "财制枭", "?"), ("食神", "枭神夺食（破）", "-")],
    "食神": [("财", "食神生财", "+"), ("七杀", "食神制杀", "?"),
             ("偏印", "枭神夺食（破，财可救）", "-")],
    "伤官": [("财", "伤官生财", "+"), ("印", "伤官佩印", "+"), ("正官", "伤官见官（破）", "-")],
}
GROUP = {"财": ("正财", "偏财"), "官杀": ("正官", "七杀"), "印": ("正印", "偏印"),
         "食伤": ("食神", "伤官"), "比劫": ("比肩", "劫财")}

FIX = {"已": "巳", "戍": "戌", "末": "未", "西": "酉", "牛": "午"}


def shishen(day: str, x: str) -> str:
    de, xe = STEM_ELEM[day], STEM_ELEM[x]
    same = (day in YANG_STEM) == (x in YANG_STEM)
    if de == xe:
        return "比肩" if same else "劫财"
    if GEN[de] == xe:
        return "食神" if same else "伤官"
    if GEN[xe] == de:
        return "偏印" if same else "正印"
    if CTRL[de] == xe:
        return "偏财" if same else "正财"
    return "七杀" if same else "正官"


def stage(stem: str, branch: str) -> str:
    start = BRANCHES.index(CS_START[stem])
    b = BRANCHES.index(branch)
    off = (b - start) % 12 if stem in YANG_STEM else (start - b) % 12
    return STAGES[off]


def stage_same(stem: str, branch: str) -> str:
    """阴阳同生同死口径：阴干借用同五行阳干的长生序。"""
    return stage(YANG_OF.get(stem, stem), branch)


def wangxiang(month_elem: str, elem: str) -> str:
    if month_elem == elem:
        return "旺"
    if GEN[month_elem] == elem:
        return "相"
    if GEN[elem] == month_elem:
        return "休"
    if CTRL[elem] == month_elem:
        return "囚"
    return "死"


def year_gz(y: int) -> str:
    return JIAZI[(y - 4) % 60]


def normalize(raw: str):
    s = "".join(FIX.get(c, c) for c in raw)
    parts = s.replace("，", " ").replace(",", " ").split()
    if len(parts) == 1 and len(parts[0]) == 8:
        parts = [parts[0][i:i + 2] for i in range(0, 8, 2)]
    if len(parts) != 4:
        sys.exit("四柱格式不对，例：辛巳 庚寅 甲子 己巳")
    for p in parts:
        if p not in JIAZI:
            sys.exit(f"“{p}”不是合法的六十甲子干支，请检查（阴阳干支要配对）")
    return parts


def group_of(ss: str) -> str:
    for g, members in GROUP.items():
        if ss in members:
            return g
    return ""


# ───────────────────────── 关系扫描 ─────────────────────────
def stem_rel(items):
    """items: [(标签, 天干)]"""
    out = []
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            (la, a), (lb, b) = items[i], items[j]
            pair = frozenset(a + b)
            if pair in STEM_HE:
                out.append(f"{la}{a}-{lb}{b} 五合（合化{STEM_HE[pair]}须另验，默认只论合绊）")
            if pair in STEM_CHONG:
                out.append(f"{la}{a}-{lb}{b} 相冲")
    return out


def branch_rel(items):
    out = []
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            (la, a), (lb, b) = items[i], items[j]
            pair = frozenset(a + b)
            if a == b:
                if a in ZIXING:
                    out.append(f"{la}{a}-{lb}{b} 自刑")
                continue
            if pair in LIUHE:
                out.append(f"{la}{a}-{lb}{b} 六合（合{LIUHE[pair]}，化否另验）")
            if pair in CHONG:
                out.append(f"{la}{a}-{lb}{b} 六冲")
            if pair in HAI:
                out.append(f"{la}{a}-{lb}{b} 六害")
            if pair in PO:
                out.append(f"{la}{a}-{lb}{b} 相破")
            if pair == frozenset("子卯"):
                out.append(f"{la}{a}-{lb}{b} 子卯刑")
            for tri in XING3:
                if a in tri and b in tri:
                    out.append(f"{la}{a}-{lb}{b} 同属{tri}三刑之二")
            for grp, el in SANHE:
                if a in grp and b in grp and grp[1] in (a + b):
                    out.append(f"{la}{a}-{lb}{b} {grp}半合{el}（含中神）")
                elif a in grp and b in grp:
                    out.append(f"{la}{a}-{lb}{b} {grp}拱合{el}（缺中神{grp[1]}，力弱）")
    return out


def full_sets(branch_list):
    have = set(branch_list)
    out = []
    for grp, el in SANHE:
        if set(grp) <= have:
            out.append(f"三合{el}局全（{grp}）")
    for grp, el in SANHUI:
        if set(grp) <= have:
            out.append(f"三会{el}方全（{grp}）")
    for tri in XING3:
        if set(tri) <= have:
            out.append(f"{tri}三刑全")
    return out


# ───────────────────────── 主体 ─────────────────────────
def build(args):
    pillars = normalize(args.pillars)
    stems = [p[0] for p in pillars]
    brs = [p[1] for p in pillars]
    day = stems[2]
    de = STEM_ELEM[day]
    month_br = brs[1]
    me = BRANCH_ELEM[month_br]
    L = []
    w = L.append

    w(f"# 子平事实包　{' '.join(pillars)}　{args.gender}命")
    w("")
    w(f"日主 **{day}{de}**（{'阳' if day in YANG_STEM else '阴'}干），生于 **{month_br}月**。")
    w("本包只列事实与候选；用神、格局成败、层次由人按 SKILL.md 裁决。")
    w("")

    # 一 四柱总表
    w("## 一、四柱总表")
    w("")
    w("| | 年 | 月 | 日 | 时 |")
    w("|---|---|---|---|---|")
    w("| 天干 | " + " | ".join(stems) + " |")
    w("| 干十神 | " + " | ".join("日主" if i == 2 else shishen(day, s) for i, s in enumerate(stems)) + " |")
    w("| 地支 | " + " | ".join(brs) + " |")
    w("| 藏干 | " + " | ".join("、".join(f"{h}{shishen(day, h)}" for h in HIDDEN[b]) for b in brs) + " |")
    w("| 日干长生(阳顺阴逆) | " + " | ".join(stage(day, b) for b in brs) + " |")
    if day not in YANG_STEM:
        w("| 日干长生(同生同死) | " + " | ".join(stage_same(day, b) for b in brs) + " |")
    w("")
    if day not in YANG_STEM:
        w("> 阴干两套长生口径并列：传统阳顺阴逆；命理约言主张阴阳同生同死且阴长生力薄。论根以藏干为准，长生只作参考。")
        w("")

    # 二 月令
    w("## 二、月令与季候")
    w("")
    season = SEASON[month_br]
    wx = wangxiang(me, de)
    w(f"- 月令 {month_br}（{me}），季节：{season}。日主 {de} 于月令为 **{wx}**。")
    w("- 五行在此月的状态：" + "、".join(f"{e}{wangxiang(me, e)}" for e in "木火土金水"))
    if month_br in "辰戌丑未":
        w(f"- {month_br} 为杂气月（{''.join(HIDDEN[month_br])}），土旺之外还带"
          f"{'、'.join(STEM_ELEM[h] for h in HIDDEN[month_br][1:])}之余气；节气前后司令不同，日主旺衰要结合透干再判。")
    hot = [f"{POS[i]}干{x}" for i, x in enumerate(stems) if x in "丙丁"] + [f"{POS[i]}支{x}" for i, x in enumerate(brs) if x in "巳午未戌"]
    cold = [f"{POS[i]}干{x}" for i, x in enumerate(stems) if x in "壬癸"] + [f"{POS[i]}支{x}" for i, x in enumerate(brs) if x in "亥子丑辰"]
    climate = {"冬": "寒", "夏": "暖燥", "春": "春寒未尽" if month_br == "寅" else "温", "秋": "凉燥" if month_br == "戌" else "凉"}[season]
    w(f"- 季候：{climate}。原局带火气的字：{'、'.join(hot) or '无'}（未戌只是燥土带火）；带水气的字：{'、'.join(cold) or '无'}（丑辰只是湿土带水）。")
    if season in "冬夏":
        w(f"- **{season}生，调候可能为急**，第七节查表结果要放进三法裁决的高优先级。")
    w("")

    # 三 透干通根
    w("## 三、透干通根表")
    w("")
    w("| 位置 | 天干 | 十神 | 根（地支藏同五行之干） | 得月令 |")
    w("|---|---|---|---|---|")
    root_index = {}  # 只在代码里用来给候选排个先后，不写进事实包
    root_text = {}
    for i, s in enumerate(stems):
        roots, score = [], 0.0
        for j, b in enumerate(brs):
            for k, h in enumerate(HIDDEN[b]):
                if STEM_ELEM[h] == STEM_ELEM[s]:
                    tag = "同干" if h == s else "同类"
                    mult = 1.5 if j == 1 else 1.0
                    roots.append(f"{POS[j]}{b}{QI_NAME[k]}{h}({tag})")
                    score += QI_WEIGHT[k] * mult * (1.0 if h == s else 0.8)
        root_index[i] = score
        root_text[i] = "；".join(roots) or "无根（虚浮）"
        mark = wangxiang(me, STEM_ELEM[s])
        w(f"| {POS[i]}干 | {s} | {'日主' if i == 2 else shishen(day, s)} | {root_text[i]} | {mark} |")
    w("")
    w("> 根只认地支藏干里同五行的干，印是生不是根。根的轻重（本气重于中气余气，月支重于别的支）自己比，不打分。")
    w("")

    # 四 四维
    w("## 四、日主强弱四维证据")
    w("")
    ten_stem = {i: shishen(day, s) for i, s in enumerate(stems) if i != 2}
    de_le = wx in ("旺", "相")
    w(f"- **得令**：{'是' if de_le else '否'}（月令为{wx}）")
    w(f"- **得地**：日主的根 {root_text[2]}"
      + ("；坐下有根" if any(STEM_ELEM[h] == de for h in HIDDEN[brs[2]]) else "；坐下无根"))
    lu_hits = [POS[j] for j, b in enumerate(brs) if b == LU[day]]
    ren_hits = [POS[j] for j, b in enumerate(brs) if b == YANGREN.get(day)]
    if lu_hits:
        w(f"  - 禄（{LU[day]}）在：{'、'.join(lu_hits)}")
    if ren_hits:
        w(f"  - 羊刃（{YANGREN[day]}）在：{'、'.join(ren_hits)}")
    yin_t = [f"{POS[i]}{stems[i]}{ten_stem[i]}" for i in ten_stem if group_of(ten_stem[i]) == "印"]
    bi_t = [f"{POS[i]}{stems[i]}{ten_stem[i]}" for i in ten_stem if group_of(ten_stem[i]) == "比劫"]
    w(f"- **得生**（印透干）：{'、'.join(yin_t) or '无'}")
    w(f"- **得助**（比劫透干）：{'、'.join(bi_t) or '无'}")
    opp = [f"{POS[i]}{stems[i]}{ten_stem[i]}" for i in ten_stem if group_of(ten_stem[i]) in ("官杀", "食伤", "财")]
    w(f"- **克泄耗透干**：{'、'.join(opp) or '无'}")
    sup_br = [f"{POS[j]}支{b}" for j, b in enumerate(brs) if BRANCH_ELEM[b] in (de, GEN_BY[de])]
    w(f"- 地支本气中生扶日主（同我或生我）者：{'、'.join(sup_br) or '无'}；"
      f"年日时支落日主长生/临官/帝旺：{'、'.join(POS[j] for j in (0, 2, 3) if stage(day, brs[j]) in ('长生', '临官', '帝旺')) or '无'}")
    w("- 强弱：按上面四维证据和 references/02 的四维、六级口径自己判断，不打分。尤其注意“失令而根重”“得令而满局克泄”两种反例。")
    w("")

    # 五 取格
    w("## 五、取格降级链")
    w("")
    others = {0: stems[0], 1: stems[1], 3: stems[3]}
    hid = HIDDEN[month_br]
    month_ben_ss = shishen(day, hid[0])
    w(f"- 月令 {month_br} 藏：" + "、".join(f"{h}{shishen(day, h)}({QI_NAME[k]})" for k, h in enumerate(hid)))
    special_month = None
    if month_br == LU[day]:
        special_month = "建禄格（月令为日主之禄）"
    elif month_br == YANGREN.get(day):
        special_month = "阳刃格（月令为日主羊刃）"
    elif month_ben_ss == "劫财":
        special_month = "月劫格（月令本气为劫财）"
    candidates = []
    for k, h in enumerate(hid):
        # 禄刃比劫不取格：透出的若是比肩劫财，跳过，看下一个所藏
        if shishen(day, h) not in GE_NAME:
            continue
        hits = [POS[i] for i, s in others.items() if s == h]
        if hits:
            candidates.append((k, h, hits))
    if special_month:
        w(f"- 月令为 **{special_month}**：禄刃比劫不取格，只算日主之助。改看透出的财官食伤谁势盛：")
        cand2 = [(i, s) for i, s in others.items() if group_of(shishen(day, s)) in ("财", "官杀", "食伤", "印")]
        cand2.sort(key=lambda t: -root_index[t[0]])
        for i, s in cand2:
            w(f"  - {POS[i]}干 {s}{shishen(day, s)}，根：{root_text[i]}")
        if not cand2:
            w("  - 无透出可用之神，看支中暗藏及会局，必要时按“月令无格勿硬取”处理。")
        primary = cand2[0][1] if cand2 else None
    else:
        if candidates:
            k, h, hits = candidates[0]
            lvl = "一级（本气透干）" if k == 0 else "二级（本气未透，取透出之所藏）"
            w(f"- **{lvl}**：{h}{shishen(day, h)} 透于 {'、'.join(hits)}干 → 候选 **{GE_NAME[shishen(day, h)]}**")
            for k2, h2, hits2 in candidates[1:]:
                w(f"  - 另透 {h2}{shishen(day, h2)}（{QI_NAME[k2]}，{'、'.join(hits2)}干）：杂气或兼格线索")
            primary = h
        else:
            # 本气是比劫（如戊己日生辰戌丑未月）时不取，改看中气余气
            usable = [h for h in hid if shishen(day, h) in GE_NAME]
            if usable:
                h0 = usable[0]
                note = "本气" if h0 == hid[0] else f"本气{hid[0]}{month_ben_ss}为比劫不取，改按所藏"
                w(f"- 月令藏干均未透：按{note} {h0}{shishen(day, h0)} 取格 → 候选 **{GE_NAME[shishen(day, h0)]}**（未透，力量与清纯度待议）")
                primary = h0
            else:
                w(f"- 月令 {month_br} 所藏皆为比劫：禄刃比劫不取格，按“月令无格勿硬取”处理，看透出之财官食伤。")
                primary = None
    mb_sets = []
    for grp, el in SANHE + SANHUI:
        if month_br in grp:
            got = [b for b in grp if b in brs]
            if len(set(got)) >= 2:
                mb_sets.append(f"月支参与 {grp}（原局见 {''.join(sorted(set(got), key=grp.index))}）→ {el}气加重")
    for s_ in mb_sets:
        w(f"- 会合线索：{s_}。会成局时月令之气可能转向，取格要复核。")
    w("")
    if primary:
        pss = shishen(day, primary)
        if pss in GE_CHECK:
            w(f"### 成败要点自检（{GE_NAME[pss]}）")
            w("")
            w("| 关注 | 含义 | 原局透干 | 原局藏支 |")
            w("|---|---|---|---|")
            for key, meaning, _sign in GE_CHECK[pss]:
                members = GROUP.get(key, (key,))
                if key == "合杀":
                    continue
                t = [f"{POS[i]}{s}" for i, s in others.items() if shishen(day, s) in members]
                hb = [f"{POS[j]}{b}" for j, b in enumerate(brs) if any(shishen(day, h) in members for h in HIDDEN[b])]
                w(f"| {key} | {meaning} | {'、'.join(t) or '—'} | {'、'.join(hb) or '—'} |")
            w("")
            w("> 善神（财官印食）顺用、凶神（杀伤刃）逆用。破格处同时找救应之字；伤相神重于伤用神。细则见 references/01。")
            w("")

    # 六 特殊格
    w("## 六、特殊格筛查（只提示疑似）")
    w("")
    flags = []
    elem_all = [STEM_ELEM[s] for s in stems] + [BRANCH_ELEM[b] for b in brs]
    same_n = elem_all.count(de)
    ke_me = CTRL_BY[de]
    ke_present = any(STEM_ELEM[s] == ke_me for s in stems) or any(BRANCH_ELEM[b] == ke_me for b in brs)
    ke_hidden = any(STEM_ELEM[h] == ke_me for b in brs for h in HIDDEN[b])
    if same_n >= 5 and wx == "旺":
        nm = {"木": "曲直", "火": "炎上", "土": "稼穑", "金": "从革", "水": "润下"}[de]
        flags.append(f"疑似专旺（{nm}）：日主同气 {same_n}/8 且当令；克我之{ke_me}"
                     + ("有透或有本气，不纯" if ke_present else ("只在藏干" if ke_hidden else "全无")) + "。四门槛见 references/02。")
    has_root = any(STEM_ELEM[h] == de for b in brs for h in HIDDEN[b])
    if not has_root and not yin_t and not bi_t:
        cnt = {}
        for i, s in others.items():
            cnt[group_of(shishen(day, s))] = cnt.get(group_of(shishen(day, s)), 0) + 1
        for b in brs:
            g = group_of(shishen(day, HIDDEN[b][0]))
            cnt[g] = cnt.get(g, 0) + 1
        dom = max(cnt, key=cnt.get)
        flags.append(f"疑似从格：日主全无根、无印比透干；局中势最盛者为 {dom}（{cnt}）。须验“满局一神、无印比暗生”。")
    elif not has_root:
        flags.append("日主地支无根，但有印比透干：不作真从，至多假从，优先按正格扶抑看。")
    for i in (1, 3):
        pair = frozenset(day + stems[i])
        if pair in STEM_HE:
            hua = STEM_HE[pair]
            ok_month = me == hua or GEN_BY[hua] == me
            breaker = [f"{POS[x]}{stems[x]}" for x in range(4) if x not in (2, i) and STEM_ELEM[stems[x]] == CTRL_BY[hua]]
            rival = [f"{POS[x]}{stems[x]}" for x in range(4) if x not in (2, i) and stems[x] in pair and stems[x] != day]
            flags.append(f"日干与{POS[i]}干 {day}{stems[i]} 五合（化{hua}）：月令{'得' if ok_month else '不得'}化神之气；"
                         f"克化神之字透干：{'、'.join(breaker) or '无'}；争合妒合：{'、'.join(rival) or '无'}。"
                         "真化须合而有化神当令、无克破，否则只论合绊。")
    for f in flags or ["无明显特殊格信号，按正格（第五节）论。"]:
        w(f"- {f}")
    w("")

    # 七 调候
    w("## 七、调候查表（穷通宝鉴-十干十二月）")
    w("")
    table = json.loads((Path(__file__).parent / "tiaohou.json").read_text(encoding="utf-8"))
    t = table[day + month_br]
    w(f"- {day}日{month_br}月：调候取 **{'、'.join(t['用'])}**" + (f"（{t['序']}）" if t["序"] else ""))
    w(f"- 喜：{t['喜'] or '—'}；忌：{t['忌'] or '—'}")
    w("")
    w("| 调候字 | 十神 | 原局透干 | 原局藏支 |")
    w("|---|---|---|---|")
    for c in t["用"]:
        tt = [POS[i] for i, s in enumerate(stems) if s == c and i != 2]
        hb = [f"{POS[j]}{b}{QI_NAME[HIDDEN[b].index(c)]}" for j, b in enumerate(brs) if c in HIDDEN[b]]
        w(f"| {c} | {shishen(day, c)} | {'、'.join(tt) or '—'} | {'、'.join(hb) or '—'} |")
    w("")
    w("> 表中口诀按月取，节气前后（如夏至、冬至）用法可能翻转；原表的品级评语已删，只留用神序列与喜忌。")
    w("")

    # 八 关系
    w("## 八、干支作用")
    w("")
    srel = stem_rel([(POS[i] + "干", s) for i, s in enumerate(stems)])
    brel = branch_rel([(POS[i] + "支", b) for i, b in enumerate(brs)])
    fs = full_sets(brs)
    for x in srel + brel + fs or ["无明显合冲刑害"]:
        w(f"- {x}")
    w("")
    w("> 子平口径：合有合绊、合化两层，化须化神当令且无克破；冲以紧贴为重、遥隔为轻；"
      "“冲库方发”是俗说，库中之物以透干为取用标准。")
    w("")

    # 九 神煞
    w("## 九、神煞（取象辅助，不独立成断）")
    w("")
    TIANYI = {"甲": "丑未", "戊": "丑未", "庚": "丑未", "乙": "子申", "己": "子申",
              "丙": "亥酉", "丁": "亥酉", "壬": "卯巳", "癸": "卯巳", "辛": "午寅"}
    WENCHANG = dict(zip(STEMS, "巳午申酉申酉亥子寅卯"))
    YIMA = {**dict.fromkeys("申子辰", "寅"), **dict.fromkeys("寅午戌", "申"),
            **dict.fromkeys("巳酉丑", "亥"), **dict.fromkeys("亥卯未", "巳")}
    TAOHUA = {**dict.fromkeys("申子辰", "酉"), **dict.fromkeys("寅午戌", "卯"),
              **dict.fromkeys("巳酉丑", "午"), **dict.fromkeys("亥卯未", "子")}
    HUAGAI = {**dict.fromkeys("申子辰", "辰"), **dict.fromkeys("寅午戌", "戌"),
              **dict.fromkeys("巳酉丑", "丑"), **dict.fromkeys("亥卯未", "未")}

    def where(targets):
        return "、".join(f"{POS[j]}{b}" for j, b in enumerate(brs) if b in targets) or "—"
    w(f"- 天乙贵人（日干{day}→{TIANYI[day]}）：{where(TIANYI[day])}")
    w(f"- 文昌（{WENCHANG[day]}）：{where(WENCHANG[day])}")
    for nm, tb in (("驿马", YIMA), ("桃花", TAOHUA), ("华盖", HUAGAI)):
        k1, k2 = tb[brs[0]], tb[brs[2]]
        w(f"- {nm}（年支起{k1}／日支起{k2}）：{where(k1 + k2)}")
    w("")

    # 十 运岁
    w("## 十、大运与流年")
    w("")
    ys = stems[0]
    forward = (ys in YANG_STEM) == (args.gender == "男")
    w(f"- 年干{ys}为{'阳' if ys in YANG_STEM else '阴'}，{args.gender}命 → 大运**{'顺' if forward else '逆'}行**。")
    if args.qiyun is None:
        w("- 未给起运岁数：大运年龄栏留空。可用 paipan.py 从公历生日算出，或从排盘 App 抄。")
    mi = JIAZI.index(pillars[1])
    dayun = []
    for n in range(1, args.dayun_count + 1):
        gz = JIAZI[(mi + n) % 60] if forward else JIAZI[(mi - n) % 60]
        start = args.qiyun + (n - 1) * 10 if args.qiyun is not None else None
        dayun.append((gz, start))
    w("")
    w("| 步 | 大运 | 起止(岁) | 起止年 | 运干十神 | 运支本气 | 运支与月支/日支 | 带来调候字 |")
    w("|---|---|---|---|---|---|---|---|")
    for n, (gz, start) in enumerate(dayun, 1):
        age = f"{start}-{start + 10}" if start is not None else ""
        yrs = ""
        if start is not None and args.birth_year:
            y0 = args.birth_year + start
            yrs = f"{y0}-{y0 + 10}"
        rel = branch_rel([("运", gz[1]), ("月", month_br)]) + branch_rel([("运", gz[1]), ("日", brs[2])])
        rel_s = "；".join(r.replace("运" + gz[1] + "-", "") for r in rel) or "—"
        th = [c for c in t["用"] if c == gz[0] or c in HIDDEN[gz[1]]]
        w(f"| {n} | {gz} | {age} | {yrs} | {shishen(day, gz[0])} | {HIDDEN[gz[1]][0]}{shishen(day, HIDDEN[gz[1]][0])} | {rel_s} | {'、'.join(th) or '—'} |")
    w("")
    w("> 逐运三问：①运支落在原局哪个字（冲合月令、日支、用神坐支？）②运干透的是用还是忌 ③干支分工（运干运支各带什么）。"
      "吉凶的唯一标尺是原局已定的用神喜忌诉求表。")
    w("")

    if args.liunian:
        w("### 流年引动扫描")
        w("")
        for y in args.liunian:
            gz = year_gz(y)
            cur = None
            if args.qiyun is not None and args.birth_year:
                age = y - args.birth_year
                for g, st in dayun:
                    if st <= age < st + 10:
                        cur = g
            w(f"**{y} {gz}**（干{shishen(day, gz[0])}，支本气{HIDDEN[gz[1]][0]}{shishen(day, HIDDEN[gz[1]][0])}"
              + (f"，行 {cur} 运" if cur else "") + "）")
            items = stem_rel([("岁", gz[0])] + [(POS[i] + "干", s) for i, s in enumerate(stems)])
            items = [x for x in items if x.startswith("岁")]
            bitems = branch_rel([("岁", gz[1])] + [(POS[i] + "支", b) for i, b in enumerate(brs)])
            bitems = [x for x in bitems if x.startswith("岁")]
            notes = []
            for i, p in enumerate(pillars):
                if gz == p:
                    notes.append(f"伏吟{POS[i]}柱")
                if frozenset(gz[0] + p[0]) in STEM_CHONG and frozenset(gz[1] + p[1]) in CHONG:
                    notes.append(f"反吟（天克地冲）{POS[i]}柱")
            if cur:
                if cur == gz:
                    notes.append("岁运并临（吉凶看所并之神对用神的作用，唯羊刃七杀为重）")
                if frozenset(gz[0] + cur[0]) in STEM_CHONG and frozenset(gz[1] + cur[1]) in CHONG:
                    notes.append("岁运天克地冲")
            fs2 = [x for x in full_sets(brs + [gz[1]]) if x not in fs]
            if cur:
                fs2 += [x + "（含大运）" for x in full_sets(brs + [gz[1], cur[1]]) if x not in fs and x not in fs2]
            th = [c for c in t["用"] if c == gz[0] or c in HIDDEN[gz[1]]]
            for x in notes + fs2 + items + bitems:
                w(f"- {x}")
            if th:
                w(f"- 带来调候字：{'、'.join(th)}")
            w("")
        w("> 流年以岁干为纲、岁支为补；犯太岁、并临、伏吟反吟都不自动定凶，只看所犯之神与用神的生克。")
        w("")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="子平事实包")
    ap.add_argument("--pillars", required=True, help="四柱，如“辛巳 庚寅 甲子 己巳”")
    ap.add_argument("--gender", required=True, choices=["男", "女"])
    ap.add_argument("--birth-year", type=int, help="出生公历年（把大运岁数换成年份）")
    ap.add_argument("--qiyun", type=int, help="起运岁数（按年份差：起运年 = 出生年 + 此数；paipan.py 输出的“X 岁”即可直接用）")
    ap.add_argument("--dayun-count", type=int, default=8)
    ap.add_argument("--liunian", type=int, action="append", help="要扫描的流年，可多次给出")
    args = ap.parse_args()
    print(build(args))


if __name__ == "__main__":
    main()
