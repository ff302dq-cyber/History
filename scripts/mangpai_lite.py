#!/usr/bin/env python3
"""盲派精简事实包：只列十神、藏干、旬空、大运流年和每步大运的交运时间。

合冲刑害、墓库、虚实、强弱、做功这些一概不算，交给模型自己判断。

用法：
  mangpai_lite.py --pillars "辛巳 庚寅 戊申 戊午" --gender 女 --birth-year 2001 --qiyun 6 \
      --qiyun-text "6年5个月12天" --starts 2007-07-26,2017-07-26,... --liunian 2026 --liunian 2027
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from paipan_facts import HIDDEN, JIAZI, YANG, shishen, xunkong  # noqa: E402

POS = ["年", "月", "日", "时"]


def hidden_text(day: str, branch: str) -> str:
    return "、".join(f"{s}{shishen(day, s)}" for s in HIDDEN[branch])


def gz_shishen(day: str, gz: str) -> str:
    """干十神 / 支本气十神"""
    return f"{shishen(day, gz[0])}/{shishen(day, HIDDEN[gz[1]][0])}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pillars", required=True)
    ap.add_argument("--gender", required=True, choices=["男", "女"])
    ap.add_argument("--birth-year", type=int)
    ap.add_argument("--qiyun", type=int)
    ap.add_argument("--qiyun-text", default="")
    ap.add_argument("--starts", default="", help="每步大运的交运日期，逗号分隔，按步数排")
    ap.add_argument("--dayun-count", type=int, default=8)
    ap.add_argument("--liunian", type=int, action="append", default=[])
    a = ap.parse_args()

    pillars = a.pillars.split()
    if len(pillars) != 4 or any(p not in JIAZI for p in pillars):
        print("四柱格式不对", file=sys.stderr)
        return 2
    day = pillars[2][0]
    starts = [s for s in a.starts.split(",") if s.strip()]
    out = []
    w = out.append

    w(f"# 盲派事实包　{' '.join(pillars)}　（{'男' if a.gender == '男' else '女'}命）")
    w("")
    w("> 只列十神、藏干、旬空、大运流年和交运时间，四柱以用户给的为准。合冲刑害、强弱、做功这些都没有算，由你自己判断。")
    w("")

    w("## 一、十神与藏干")
    w("")
    w("| 柱 | 干支 | 天干十神 | 地支藏干（十神，本气在前） |")
    w("|---|---|---|---|")
    for i, p in enumerate(pillars):
        stem_ss = "日主" if i == 2 else shishen(day, p[0])
        w(f"| {POS[i]} | {p} | {stem_ss} | {hidden_text(day, p[1])} |")
    w("")

    w("## 二、旬空（年柱、日柱两查）")
    w("")
    for i in (0, 2):
        kong, head = xunkong(pillars[i])
        hits = [f"{POS[j]}支{pillars[j][1]}" for j in range(4) if pillars[j][1] in kong]
        w(f"- {POS[i]}柱{pillars[i]}（{head}旬）空{kong}；原局落空：{'、'.join(hits) if hits else '无'}")
    w("")

    forward = (pillars[0][0] in YANG) == (a.gender == "男")
    idx = JIAZI.index(pillars[1])
    steps = [JIAZI[(idx + k) % 60] if forward else JIAZI[(idx - k) % 60] for k in range(1, a.dayun_count + 1)]
    w("## 三、大运")
    w("")
    head = "顺行" if forward else "逆行"
    if a.qiyun_text:
        head += f"，{a.qiyun_text}起运"
    elif a.qiyun is not None:
        head += f"，约 {a.qiyun} 岁起运"
    if not starts:
        head += "（没有准确出生时刻，交运时间按整年估）"
    w(f"- {head}")
    w("")
    w("| 步 | 大运 | 干支十神 | 运支藏干 | 交运时间 | 年龄 |")
    w("|---|---|---|---|---|---|")
    spans: list[tuple[str, str, str]] = []  # (大运, 起, 止) 起止为 YYYY-MM-DD 或 YYYY
    for k, gz in enumerate(steps):
        age = f"约{a.qiyun + k * 10}岁起" if a.qiyun is not None else ""
        if k < len(starts):
            begin = starts[k]
            end = starts[k + 1] if k + 1 < len(starts) else ""
        elif a.qiyun is not None and a.birth_year:
            begin = str(a.birth_year + a.qiyun + k * 10)
            end = str(a.birth_year + a.qiyun + k * 10 + 10)
        else:
            begin = end = ""
        spans.append((gz, begin, end))
        w(f"| {k + 1} | {gz} | {gz_shishen(day, gz)} | {hidden_text(day, gz[1])} | {begin or '未知'} | {age} |")
    w("")

    if a.liunian:
        w("## 四、流年（以立春换年）")
        w("")
        w("| 年 | 干支 | 干支十神 | 支藏干 | 所在大运 |")
        w("|---|---|---|---|---|")
        for y in a.liunian:
            gz = JIAZI[(y - 4) % 60]
            w(f"| {y} | {gz} | {gz_shishen(day, gz)} | {hidden_text(day, gz[1])} | {which_dayun(y, spans)} |")
        w("")
    print("\n".join(out).rstrip())
    return 0


def which_dayun(year: int, spans: list[tuple[str, str, str]]) -> str:
    if not spans or not spans[0][1]:
        return "未知"
    first = spans[0][1]
    if year < int(first[:4]):
        return f"未起运（{first[:7] if len(first) > 4 else first + '年'}起运）"
    for k, (gz, begin, _end) in enumerate(spans):
        if not begin or int(begin[:4]) > year:
            continue
        nxt = spans[k + 1] if k + 1 < len(spans) else None
        if nxt and nxt[1] and int(nxt[1][:4]) == year:
            if len(nxt[1]) > 4:  # 有准确交运日期：这一年中途换运
                return f"{gz}，{int(nxt[1][5:7])}月{int(nxt[1][8:10])}日起交{nxt[0]}"
            return nxt[0]  # 只按整年估，交运那年就算新运
        if not nxt or not nxt[1] or int(nxt[1][:4]) > year:
            return gz
    return "超出所列大运"


if __name__ == "__main__":
    sys.exit(main())
