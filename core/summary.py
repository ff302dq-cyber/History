"""kp 总结：把上次总结之后的看盘记录按盘分组，每张盘写一份复盘笔记，存好后在网页上看，QQ 小窗只通知一句。

每张盘调两次模型：第一次写总结；第二次专门回头对着原始对话找漏掉的命主真实反馈，反馈一条都不能少。
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from .quiz import QuizError, ask_json, clean
from .quizchart import GZ_RE, chart_pack, normalize_chart

SHANGHAI = ZoneInfo("Asia/Shanghai")
FOLLOW_GAP = 12 * 3600      # 没带盘的追问，离上一张盘多久以内还算这张盘的
GROUP_CHARS = 60000         # 一张盘的对话太长就分段总结
NO_CHART = ""

SUMMARY_TASK = """下面是用户和看盘助手围绕同一张盘的几段对话，按时间排。用户在学盲派看盘，有时会转述命主（盘的主人）的真实情况。请把这张盘写成一份复盘笔记。

- overview：这张盘聊出了哪些主要看法和结论，几句话说清楚，用盲派的说法。
- mistakes：用户自己说出来、后来被指出不对或不准的判断。每条写 mine（用户当时怎么说，尽量用原话）、right（正确的看法）、why（为什么，落到盘上哪一处）。用户只是提问、没有表态的不算。没有就给空列表。
- feedback：命主的真实反馈，一条都不能漏。凡是用户转述的命主实际经历、现状、身份职业、家庭情况、哪年发生了什么、对某条断语说准或不准，都算。每条写 fact（反馈内容，保留原话里的年份、人物、事情）和 check（这条反馈印证或推翻了哪个判断，对不上就空着）。没有就给空列表。
- takeaways：从这张盘学到的、以后看盘要记住的一两点。

只写对话里真实出现过的内容，不补充，不推测。
只输出：{"overview": "", "mistakes": [{"mine": "", "right": "", "why": ""}], "feedback": [{"fact": "", "check": ""}], "takeaways": [""]}"""

NO_CHART_TASK_NOTE = "这些对话没有带盘，是用户问的规则、概念或者别的问题。overview 写聊了哪些问题；feedback 一般没有。"

FEEDBACK_CHECK = """下面是一张盘的原始对话，和已经整理出来的命主真实反馈。请把对话从头到尾再看一遍，找出被漏掉的命主真实反馈：用户转述的命主实际经历、现状、身份职业、家庭情况、哪年发生了什么、对某条断语说准或不准。已经整理过的不要重复。
只输出：{"missing": [{"fact": "", "check": ""}]}，没有漏的就给空列表。"""


def _day(ts: int) -> str:
    if not ts:
        return "日期不详"
    d = datetime.fromtimestamp(int(ts), SHANGHAI)
    return f"{d.month}月{d.day}日"


def build_groups(entries: list[dict], start: int) -> dict[str, list[dict]]:
    """把第 start 条以后的记录按盘分组。没带盘的追问跟着同一个人上一张盘走（隔太久就不算）"""
    groups: dict[str, list[dict]] = {}
    last_chart: dict[str, str] = {}
    last_t: dict[str, int] = {}
    for i, e in enumerate(entries):
        uid = str(e.get("uid", ""))
        t = int(e.get("t") or 0)
        chart = normalize_chart(e.get("chart")) if e.get("chart") else ""
        if not chart and uid in last_chart:
            gap_ok = not t or not last_t.get(uid) or t - last_t[uid] <= FOLLOW_GAP
            if gap_ok:
                chart = last_chart[uid]
        if e.get("chart"):
            last_chart[uid] = chart
        last_t[uid] = t or last_t.get(uid, 0)
        if i >= start:
            groups.setdefault(chart or NO_CHART, []).append(e)
    return groups


def _records_text(items: list[dict]) -> list[str]:
    """一组对话的文字，太长就切成几段"""
    blocks = []
    for n, e in enumerate(items, 1):
        q = str(e.get("q", ""))[:2500]
        a = str(e.get("a", ""))[:6000]
        blocks.append(f"【第 {n} 段，{_day(int(e.get('t') or 0))}】\n用户：{q}\n助手：{a}")
    parts, cur, size = [], [], 0
    for b in blocks:
        if cur and size + len(b) > GROUP_CHARS:
            parts.append("\n\n".join(cur))
            cur, size = [], 0
        cur.append(b)
        size += len(b)
    if cur:
        parts.append("\n\n".join(cur))
    return parts


def _list(data: dict, key: str, fields: tuple[str, ...]) -> list[dict]:
    out = []
    for x in data.get(key) or []:
        if isinstance(x, dict):
            item = {f: clean(x.get(f)) for f in fields}
            if item[fields[0]]:
                out.append(item)
    return out


async def summarize_group(provider: Any, chart: str, items: list[dict], timeout: int) -> dict:
    head = f"这张盘：{chart}" if chart else NO_CHART_TASK_NOTE
    overview, mistakes, feedback, takeaways = [], [], [], []
    parts = _records_text(items)
    for text in parts:
        data = await ask_json(provider, f"{SUMMARY_TASK}\n\n{head}\n\n{text}", timeout)
        if clean(data.get("overview")):
            overview.append(clean(data.get("overview")))
        mistakes += _list(data, "mistakes", ("mine", "right", "why"))
        got = _list(data, "feedback", ("fact", "check"))
        # 第二遍：专门找漏掉的命主反馈
        if chart:
            known = "\n".join(f"- {f['fact']}" for f in got) or "（还没整理出任何反馈）"
            try:
                more = await ask_json(provider, f"{FEEDBACK_CHECK}\n\n【已经整理的反馈】\n{known}\n\n【原始对话】\n{text}", timeout)
                got += _list(more, "missing", ("fact", "check"))
            except QuizError:
                pass
        feedback += got
        takeaways += [clean(x) for x in (data.get("takeaways") or []) if clean(x)]
    times = [int(e.get("t") or 0) for e in items if e.get("t")]
    return {
        "chart": chart, "overview": "\n".join(overview), "mistakes": mistakes, "feedback": feedback,
        "takeaways": takeaways, "count": len(items),
        "first_t": min(times) if times else 0, "last_t": max(times) if times else 0,
    }


async def summarize_all(provider: Any, entries: list[dict], start: int, timeout: int, step: Any = None) -> list[dict]:
    say = step or (lambda _t: None)
    groups = build_groups(entries, start)
    order = sorted(groups, key=lambda c: (c == NO_CHART, min(int(e.get("t") or 0) for e in groups[c])))
    sem = asyncio.Semaphore(3)
    done = 0

    async def one(chart: str) -> dict:
        nonlocal done
        async with sem:
            for attempt in range(2):  # 一张盘失败再来一次，还不行整次总结作废，进度不前移
                try:
                    res = await summarize_group(provider, chart, groups[chart], timeout)
                    break
                except QuizError:
                    if attempt == 1:
                        raise
            res["info"] = {}
            if chart:
                pack = await chart_pack(chart)
                res["info"] = pack["info"] if pack else {}
        done += 1
        say(f"正在总结（{done} / {len(order)}）")
        return res

    return list(await asyncio.gather(*(one(c) for c in order)))


def summary_notice(summary: dict) -> str:
    """写好以后发 QQ 小窗的一句通知，总结本身只在网页上看"""
    charts = [c for c in summary["charts"] if c["chart"]]
    other = any(not c["chart"] for c in summary["charts"])
    fb = sum(len(c["feedback"]) for c in summary["charts"])
    mk = sum(len(c["mistakes"]) for c in summary["charts"])
    return (
        f"kp 总结写好了：{_day(summary['from_t'])} 到 {_day(summary['to_t'])} 的 {summary['count']} 条看盘记录，"
        f"共 {len(charts)} 张盘" + ("，另有没带盘的问答" if other else "") + f"，看错 {mk} 处，命主真实反馈 {fb} 条。\n"
        "去 AstrBot 后台 kp 错题本页面的“总结”里看。"
    )


def new_summary(sid: int, charts: list[dict], entries: list[dict], start: int, end: int) -> dict:
    times = [int(e.get("t") or 0) for e in entries[start:end] if e.get("t")]
    return {
        "id": sid, "created": int(time.time()), "count": end - start, "from_index": start, "to_index": end,
        "from_t": min(times) if times else 0, "to_t": max(times) if times else 0, "charts": charts,
    }


# ---------- kp 更新：总结过的盘后来又有了命主反馈 ----------
UPDATE_TASK = """用户之前总结过下面这张盘，现在又拿到了命主的新反馈，请把新反馈并进这张盘的复盘笔记。

- feedback：把新反馈拆成一条一条，一条都不能漏；之前总结里“已有反馈”记过的不要重复写。每条写 fact（反馈内容，保留原话里的年份、人物、事情）和 check（这条反馈印证或推翻了之前哪个判断，对不上就空着）。
- mistakes：之前总结里用户自己的判断，被这次反馈证明不对的。每条写 mine（用户当时的判断）、right（按反馈和盘应该怎么看）、why（落到盘上哪一处）。没有就给空列表。
- note：这次反馈对之前的看法意味着什么，几句话，用盲派的说法。
- takeaways：从这次反馈学到的一两点，没有就给空列表。

只根据之前的总结和新反馈写，不补充，不推测。
只输出：{"feedback": [{"fact": "", "check": ""}], "mistakes": [{"mine": "", "right": "", "why": ""}], "note": "", "takeaways": [""]}"""


def pillars_key(text: str) -> str:
    """取文字里的四柱，月干时干按五虎遁五鼠遁规整，只比四柱不比乾坤。没有四柱返回空字符串"""
    gz = GZ_RE.findall(str(text or ""))
    if len(gz) < 4:
        return ""
    norm = normalize_chart(" ".join(gz[:4]) + " 乾造")
    return " ".join((norm or " ".join(gz[:4])).split()[:4])


def _old_summary_text(items: list[dict]) -> str:
    out = []
    for c in items:
        out.append(f"【{_day(c.get('last_t', 0))} 前的总结】")
        if c.get("overview"):
            out.append("看法：" + c["overview"])
        for m in c.get("mistakes", []):
            out.append(f"看错：{m.get('mine', '')}（正确：{m.get('right', '')}）")
        for f in c.get("feedback", []) + [x for u in c.get("updates", []) for x in u.get("feedback", [])]:
            out.append("已有反馈：" + f.get("fact", ""))
    return "\n".join(out)


async def update_chart(provider: Any, chart: str, items: list[dict], text: str, timeout: int) -> dict:
    prompt = f"{UPDATE_TASK}\n\n这张盘：{chart}\n\n【之前的总结】\n{_old_summary_text(items)}\n\n【新反馈，用户原话】\n{text}"
    data = await ask_json(provider, prompt, timeout)
    feedback = _list(data, "feedback", ("fact", "check"))
    if not feedback:  # 反馈一条都不能丢：模型没拆出来就把原话整条记上
        feedback = [{"fact": text, "check": ""}]
    return {
        "t": int(time.time()), "text": text, "note": clean(data.get("note")), "feedback": feedback,
        "mistakes": _list(data, "mistakes", ("mine", "right", "why")),
        "takeaways": [clean(x) for x in (data.get("takeaways") or []) if clean(x)],
    }


def raw_update(text: str) -> dict:
    """模型出错时也把原话存下，反馈不丢"""
    return {"t": int(time.time()), "text": text, "note": "", "feedback": [{"fact": text, "check": ""}],
            "mistakes": [], "takeaways": [], "raw": True}


def update_notice(chart: str, up: dict) -> str:
    if up.get("raw"):
        return (f"kp 总结更新：{chart} 的新反馈已经原样记上了，但模型没分析成功。\n"
                "去 AstrBot 后台 kp 错题本页面的“总结”里看。")
    more = f"，新发现看错 {len(up['mistakes'])} 处" if up["mistakes"] else ""
    return (f"kp 总结更新好了：{chart} 加了 {len(up['feedback'])} 条命主真实反馈{more}。\n"
            "去 AstrBot 后台 kp 错题本页面的“总结”里看。")
