"""从 kp 后面那串字里认出一张盘：四柱 / 公历生日、性别、出生年、起运、城市，剩下的是问题。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
# 形近字：只在地支位置上纠
BRANCH_FIX = {"已": "巳", "己": "巳", "戍": "戌", "末": "未", "西": "酉"}
GZ_RE = re.compile(r"([甲乙丙丁戊己庚辛壬癸])([子丑寅卯辰巳午未申酉戌亥已己戍末西])")

DATE_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*[日号]?")
TIME_RE = re.compile(r"(凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里|夜间)?\s*(?<![\d.])(\d{1,2})\s*(?:[:：]\s*(\d{1,2})|[点时]\s*(?:(\d{1,2})\s*分?|半)?)")
GENDER_RE = re.compile(r"(乾造|坤造|男命|女命|男|女|乾|坤|male|female)", re.I)
BIRTH_YEAR_RE = re.compile(
    r"(?:生年|出生年|出生于?|生于)\s*((?:19|20)\d{2})\s*年?|((?:19|20)\d{2})\s*年?\s*(?:生人|出生|生)"
)
QIYUN_RE = re.compile(r"起运\s*(\d{1,2})\s*岁?|(\d{1,2})\s*岁\s*起运")
YEAR_IN_Q_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")


@dataclass
class ChartRequest:
    mode: str = ""                 # "pillars" / "solar"
    pillars: list[str] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)
    gender: str = ""               # 男 / 女
    birth_year: int | None = None
    qiyun: int | None = None
    date: str = ""                 # YYYY-MM-DD
    time: str = ""                 # HH:MM
    city_candidate: str = ""
    question: str = ""
    error: str = ""


def _gender(token: str) -> str:
    t = token.lower()
    if t in ("男", "乾", "乾造", "男命", "male"):
        return "男"
    return "女"


def _plausible(win) -> bool:
    """一组四个干支像不像真四柱：阴阳相配，月干合五虎遁，时干合五鼠遁"""
    gz = []
    for m in win:
        st, br = m.group(1), BRANCH_FIX.get(m.group(2), m.group(2))
        if STEMS.index(st) % 2 != BRANCHES.index(br) % 2:
            return False
        gz.append((STEMS.index(st), BRANCHES.index(br)))
    (ys, _), (ms, mb), (ds, _), (hs, hb) = gz
    return ms == ((ys % 5) * 2 + 2 + (mb - 2) % 12) % 10 and hs == ((ds % 5) * 2 + hb) % 10


def parse_request(text: str) -> ChartRequest:
    req = ChartRequest()
    s = " " + str(text or "").strip() + " "

    # 1. 出生年 / 起运。出生年先只记下来，等盘定了再核对：
    #    问题里“2023年生了孩子”这种也会撞上，和年柱对不上就留在问题里
    m_by = BIRTH_YEAR_RE.search(s)
    by_text = m_by.group(0) if m_by else ""
    by_val = int(m_by.group(1) or m_by.group(2)) if m_by else None
    m = QIYUN_RE.search(s)
    if m:
        req.qiyun = int(m.group(1) or m.group(2))
        s = s[: m.start()] + " " + s[m.end():]

    # 2. 四柱：连续四个干支（允许中间夹空格、年月日时字样、逗号）
    #    盘前盘后都可能写别的干支（如“大运癸巳”“今年丙午”），找第一组紧挨着的四个
    #    几组都挨着时，优先挑阴阳相配、月干时干合五虎遁五鼠遁的那组；都不合就用第一组，后面会指出抄错
    gz_all = list(GZ_RE.finditer(s))
    wins = []
    for i in range(len(gz_all) - 3):
        win = gz_all[i: i + 4]
        # 四个干支之间只允许夹分隔符
        if all(re.fullmatch(r"[\s,，、/|年月日时柱]*", s[a.end(): b.start()]) for a, b in zip(win, win[1:])):
            wins.append(win)
    picked = next((w for w in wins if _plausible(w)), wins[0] if wins else None)
    if picked:
        req.mode = "pillars"
        for mm in picked:
            st, br = mm.group(1), mm.group(2)
            if br in BRANCH_FIX:
                req.fixes.append(f"{st}{br}→{st}{BRANCH_FIX[br]}")
                br = BRANCH_FIX[br]
            if STEMS.index(st) % 2 != BRANCHES.index(br) % 2:
                req.error = f"“{st}{br}”阴阳不配，不是合法的干支，检查一下有没有抄错字。"
                return req
            req.pillars.append(st + br)
        s = s[: picked[0].start()] + " " + re.sub(r"^[年月日时柱]+", "", s[picked[-1].end():])

    # 3. 公历生日
    if not req.mode:
        m = DATE_RE.search(s)
        if m:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            req.mode = "solar"
            req.date = f"{y:04d}-{mo:02d}-{d:02d}"
            s = s[: m.start()] + " " + s[m.end():]
            t = TIME_RE.search(s)
            if t:
                hh = int(t.group(2))
                mi = t.group(3) or t.group(4)
                if t.group(1) in ("下午", "傍晚", "晚上", "夜里", "夜间") and hh < 12:
                    hh += 12
                elif t.group(1) == "中午" and hh < 5:
                    hh += 12
                minute = int(mi) if mi else (30 if "半" in t.group(0) else 0)
                if hh <= 23 and minute <= 59:
                    req.time = f"{hh:02d}:{minute:02d}"
                    s = s[: t.start()] + " " + s[t.end():]

    if not req.mode:
        req.error = "need_input"
        return req
    if req.mode == "solar" and not req.time:
        req.error = "没看到出生时间。公历生日要带上几点几分（比如 13:20），不知道时辰的话可以直接发排盘 App 上的四柱。"
        return req

    # 出生年核对：四柱模式要和年柱对得上（立春前出生年柱算上一年），公历模式要和日期同年
    if by_text:
        if req.mode == "pillars":
            ok = any(STEMS[(y - 4) % 10] + BRANCHES[(y - 4) % 12] == req.pillars[0] for y in (by_val, by_val - 1))
        else:
            ok = by_val == int(req.date[:4])
        if ok and by_text in s:  # 被公历日期吃掉的（生于2001年2月14日）不再算
            req.birth_year = by_val
            s = s.replace(by_text, " ", 1)

    # 4. 性别：只认开头附近的独立词，避免把问题里的“男朋友”吃掉
    tokens = s.split()
    rest = []
    for i, tok in enumerate(tokens):
        if not req.gender and i <= 2:
            g = GENDER_RE.fullmatch(tok)
            if g:
                req.gender = _gender(g.group(1))
                continue
            g = re.fullmatch(r"(乾造|坤造|男命|女命|男|女)[，,。:：]?(.*)", tok)
            if g and i == 0:
                req.gender = _gender(g.group(1))
                if g.group(2):
                    rest.append(g.group(2))
                continue
        rest.append(tok)
    if not req.gender:
        # 兜底：性别写在后面的背景里，只认不会和别的词混的写法
        m = re.search(r"(乾造|坤造|男命|女命)|盘主(?:是)?(男|女)(?![朋友孩生人])|(男|女)\s*[，,。]?\s*$", " ".join(rest))
        if m:
            req.gender = _gender(next(g for g in m.groups() if g))
            joined = " ".join(rest)
            if m.group(1) or m.group(3):
                joined = joined[: m.start()] + joined[m.end():]
            rest = joined.split()
    if not req.gender:
        req.error = "还差性别（男 / 女），大运顺逆要靠它。"
        return req

    # 5. 城市候选（只在公历模式下，取紧跟着的一个短词，查不到就当问题）
    if req.mode == "solar" and rest and len(rest[0]) <= 8 and not re.search(r"[？?！!，,。]", rest[0]):
        req.city_candidate = rest[0]
    req.question = " ".join(rest).strip()
    return req


def question_years(question: str, birth_year: int | None) -> list[int]:
    out = []
    for m in YEAR_IN_Q_RE.finditer(question or ""):
        y = int(m.group(1))
        if y != birth_year and 1900 <= y <= 2100 and y not in out:
            out.append(y)
    return out[:3]


def find_clock_time(text: str) -> str:
    """四柱模式下从用户的话里找出生的钟表时间。要挨着出生、时辰这类字眼，免得把“8点上班”当成出生时间。"""
    for t in TIME_RE.finditer(text or ""):
        around = text[max(0, t.start() - 8): t.end() + 6]
        if not re.search(r"出生|生的|生于|生在|时辰|钟表|北京时间|生人", around):
            continue
        hh = int(t.group(2))
        mi = t.group(3) or t.group(4)
        if t.group(1) in ("下午", "傍晚", "晚上", "夜里", "夜间") and hh < 12:
            hh += 12
        elif t.group(1) == "中午" and hh < 5:
            hh += 12
        minute = int(mi) if mi else (30 if "半" in t.group(0) else 0)
        if hh <= 23 and minute <= 59:
            return f"{hh:02d}:{minute:02d}"
    return ""

