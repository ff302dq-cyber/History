"""kp 错题本跟模型打交道的三件事：整理易错点、出一套题、批改主观题。

模型一律只回一个 JSON 对象，代码负责解析和逐项校验，不合格的条目直接丢掉。
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import time
from typing import Any

from .render import _fix_chars

COACH_SYSTEM = (
    "你是用户学八字看盘的陪练教练。流派口径以对话记录里讨论的为准，不要自己换口径。"
    "你只输出一个 JSON 对象，不要任何别的文字，不要代码块标记。"
)

TYPES = ("judge", "choice", "fix", "chart")
TYPE_NAMES = {"judge": "判断题", "choice": "选择题", "fix": "改错题", "chart": "看盘题"}
VERDICTS = ("对", "部分对", "错")


class QuizError(Exception):
    """要原样告诉用户的错误"""


def clean(text: Any) -> str:
    return _fix_chars(str(text or "")).strip()


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("没有 JSON")
    data = json.loads(m.group(0))
    if not isinstance(data, dict):
        raise ValueError("JSON 不是对象")
    return data


async def ask_json(provider: Any, prompt: str, timeout: int) -> dict:
    """调一次模型拿 JSON，解析失败再试一次"""
    last = ""
    for _ in range(2):
        try:
            resp = await asyncio.wait_for(
                provider.text_chat(prompt=prompt, system_prompt=COACH_SYSTEM, contexts=[]),
                timeout=timeout,
            )
        except asyncio.TimeoutError as exc:
            raise QuizError(f"模型 {timeout} 秒内没有回应") from exc
        if getattr(resp, "role", "") == "err":
            raise QuizError(f"模型报错：{str(resp.completion_text or '')[:150]}")
        last = str(resp.completion_text or "")
        try:
            return _parse_json(last)
        except (ValueError, json.JSONDecodeError):
            continue
    raise QuizError("模型两次都没按格式回答：" + last[:80])


# ---------------- 整理易错点 ----------------

EXTRACT_TASK = """下面是用户和看盘助手的对话记录，用户在学八字看盘。请找出用户自己的判断被助手指出不对、不准或者不完整的地方，整理成易错点。

规则：
- 只算用户自己说出过的判断。用户只是提问、没有表态的不算；助手自己前后改口的不算。
- 同一个知识点已经在【已有易错点】里的，same_as 填它的编号，不要重复新建；新知识点 same_as 留空。
- topic：知识点，一句话，比如“寅巳穿只伤不制”。
- wrong：用户当时的说法，尽量用原话，简短。
- right：正确的说法。
- basis：为什么，一两句。
- chart：出自哪张盘，照记录里的“盘”原样抄（四柱加乾造或坤造），没有就留空。

只输出：{"cards": [{"same_as": "", "topic": "", "wrong": "", "right": "", "basis": "", "chart": ""}]}，一条都没有就输出 {"cards": []}。"""


def _entry_text(i: int, e: dict) -> str:
    when = time.strftime("%Y-%m-%d", time.localtime(int(e.get("t") or 0))) if e.get("t") else "日期不详"
    q = str(e.get("q", ""))[:1500]
    a = str(e.get("a", ""))[:3000]
    chart = e.get("chart") or "（这一问没带盘）"
    return f"【第{i}条 {when}】\n盘：{chart}\n用户：{q}\n助手：{a}"


def extract_batches(entries: list[tuple[int, dict]], limit_chars: int = 24000) -> list[list[tuple[int, dict]]]:
    batches, cur, size = [], [], 0
    for item in entries:
        n = len(_entry_text(*item))
        if cur and size + n > limit_chars:
            batches.append(cur)
            cur, size = [], 0
        cur.append(item)
        size += n
    if cur:
        batches.append(cur)
    return batches


async def extract_cards(provider: Any, batch: list[tuple[int, dict]], cards: list[dict], timeout: int) -> list[dict]:
    known = "\n".join(f"- {c['id']}：{c.get('topic', '')}" for c in cards) or "（还没有）"
    records = "\n\n".join(_entry_text(i, e) for i, e in batch)
    prompt = f"{EXTRACT_TASK}\n\n【已有易错点】\n{known}\n\n【对话记录】\n{records}"
    data = await ask_json(provider, prompt, timeout)
    out = []
    for c in data.get("cards") or []:
        if not isinstance(c, dict):
            continue
        item = {k: clean(c.get(k)) for k in ("same_as", "topic", "wrong", "right", "basis", "chart")}
        if item["topic"] and item["right"]:
            out.append(item)
    return out


def merge_cards(cards: list[dict], found: list[dict], state: dict, when: int) -> int:
    """把这批找到的易错点并进卡片，返回新建了几张"""
    by_id = {c["id"]: c for c in cards}
    created = 0
    for f in found:
        old = by_id.get(f["same_as"])
        if old:
            old["seen"] = int(old.get("seen", 1)) + 1
            old["last_seen"] = when
            for k in ("wrong", "right", "basis"):
                if f[k]:
                    old[k] = f[k]
            if f["chart"] and not old.get("chart"):
                old["chart"] = f["chart"]
            continue
        cid = f"c{state['next_card']}"
        state["next_card"] += 1
        card = {
            "id": cid, "topic": f["topic"], "wrong": f["wrong"], "right": f["right"], "basis": f["basis"],
            "chart": f["chart"], "seen": 1, "quiz_right": 0, "quiz_wrong": 0,
            "created": when, "last_seen": when, "last_quizzed": 0,
        }
        cards.append(card)
        by_id[cid] = card
        created += 1
    return created


# ---------------- 出题 ----------------

def card_weight(c: dict, now: int) -> float:
    days = (now - int(c.get("last_quizzed") or 0)) / 86400 if c.get("last_quizzed") else 7
    w = 1 + int(c.get("seen", 1)) + 2 * int(c.get("quiz_wrong", 0)) - int(c.get("quiz_right", 0)) + 0.3 * min(days, 7)
    return max(w, 0.2)


def pick_cards(cards: list[dict], k: int, now: int) -> list[dict]:
    """按权重抽卡，不放回：错得多、反复出现、好久没考的更容易被抽到"""
    pool = list(cards)
    picked = []
    while pool and len(picked) < k:
        weights = [card_weight(c, now) for c in pool]
        c = random.choices(pool, weights=weights, k=1)[0]
        picked.append(c)
        pool.remove(c)
    return picked


def type_plan(size: int, has_chart: bool) -> dict[str, int]:
    judge = max(1, round(size * 0.3))
    choice = max(1, round(size * 0.3))
    chart = max(1, round(size * 0.2)) if has_chart else 0
    fix = max(size - judge - choice - chart, 1)
    return {"judge": judge, "choice": choice, "fix": fix, "chart": chart}


MAKE_TASK = """请根据下面这些易错点，给用户出一套练习题，专门考这些容易错的地方。

要求：
- 一共 {size} 道：判断题 {judge} 道、选择题 {choice} 道、改错题 {fix} 道、看盘题 {chart} 道。
- 每道题都要扣住某个易错点，cards 填它考的易错点编号。换着角度考，别把易错点原句改个字就当题。
- judge：stem 是一句可以判对错的说法，answer 填 true 或 false。对的错的都要有，别全出错的。
- choice：单选，options 给 4 个选项（只写内容，不要写 A、B 这些字母），answer 填正确选项的序号，从 0 开始数。干扰项要像真的，最好用用户当时的错误想法当干扰项。
- fix：stem 写一段两三句的断语，里面藏一到两个错，让用户找出来并改正；answer 写错在哪、应该怎么说。
- chart：chart 只能从【可用的盘】里原样挑一张，stem 问这张盘上一个具体的判断（比如某组作用怎么读、某步运的应期），答案要能从盘上推出来；answer 写参考答案的要点。
- 每道题都写 explanation：为什么，点出容易错在哪。
- 不要和【最近出过的题】重复。

只输出：{{"questions": [{{"type": "judge", "stem": "", "answer": true, "explanation": "", "cards": ["c1"]}}, {{"type": "choice", "stem": "", "options": ["", "", "", ""], "answer": 0, "explanation": "", "cards": []}}, {{"type": "fix", "stem": "", "answer": "", "explanation": "", "cards": []}}, {{"type": "chart", "chart": "", "stem": "", "answer": "", "explanation": "", "cards": []}}]}}"""


def _norm_chart(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _as_bool(v: Any) -> bool | None:
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in ("true", "对", "正确", "是", "1"):
        return True
    if s in ("false", "错", "错误", "否", "0"):
        return False
    return None


def _as_index(v: Any, n: int) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if 0 <= v < n else None
    s = str(v).strip().upper()
    if len(s) == 1 and "A" <= s <= "Z":
        i = ord(s) - ord("A")
        return i if i < n else None
    return int(s) if s.isdigit() and int(s) < n else None


def validate_questions(raw: Any, card_ids: set[str], charts: list[str]) -> list[dict]:
    allowed = {_norm_chart(c) for c in charts}
    out = []
    for q in raw if isinstance(raw, list) else []:
        if not isinstance(q, dict) or q.get("type") not in TYPES:
            continue
        t = q["type"]
        item = {
            "type": t,
            "stem": clean(q.get("stem")),
            "explanation": clean(q.get("explanation")),
            "cards": [c for c in (q.get("cards") or []) if isinstance(c, str) and c in card_ids],
        }
        if not item["stem"]:
            continue
        if t == "judge":
            ans = _as_bool(q.get("answer"))
            if ans is None:
                continue
            item["answer"] = ans
        elif t == "choice":
            opts = [clean(o) for o in (q.get("options") or []) if clean(o)]
            ans = _as_index(q.get("answer"), len(opts))
            if not 3 <= len(opts) <= 5 or ans is None:
                continue
            item["options"], item["answer"] = opts, ans
        else:
            ans = clean(q.get("answer"))
            if not ans:
                continue
            item["answer"] = ans
            if t == "chart":
                chart = _norm_chart(q.get("chart"))
                if chart not in allowed:
                    continue  # 盘只能用记录里真实出现过的，模型编的盘可能根本排不出来
                item["chart"] = chart
        out.append(item)
    for i, item in enumerate(out, 1):
        item["id"] = f"q{i}"
    return out


async def make_questions(provider: Any, cards: list[dict], charts: list[str], recent_stems: list[str],
                         size: int, timeout: int) -> list[dict]:
    plan = type_plan(size, bool(charts))
    card_text = "\n".join(
        f"- {c['id']}：{c.get('topic', '')}\n  用户当时：{c.get('wrong', '')}\n  正确：{c.get('right', '')}"
        f"\n  依据：{c.get('basis', '')}" + (f"\n  出自：{c['chart']}" if c.get("chart") else "")
        for c in cards
    )
    prompt = (
        MAKE_TASK.format(size=size, **plan)
        + f"\n\n【易错点】\n{card_text}"
        + "\n\n【可用的盘】\n" + ("\n".join(f"- {c}" for c in charts) or "（没有，看盘题出 0 道，改成改错题）")
        + "\n\n【最近出过的题】\n" + ("\n".join(f"- {s[:80]}" for s in recent_stems) or "（没有）")
    )
    ids = {c["id"] for c in cards}
    best: list[dict] = []
    for _ in range(2):
        data = await ask_json(provider, prompt, timeout)
        qs = validate_questions(data.get("questions"), ids, charts)
        if len(qs) > len(best):
            best = qs
        if len(best) >= max(size // 2, 1):
            break
    if not best:
        raise QuizError("模型出的题都不合格，再点一次试试")
    return best


# ---------------- 批改 ----------------

GRADE_TASK = """请批改用户的主观题。按参考答案的要点判：意思对就算对，说法不同不扣分；只答对一部分算部分对；没答到点上或答反了算错。
comment 用一两句话说清楚对在哪、漏了什么或错在哪，直接说，不要客套。

只输出：{"results": [{"id": "q1", "verdict": "对", "comment": ""}]}，verdict 只能是 对、部分对、错 之一。"""


async def grade_subjective(provider: Any, items: list[dict], timeout: int) -> dict[str, dict]:
    """items：[{id, type, stem, chart, answer(参考), explanation, user}]，返回 {题号: {verdict, comment}}"""
    blocks = []
    for it in items:
        lines = [f"【{it['id']}，{TYPE_NAMES[it['type']]}】", f"题目：{it['stem']}"]
        if it.get("chart"):
            lines.append(f"盘：{it['chart']}")
        lines += [f"参考答案：{it['answer']}", f"解析：{it.get('explanation', '')}"]
        if it.get("points"):
            lines.append("这道题考的易错点：\n" + "\n".join(f"- {p}" for p in it["points"]))
        lines.append(f"用户的回答：{it['user']}")
        blocks.append("\n".join(lines))
    data = await ask_json(provider, GRADE_TASK + "\n\n" + "\n\n".join(blocks), timeout)
    out = {}
    for r in data.get("results") or []:
        if isinstance(r, dict) and r.get("id") and r.get("verdict") in VERDICTS:
            out[str(r["id"])] = {"verdict": r["verdict"], "comment": clean(r.get("comment"))}
    return out
