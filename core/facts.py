"""kp 消息里带了一张盘时，用代码把能算死的东西算好，附在这一问后面交给模型。

没认出盘就返回 None，消息照普通问答走。公历生日要日期、时间、性别都齐才算一张盘；
连着写了四个干支就算一张盘，排不出来（缺性别、阴阳不配、五虎遁五鼠遁对不上）抛 ChartError。
"""

from __future__ import annotations

from dataclasses import dataclass

from .charting import ChartError, build_bundle
from .parse import parse_request

FACT_NOTE = {
    "盲派": "下面是代码按四柱算出来的事实包，只有十神、藏干、旬空、大运流年和交运时间，这几样以它为准，不用自己重算。合冲刑害、强弱、做功这些包里没有，由你自己判断。",
    "子平": (
        "下面是代码按四柱算出来的事实包：十神、藏干、十二长生、刑冲合害、墓库、旬空、禄刃、"
        "起运岁数、大运起止年份、流年干支都以它为准，不用自己重算。十二长生以末尾那张速查表为准。"
    ),
}

DEFAULT_FACT_PROMPT = "旬空大部分时候不用论。只有问到流年大运、应期，或者这次看得比较细的时候，才把旬空考虑进去；要写的话放在分析的最后单独一小段，不穿插在前面的分析里。事实包里列出的旬空也照这条处理。"


@dataclass
class ChartFacts:
    block: str          # 附在问题后面给模型看的那一大段
    zi_note: str = ""   # 子时附近的提醒，只发给用户
    chart: str = ""     # “四柱 乾造/坤造”，记进学习记录给出题用


def _chart_lines(bundle) -> list[str]:
    lines = [f"- 四柱：{' '.join(bundle.pillars)}（{'乾造' if bundle.gender == '男' else '坤造'}）"]
    lines += [f"- {s}" for s in bundle.source_lines]
    lines.append(f"- 当前：{bundle.current_dayun or '大运年份未知'}")
    lines += [f"- {x}" for x in bundle.year_dayun]
    return lines


async def chart_facts(text: str, school: str, now_year: int, now_month: int,
                      fact_prompt: str = "") -> ChartFacts | None:
    req = parse_request(text)
    if req.error == "need_input":
        return None
    # 只有日期、没带时间或性别的，多半是问题里提到的某一天，照普通问答走
    if req.mode == "solar" and req.error:
        return None
    if req.error:
        raise ChartError(req.error)
    bundle = await build_bundle(req, school, now_year, now_month)
    note = FACT_NOTE[school] + (f"\n{fact_prompt.strip()}" if fact_prompt.strip() else "")
    block = (
        "【这张盘】\n" + "\n".join(_chart_lines(bundle))
        + f"\n\n【事实包（{school}）】\n{note}\n\n{bundle.facts}"
    )
    chart = f"{' '.join(bundle.pillars)} {'乾造' if bundle.gender == '男' else '坤造'}"
    return ChartFacts(block=block, zi_note=bundle.zi_note, chart=chart)
