"""错题本题目里的盘：规整写法、按五虎遁五鼠遁校正月干时干、真排一遍算出盲派事实包。

模型出题时可以用看过的盘，也可以改一改、自己编；编出来的盘只有在这里排得出来才留下。
"""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .facts import DEFAULT_FACT_PROMPT, chart_facts

STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
GZ_RE = re.compile(f"[{STEMS}][{BRANCHES}]")
SHANGHAI = ZoneInfo("Asia/Shanghai")
OLDEST_BIRTH_YEAR = 1930  # 反推出来比这还早的盘不要，题里问流年会很怪


def _valid(gz: str) -> bool:
    return STEMS.index(gz[0]) % 2 == BRANCHES.index(gz[1]) % 2


def normalize_chart(raw) -> str:
    """规整成“甲子 丙寅 戊申 壬子 乾造”；月干、时干不对就按五虎遁、五鼠遁改对。排不成返回空字符串"""
    s = str(raw or "")
    gz = GZ_RE.findall(s)
    if len(gz) < 4:
        return ""
    gz = gz[:4]
    if re.search("坤|女", s):
        sex = "坤造"
    elif re.search("乾|男", s):
        sex = "乾造"
    else:
        return ""
    if not (_valid(gz[0]) and _valid(gz[2])):
        return ""
    ys, mb = STEMS.index(gz[0][0]), BRANCHES.index(gz[1][1])
    gz[1] = STEMS[((ys % 5) * 2 + 2 + (mb - 2) % 12) % 10] + gz[1][1]
    ds, hb = STEMS.index(gz[2][0]), BRANCHES.index(gz[3][1])
    gz[3] = STEMS[((ds % 5) * 2 + hb) % 10] + gz[3][1]
    return " ".join(gz) + " " + sex


def chart_info(block: str) -> dict:
    """从事实包里取出网页上要显示的：约哪年生、几岁起运、每步大运"""
    info: dict = {"birth": "", "qiyun": "", "dayun": []}
    m = re.search(r"约生于 (\d{4})-(\d{1,2})", block)
    if m:
        info["birth"] = f"约 {m.group(1)} 年 {int(m.group(2))} 月生"
        info["birth_year"] = int(m.group(1))
    m = re.search(r"(\d+年(?:\d+个月)?(?:\d+天)?起运（[顺逆]行）)", block)
    if m:
        info["qiyun"] = m.group(1)
    for line in block.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 6 and cells[0].isdigit() and GZ_RE.fullmatch(cells[1] or ""):
            start = re.search(r"\d{4}", cells[4] or "")
            info["dayun"].append({"gz": cells[1], "year": start.group(0) if start else "",
                                  "age": cells[5].replace("起", "").strip()})
    return info


async def chart_pack(chart: str) -> dict | None:
    """真排一遍。返回 {chart, facts, info}，排不出来返回 None"""
    parts = chart.split()
    if len(parts) != 5:
        return None
    now = datetime.now(SHANGHAI)
    text = " ".join(parts[:4]) + (" 男" if parts[4] == "乾造" else " 女")
    try:
        facts = await chart_facts(text, "盲派", now.year, now.month, DEFAULT_FACT_PROMPT)
    except Exception:  # noqa: BLE001 - 编的盘排不出来很正常，丢掉就是
        return None
    if facts is None:
        return None
    info = chart_info(facts.block)
    # 反推不出出生年的盘在历史上不存在，大运流年也排不出来，不要
    if not info.get("birth_year") or info["birth_year"] < OLDEST_BIRTH_YEAR:
        return None
    return {"chart": chart, "facts": facts.block, "info": info}
