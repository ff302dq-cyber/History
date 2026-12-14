"""调用 scripts/ 里的排盘脚本，拼出这张盘的全部事实。五虎遁五鼠遁对不上的拒收；时辰不核对，就当给的是准的，只在子时附近提醒一句。

脚本全部纯 Python、零依赖，用子进程跑，和 AstrBot 主进程隔离。
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .parse import BRANCHES, STEMS, ChartRequest, find_clock_time, question_years

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
# 盲派用精简事实包（只有十神、藏干、旬空、大运流年和交运时间），子平用完整的
FACT_SCRIPT = {"盲派": "mangpai_lite.py", "子平": "ziping_facts.py"}


class ChartError(Exception):
    """认出了一张盘，但排不出来（说明会直接回给用户）"""


@dataclass
class ChartBundle:
    school: str
    pillars: list[str]
    gender: str
    birth_year: int | None = None
    qiyun: int | None = None
    source_lines: list[str] = field(default_factory=list)   # 盘从哪来、怎么推的
    liunian: list[int] = field(default_factory=list)
    current_dayun: str = ""
    year_dayun: list[str] = field(default_factory=list)     # 每个关心流年落在哪步大运
    facts: str = ""
    question: str = ""
    birth_place: str = ""                                    # 出生城市
    clock_time: str = ""                                     # 钟表时间
    birth_date: str = ""                                     # 公历日期（给出了或反推出来的）
    qiyun_text: str = ""                                     # 起运的年月日写法，如 6年5个月12天
    dayun_starts: list[str] = field(default_factory=list)    # 每步大运的交运日期（有准确出生时刻时才有）
    zi_note: str = ""                                        # 子时附近的那一句提醒，只给用户看，不告诉模型


async def _run(args: list[str], timeout: float = 40.0) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", *args,
        cwd=str(SCRIPTS),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise ChartError("排盘脚本超时了，稍后再试一次。")
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _tidy(text: str) -> str:
    return str(text).replace("\u300c", "“").replace("\u300d", "”").replace("\u00b7", "-")


def exact_dayun(pillars: list[str], gender: str, birth_year: int, starts: list[str], year: int) -> str:
    """有准确交运日期时，某一年所在的大运；交运那年写清几月几日换运"""
    age = year - birth_year
    yang = STEMS.index(pillars[0][0]) % 2 == 0
    forward = (yang and gender == "男") or (not yang and gender == "女")
    mi = _gz_index(pillars[1])
    gzs = [_gz(mi + k if forward else mi - k) for k in range(1, len(starts) + 1)]
    ys = [int(x[:4]) for x in starts]
    md = lambda x: f"{int(x[5:7])}月{int(x[8:10])}日"  # noqa: E731
    if year < ys[0]:
        return f"{year}年{age}岁，还没起运（{starts[0][:4]}年{md(starts[0])}交运）"
    k = max(i for i, y in enumerate(ys) if y <= year)
    if ys[k] == year:
        before = f"走第{k}步大运{gzs[k - 1]}" if k > 0 else "还没起运"
        return f"{year}年{age}岁，{md(starts[k])}前{before}，之后交第{k + 1}步大运{gzs[k]}"
    end = f"至{starts[k + 1][:4]}年{md(starts[k + 1])}" if k + 1 < len(starts) else ""
    return f"{year}年{age}岁，行第{k + 1}步大运{gzs[k]}（{starts[k][:4]}年{md(starts[k])}起{end}）"


def _gz_index(gz: str) -> int:
    s, b = STEMS.index(gz[0]), BRANCHES.index(gz[1])
    return next(i for i in range(60) if i % 10 == s and i % 12 == b)


def _gz(i: int) -> str:
    return STEMS[i % 10] + BRANCHES[i % 12]


def _stem_mismatch(pillars: list[str]) -> str:
    """五虎遁、五鼠遁核对：月干由年干定，时干由日干定"""
    ys, ms, mb = STEMS.index(pillars[0][0]), STEMS.index(pillars[1][0]), BRANCHES.index(pillars[1][1])
    # 寅月起：甲己丙寅、乙庚戊寅、丙辛庚寅、丁壬壬寅、戊癸甲寅
    expect_m = ((ys % 5) * 2 + 2 + (mb - 2) % 12) % 10
    if ms != expect_m:
        return f"月柱{pillars[1]}和年干{pillars[0][0]}对不上（按五虎遁该是{STEMS[expect_m]}{pillars[1][1]}）"
    ds, hs, hb = STEMS.index(pillars[2][0]), STEMS.index(pillars[3][0]), BRANCHES.index(pillars[3][1])
    expect_h = ((ds % 5) * 2 + hb) % 10
    if hs != expect_h:
        return f"时柱{pillars[3]}和日干{pillars[2][0]}对不上（按五鼠遁该是{STEMS[expect_h]}{pillars[3][1]}）"
    return ""


ZI_NOTE = "子时附近出生，子时前后换日的算法各家不一样，日柱时柱可能差一格，下面按给的盘看。"


def _near_zi(hhmm: str) -> bool:
    """钟表时间（或真太阳时）落在子时或离子时交界不到半小时：22:30 到 01:30"""
    m = re.match(r"^(\d{1,2}):(\d{2})", hhmm or "")
    if not m:
        return False
    mins = int(m.group(1)) * 60 + int(m.group(2))
    return mins >= 22 * 60 + 30 or mins < 90


# 十二长生：火土同宫，阳顺阴逆（戊同丙长生寅，己同丁长生酉）
CS_STAGES = ["长生", "沐浴", "冠带", "临官", "帝旺", "衰", "病", "死", "墓", "绝", "胎", "养"]
CS_START = dict(zip(STEMS, "亥午寅酉寅酉巳子申卯"))


def cs_stage(stem: str, branch: str) -> str:
    start, b = BRANCHES.index(CS_START[stem]), BRANCHES.index(branch)
    yang = STEMS.index(stem) % 2 == 0
    return CS_STAGES[(b - start) % 12 if yang else (start - b) % 12]


def dayun_gz(pillars: list[str], gender: str, birth_year: int, qiyun: int, year: int) -> str:
    age = year - birth_year
    if age < qiyun:
        return ""
    yang = STEMS.index(pillars[0][0]) % 2 == 0
    forward = (yang and gender == "男") or (not yang and gender == "女")
    step = (age - qiyun) // 10 + 1
    mi = _gz_index(pillars[1])
    return _gz(mi + step if forward else mi - step)


def changsheng_table(pillars: list[str], extra: list[tuple[str, str]], extra_stems: list[str] = ()) -> str:
    """盘里每个天干（再加大运流年的天干）在四柱地支和大运流年地支上的十二长生"""
    stems = list(dict.fromkeys([p[0] for p in pillars] + list(extra_stems)))
    cols = [(f"{pos}支{p[1]}", p[1]) for pos, p in zip("年月日时", pillars)] + extra
    lines = [
        "## 补充：十二长生速查（代码算的，以此为准）",
        "",
        "口径：火土同宫、阳顺阴逆。戊同丙（长生寅、禄巳、刃午、墓戌），己同丁（长生酉、禄午、墓丑）。",
        "事实包里如果另有同生同死的一行，只作参考，主口径按这张表。表里没有的组合不要自己推。",
        "",
        "| 天干 | " + " | ".join(c[0] for c in cols) + " |",
        "|---|" + "---|" * len(cols),
    ]
    for s in stems:
        tag = "日主" if s == pillars[2][0] else ("" if any(s == p[0] for p in pillars) else "（运岁）")
        lines.append(f"| {s}{tag} | " + " | ".join(cs_stage(s, c[1]) for c in cols) + " |")
    return "\n".join(lines)


def current_dayun(pillars: list[str], gender: str, birth_year: int, qiyun: int, year: int) -> str:
    """按“年份差”口径找某一年所在的大运"""
    age = year - birth_year
    yang = STEMS.index(pillars[0][0]) % 2 == 0
    forward = (yang and gender == "男") or (not yang and gender == "女")
    if age < qiyun:
        return f"{year}年{age}岁，还没起运（{qiyun}岁起运）"
    step = (age - qiyun) // 10 + 1
    mi = _gz_index(pillars[1])
    gz = _gz(mi + step if forward else mi - step)
    start = birth_year + qiyun + (step - 1) * 10
    return f"{year}年{age}岁，行第{step}步大运{gz}（{start}–{start + 9}）"


async def _json(args: list[str]) -> dict:
    code, out, _ = await _run(args)
    try:
        return json.loads(out) if code == 0 else {}
    except json.JSONDecodeError:
        return {}


async def _find_place(text: str, hint: str = "") -> dict:
    """从问题里找出生地；找不到再用 hint 查城市表"""
    if text:
        hit = await _json(["bzhelper.py", "findcity", "--text", text])
        if hit.get("ok"):
            return hit
    if hint:
        hit = await _json(["bzhelper.py", "city", "--name", hint])
        if hit.get("ok") and hit.get("hits"):
            q, lon = hit["hits"][0]
            return {"ok": True, "name": hint, "qualified": q, "lon": lon}
        hit = await _json(["bzhelper.py", "findcity", "--text", f"{hint}人"])
        if hit.get("ok"):
            return hit
    return {}


async def _solar_to_pillars(req: ChartRequest, b: ChartBundle, place_hint: str = "") -> None:
    city = ""
    if req.city_candidate:
        code, out, _ = await _run(["bzhelper.py", "city", "--name", req.city_candidate])
        try:
            if code == 0 and json.loads(out).get("ok"):
                city = req.city_candidate
        except json.JSONDecodeError:
            pass
    if not city:
        place = await _find_place(b.question, place_hint)
        if place:
            city = place["qualified"] if "/" in place.get("qualified", "") else place["name"]
    if city and b.question.startswith(city):
        b.question = b.question[len(city):].strip()
    args = ["paipan.py", "--date", req.date, "--time", req.time,
            "--gender", "male" if req.gender == "男" else "female", "--format", "json"]
    if city:
        args += ["--city", city]
    code, out, err = await _run(args)
    if code != 0:
        msg = (err or out).strip().splitlines()
        raise ChartError("排盘没排出来：" + (msg[-1] if msg else "未知原因"))
    data = json.loads(out)
    b.pillars = [data["四柱"][k]["干支"] for k in ("year", "month", "day", "hour")]
    b.birth_year = int(req.date[:4])
    runs = (data.get("大运") or {}).get("运程") or []
    if runs:
        b.qiyun = int(runs[0]["起"])
        b.dayun_starts = [str(r["起于"]) for r in runs if r.get("起于")]
    b.qiyun_text = str((data.get("大运") or {}).get("起运年龄") or "")
    solar = data.get("真太阳时") or {}
    line = f"公历 {req.date} {req.time}"
    solar_hm = str(solar.get('真太阳时', ''))[-8:-3] if city else ""
    if city:
        line += f"，{city}，真太阳时 {solar_hm}"
    else:
        line += "，按钟表时间排"
    b.source_lines.append(line)
    b.birth_date, b.clock_time = req.date, req.time
    if _near_zi(req.time) or _near_zi(solar_hm):
        b.zi_note = ZI_NOTE
    if city:
        b.birth_place = city.split("/")[-1]
    qy = (data.get("大运") or {}).get("起运年龄")
    if qy:
        b.source_lines.append(f"起运：{qy}（{(data.get('大运') or {}).get('方向', '')}）")


async def _fill_birth_from_pillars(req: ChartRequest, b: ChartBundle, now_year: int) -> None:
    if req.birth_year and req.qiyun is not None:
        b.birth_year, b.qiyun = req.birth_year, req.qiyun
        b.source_lines.append(f"出生年 {b.birth_year}、{b.qiyun} 岁起运")
        return
    cands: list[dict] = []
    years = [req.birth_year - 1, req.birth_year] if req.birth_year else [None]
    for y in years:
        args = ["bzhelper.py", "reverse", "--pillars", " ".join(b.pillars),
                "--gender", b.gender, "--now", str(now_year)]
        if y:
            args += ["--year", str(y)]
        code, out, _ = await _run(args)
        if code == 0:
            cands += json.loads(out).get("candidates", [])
    if req.birth_year:
        cands = [c for c in cands if c["birth_year"] == req.birth_year]
    if not cands:
        return  # 反推不出日期就不换算大运年份，照给的四柱看
    # 年柱六十年一轮：优先挑现在 12～85 岁里最年轻的那个
    plausible = [c for c in cands if 12 <= now_year - c["birth_year"] <= 85]
    pick = min(plausible or cands, key=lambda c: now_year - c["birth_year"] if now_year >= c["birth_year"] else 999)
    b.birth_year = pick["birth_year"]
    b.qiyun = req.qiyun if req.qiyun is not None else pick["qiyun"]
    line = f"按四柱反推约生于 {pick['date'][:7]}"
    if req.qiyun is None:
        line += f"，{pick['qiyun_text']}起运（{pick['direction']}）"
        b.qiyun_text = pick["qiyun_text"]
        b.dayun_starts = list(pick.get("starts") or [])
    b.source_lines.append(line)
    b.birth_date = pick["date"]


async def build_bundle(req: ChartRequest, school: str, now_year: int, now_month: int,
                       ) -> ChartBundle:
    b = ChartBundle(school=school, pillars=list(req.pillars), gender=req.gender, question=req.question)
    if req.fixes:
        b.source_lines.append("形近字已按地支纠正：" + "、".join(req.fixes))
    if req.mode == "solar":
        await _solar_to_pillars(req, b)
    else:
        bad = _stem_mismatch(b.pillars)
        if bad:
            raise ChartError(bad + "。四柱可能抄错了，核对一下再发。")
        await _fill_birth_from_pillars(req, b, now_year)
        # 不核对时柱，就当给的是准的；问题里提到了出生的钟表时间，只拿来判断要不要加子时提醒
        b.clock_time = find_clock_time(b.question)
        if b.pillars[3][1] == "子" or _near_zi(b.clock_time):
            b.zi_note = ZI_NOTE

    years = [now_year] + ([now_year + 1] if now_month >= 10 else [])
    for y in question_years(b.question, b.birth_year):
        if y not in years:
            years.append(y)
    if re.search(r"明年", b.question) and now_year + 1 not in years:
        years.append(now_year + 1)
    b.liunian = years

    args = [FACT_SCRIPT[school], "--pillars", " ".join(b.pillars), "--gender", b.gender]
    if b.birth_year:
        args += ["--birth-year", str(b.birth_year)]
    if b.qiyun is not None:
        args += ["--qiyun", str(b.qiyun)]
    for y in years:
        args += ["--liunian", str(y)]
    if school == "盲派":
        if b.qiyun_text:
            args += ["--qiyun-text", b.qiyun_text]
        if b.dayun_starts:
            args += ["--starts", ",".join(b.dayun_starts)]
    code, out, err = await _run(args)
    if code != 0 or not out.strip():
        msg = (err or out).strip().splitlines()
        raise ChartError("事实包没算出来：" + (msg[-1] if msg else "未知原因"))
    if school == "盲派":
        # 精简事实包：不附十二长生表，合冲刑害这些都交给模型自己判断
        b.facts = out.strip()
    else:
        b.facts = out.strip() + "\n\n" + _changsheng_for(b, years)
    # 这几行会发出去：万一脚本和引擎里还有直角引号、中间点，换成中文双引号和短横线
    b.source_lines = [_tidy(x) for x in b.source_lines]
    if b.birth_year and b.qiyun is not None:
        if school == "盲派" and b.dayun_starts:
            line = lambda y: exact_dayun(b.pillars, b.gender, b.birth_year, b.dayun_starts, y)  # noqa: E731
        else:
            line = lambda y: current_dayun(b.pillars, b.gender, b.birth_year, b.qiyun, y)  # noqa: E731
        b.current_dayun = line(now_year)
        b.year_dayun = [line(y) for y in years if y != now_year]
    return b


def _changsheng_for(b: ChartBundle, years: list[int]) -> str:
    extra, extra_stems = [], []
    if b.birth_year and b.qiyun is not None:
        seen = set()
        for y in years:
            gz = dayun_gz(b.pillars, b.gender, b.birth_year, b.qiyun, y)
            if gz and gz not in seen:
                seen.add(gz)
                extra.append((f"运{gz}", gz[1]))
                extra_stems.append(gz[0])
    for y in years:
        gz = _gz((y - 4) % 60)
        extra.append((f"{y}年{gz}", gz[1]))
        extra_stems.append(gz[0])
    return changsheng_table(b.pillars, extra, extra_stems)
