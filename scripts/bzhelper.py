#!/usr/bin/env python3
"""插件用的小工具（输出 JSON）。

  city    --name 北京                 城市表里查不查得到
  findcity --text "乌鲁木齐出生 早上7点"   从一段自由文本里找出生地（要带出生、老家这类字眼）
  solar   --date 2001-03-10 --time 10:50 --lon 87.6
          钟表时间换真太阳时，给出时支和离时辰边界还有几分钟
  reverse --pillars "辛巳 庚寅 戊申 戊午" --gender 女 --now 2026 [--year 2001]
          由四柱反推公历出生日期，顺带算起运岁数。
          年柱六十年一轮，所以会给出多个候选，插件按年龄合理性挑一个。

排盘引擎是 engine/bazi（bazi-fortune，MIT），这里只调用。引擎代码没改，只把注释和提示文字里的直角引号、中间点换成了中文双引号和短横线。
"""
import argparse
import json
import sys
import re
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "engine"))

from bazi.chart import BirthInput, build_chart, _day_pillar_index  # noqa: E402
from bazi.astro import branch_from_solar_minutes, to_true_solar_time  # noqa: E402
from bazi.cities import CITY_INDEX, lookup_city  # noqa: E402
from bazi.dayun import compute_dayun  # noqa: E402

STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"


def gz_index(gz: str) -> int:
    s, b = STEMS.index(gz[0]), BRANCHES.index(gz[1])
    for i in range(60):
        if i % 10 == s and i % 12 == b:
            return i
    raise ValueError(f"不合法的干支：{gz}")


def hour_for_branch(b: int) -> tuple[int, int]:
    # 子时取 0:30（避开晚子时口径），其余取时辰正中
    return (0, 30) if b == 0 else (2 * b, 0)


def reverse(pillars: list[str], gender: str, now: int, only_year: int | None):
    yi, mi, di, hi = (gz_index(p) for p in pillars)
    g = {"男": "male", "女": "female"}[gender]
    hh, mm = hour_for_branch(hi % 12)
    years = [only_year] if only_year else range(now - 120, now + 1)
    found = []
    for y in years:
        if (y - 4) % 60 != yi:
            continue
        d = date(y, 1, 20)
        end = date(y + 1, 2, 20)
        while d <= end:
            if _day_pillar_index(d.year, d.month, d.day) == di:
                try:
                    chart = build_chart(BirthInput(year=d.year, month=d.month, day=d.day,
                                                   hour=hh, minute=mm, gender=g))
                except ValueError:
                    chart = None
                if chart and [chart.pillars[k].ganzhi for k in ("year", "month", "day", "hour")] == pillars:
                    info, dy = compute_dayun(chart, 8)
                    found.append({
                        "date": d.isoformat(),
                        "time": f"{hh:02d}:{mm:02d}",
                        "birth_year": d.year,
                        "qiyun": dy[0].start_age,
                        "qiyun_text": f"{info.years}年{info.months}个月{info.days}天",
                        "direction": info.direction,
                        "starts": [x.start_date.isoformat() for x in dy if x.start_date],
                    })
                d += timedelta(days=60)
            else:
                d += timedelta(days=1)
    return found


# 只有省名、没具体城市时，按省会经度粗估（只用来提醒北京时间和当地太阳时差多少）
PROVINCE_LON = {"新疆": 87.6, "西藏": 91.1, "青海": 101.8, "甘肃": 103.8, "宁夏": 106.3, "四川": 104.1,
                "云南": 102.7, "内蒙古": 111.7, "黑龙江": 126.6, "吉林": 125.3}
BIRTH_CUE_BEFORE = r"(?:出生于|出生在|出生地[:：是]?|生于|生在|老家[是在]?|籍贯[:：是]?)\s*"
BIRTH_CUE_AFTER = r"\s*(?:市|县|区|省)?\s*(?:出生|生人|生的|人)"


def find_city(text: str):
    """在自由文本里找出生地：名字前后要有出生、老家、某某人这类字眼，避免把工作地当出生地。"""
    names = sorted({k for k in CITY_INDEX if "/" not in k and len(k) >= 2} | set(PROVINCE_LON), key=len, reverse=True)
    for n in names:
        pat = rf"{BIRTH_CUE_BEFORE}{re.escape(n)}|{re.escape(n)}{BIRTH_CUE_AFTER}"
        if re.search(pat, text):
            hits = CITY_INDEX.get(n, [])
            if len({round(lon, 1) for _, lon in hits}) == 1:
                return {"ok": True, "name": n, "qualified": str(hits[0][0]), "lon": hits[0][1]}
            if n in PROVINCE_LON:
                return {"ok": True, "name": n, "qualified": n, "lon": PROVINCE_LON[n], "rough": True}
    return {"ok": False}


def solar(d: str, t: str, lon: float):
    y, m, dd = (int(x) for x in d.split("-"))
    hh, mi = (int(x) for x in t.split(":"))
    ts = to_true_solar_time(datetime(y, m, dd, hh, mi), lon)
    mins = ts.hour * 60 + ts.minute + ts.second / 60
    # 时辰边界：奇数点整（23、1、3……21 点）
    edge = min(min(abs(mins - b), 1440 - abs(mins - b)) for b in range(60, 1440, 120))
    return {"ok": True, "solar": f"{ts.hour:02d}:{ts.minute:02d}", "branch": BRANCHES[branch_from_solar_minutes(mins)],
            "edge_minutes": round(edge), "lon": lon, "offset_minutes": round(ts.longitude_minutes + ts.equation_minutes)}


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("city")
    c.add_argument("--name", required=True)
    r = sub.add_parser("reverse")
    r.add_argument("--pillars", required=True)
    r.add_argument("--gender", required=True, choices=["男", "女"])
    r.add_argument("--now", type=int, required=True)
    r.add_argument("--year", type=int)
    f = sub.add_parser("findcity")
    f.add_argument("--text", required=True)
    so = sub.add_parser("solar")
    so.add_argument("--date", required=True)
    so.add_argument("--time", required=True)
    so.add_argument("--lon", type=float, required=True)
    a = ap.parse_args()
    if a.cmd == "findcity":
        print(json.dumps(find_city(a.text), ensure_ascii=False))
        return 0
    if a.cmd == "solar":
        print(json.dumps(solar(a.date, a.time, a.lon), ensure_ascii=False))
        return 0
    if a.cmd == "city":
        hits = lookup_city(a.name)
        print(json.dumps({"ok": bool(hits), "hits": [[str(q), lon] for q, lon in hits[:3]]}, ensure_ascii=False))
        return 0
    pillars = a.pillars.split()
    print(json.dumps({"ok": True, "candidates": reverse(pillars, a.gender, a.now, a.year)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
