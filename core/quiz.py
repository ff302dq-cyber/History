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

from .quizchart import chart_pack, normalize_chart
from .render import _fix_chars

COACH_SYSTEM = (
    "你是用户学盲派八字看盘的陪练教练，只用盲派的方法看盘：宾主体用、做功、功神废神、合冲刑穿墓、虚实、取象、应期。"
    "不混用别的流派，格局、用神、喜忌、身强身弱、调候、扶抑这一套一概不用，也不要提起或评价别的流派。"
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


def type_plan(size: int) -> dict[str, int]:
    judge = max(1, round(size * 0.3))
    choice = max(1, round(size * 0.3))
    chart = max(1, round(size * 0.2))
    fix = max(size - judge - choice - chart, 1)
    return {"judge": judge, "choice": choice, "fix": fix, "chart": chart}


MAKE_TASK = """请根据下面这些易错点，给用户出一套盲派看盘练习题，专门考这些容易错的地方。

【题量】一共 {size} 道：判断题 {judge} 道（其中答案为“对”的 {judge_true} 道）、选择题 {choice} 道、改错题 {fix} 道、看盘题 {chart} 道。

【每道题都配一张具体的盘】
- chart 写四柱加乾造或坤造，比如“辛巳 庚寅 戊申 壬子 坤造”。
- 盘可以从【看过的盘】里原样拿，可以改动其中一两柱，也可以自己编一张正好能考到这个易错点的盘。月干按五虎遁、时干按五鼠遁排对。
- 尽量一道题一张盘，同一张盘最多用两次。
- 题里说到的组合、十神、干支，盘上必须真的有。

【题干要中性，不能替用户看盘】
- 题干只写客观信息：这张盘、问哪方面（性格、事业、财、婚姻、六亲、某步运、某个流年）、要判断或回答什么。
- 不要在题干里分析这张盘：不写满盘、压倒性、极微、无根、有力无力、成局、做功好坏、某十神旺不旺这类描述，也不要罗列对答案有利或不利的条件。这些要用户自己从盘上看出来。
- 判断题：给一条针对这张盘的具体断语，只说结论（比如“这个人适合自己开店做生意”“这步运婚姻有变动”），不附理由，不附限定条件。对的断语和错的断语在语气、长度、肯定程度上看不出差别；不要用“只要……就……”“即便……也……”“一定”“必然”这类一看就是陷阱的说法。
- 选择题：问一个具体问题，给 4 个针对这张盘的说法，长短和语气相近，正确项不要比别的更长更细，不要出“以上都对”“以上都不对”。干扰项最好用用户当时的错误想法。options 只写内容，不写字母；answer 填正确项的序号，从 0 开始。
- 改错题：给一段针对这张盘的两三句断语，里面藏一到两处错。错处要和正常断语一样自然，不要靠别扭的措辞暴露；answer 写错在哪、应该怎么说。
- 看盘题：问这张盘上一个具体的判断（某组作用怎么读、某件事怎么取象、某步运或某个流年应什么事），answer 写参考答案的要点。

【其他】
- 每道题都扣住某个易错点，cards 填它考的易错点编号。换着角度考，别把易错点原句改几个字就当题。
- 每道题都写 explanation：结合这张盘说为什么，点出容易错在哪。explanation 里提到选项时直接说内容，不要用 A、B、C、D 指代（选项顺序会打乱）。
- 不要和【最近出过的题】【这套已经出好的题】重复。

只输出：{{"questions": [{{"type": "judge", "chart": "", "stem": "", "answer": true, "explanation": "", "cards": ["c1"]}}, {{"type": "choice", "chart": "", "stem": "", "options": ["", "", "", ""], "answer": 0, "explanation": "", "cards": []}}, {{"type": "fix", "chart": "", "stem": "", "answer": "", "explanation": "", "cards": []}}, {{"type": "chart", "chart": "", "stem": "", "answer": "", "explanation": "", "cards": []}}]}}"""


REVIEW_TASK = """下面是一道给用户练盲派看盘的题，后面附着这张盘的事实包（十神、藏干、旬空、大运流年、交运时间都是代码算好的，以它为准）。请审这道题，查出问题就直接改好：
1. 题里提到的干支、十神、组合、大运流年，盘上是不是真的有，和事实包对不对得上。
2. 按盲派的看法，参考答案对不对；判断题的对错、选择题的正确项，是不是唯一站得住的那个。答案不对就改答案或改题。
3. 题干是不是中性：有没有替用户分析盘（满盘、压倒性、极微、无根、有力无力、成局、做功好坏、旺不旺这类描述，或者罗列一堆有利不利的条件），有没有“只要……就……”“即便……也……”“一定”这类一看就知道答案的说法。有就删掉或改写，只留客观信息和要判断的内容。选择题的正确项如果比别的明显更长更细，把选项改得长短相近。
4. 有没有用到别的流派的东西（格局、用神、喜忌、身强身弱、调候、扶抑），有就改成盲派的说法，不要提起别的流派。
5. explanation 要结合这张盘讲清楚，提到选项时直接说内容，不要用字母指代。

盘不许换。题改好以后站得住就 keep（没改）或 fix（改了）；题本身立不住（盘上没有题里说的东西又改不过来，或者这个考点在这张盘上考不了）就 drop。

只输出：{"action": "keep", "problems": "查出的问题，没有就空着", "question": {"type": "", "chart": "", "stem": "", "options": [], "answer": null, "explanation": "", "cards": []}}
action 只能是 keep、fix、drop；question 写改好后的完整题目，字段和原题一样，判断题不要 options。"""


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


def _clean_question(q: Any, card_ids: set[str]) -> dict | None:
    """校验一道题的字段，盘只规整写法，排不排得出来另外查"""
    if not isinstance(q, dict) or q.get("type") not in TYPES:
        return None
    t = q["type"]
    item = {
        "type": t,
        "chart": normalize_chart(q.get("chart")),
        "stem": clean(q.get("stem")),
        "explanation": clean(q.get("explanation")),
        "cards": [c for c in (q.get("cards") or []) if isinstance(c, str) and c in card_ids],
    }
    if not item["stem"] or not item["chart"]:
        return None
    if t == "judge":
        ans = _as_bool(q.get("answer"))
        if ans is None:
            return None
        item["answer"] = ans
    elif t == "choice":
        opts = [clean(o) for o in (q.get("options") or []) if clean(o)]
        ans = _as_index(q.get("answer"), len(opts))
        if not 3 <= len(opts) <= 5 or ans is None:
            return None
        item["options"], item["answer"] = opts, ans
    else:
        ans = clean(q.get("answer"))
        if not ans:
            return None
        item["answer"] = ans
    return item


def validate_questions(raw: Any, card_ids: set[str]) -> list[dict]:
    out = [q for q in (_clean_question(x, card_ids) for x in (raw if isinstance(raw, list) else [])) if q]
    for i, item in enumerate(out, 1):
        item["id"] = f"q{i}"
    return out


def _shuffle_options(q: dict) -> None:
    """选择题选项顺序打乱，正确项落在哪个位置不带任何暗示"""
    order = list(range(len(q["options"])))
    random.shuffle(order)
    q["options"] = [q["options"][i] for i in order]
    q["answer"] = order.index(q["answer"])


def _question_text(q: dict) -> str:
    lines = [f"题型：{TYPE_NAMES[q['type']]}（{q['type']}）", f"盘：{q['chart']}", f"题干：{q['stem']}"]
    if q["type"] == "choice":
        lines += [f"选项 {i}：{o}" for i, o in enumerate(q["options"])]
        lines.append(f"正确选项序号：{q['answer']}")
    elif q["type"] == "judge":
        lines.append(f"答案：{'对（true）' if q['answer'] else '错（false）'}")
    else:
        lines.append(f"参考答案：{q['answer']}")
    lines += [f"解析：{q.get('explanation', '')}", f"考的易错点编号：{'、'.join(q.get('cards', [])) or '无'}"]
    return "\n".join(lines)


async def review_question(provider: Any, q: dict, facts: str, card_ids: set[str], timeout: int) -> dict | None:
    """审一道题：对答案、去掉题干里的倾向、去掉别的流派的东西。返回审过的题，立不住返回 None"""
    prompt = f"{REVIEW_TASK}\n\n【这道题】\n{_question_text(q)}\n\n{facts}"
    data = None
    for _ in range(2):
        try:
            data = await ask_json(provider, prompt, timeout)
            break
        except QuizError:
            continue
    if data is None:
        return q  # 审不成就用原题，总比整题丢掉强
    action = str(data.get("action", "")).strip().lower()
    if action == "drop":
        return None
    if action == "fix" and isinstance(data.get("question"), dict):
        fixed = {**data["question"], "type": q["type"], "chart": q["chart"]}
        if not fixed.get("cards"):
            fixed["cards"] = q.get("cards", [])
        got = _clean_question(fixed, card_ids)
        if got:
            return got
    return q


def _split_true(n: int) -> int:
    return n // 2 if n % 2 == 0 else random.choice((n // 2, n // 2 + 1))


async def make_questions(provider: Any, cards: list[dict], charts: list[str], recent_stems: list[str],
                         size: int, timeout: int, step: Any = None) -> list[dict]:
    """出题 -> 每张盘真排一遍 -> 每道题单独审一遍 -> 不够再补出，最多出三轮"""
    say = step or (lambda _t: None)
    plan = type_plan(size)
    card_text = "\n".join(
        f"- {c['id']}：{c.get('topic', '')}\n  用户当时：{c.get('wrong', '')}\n  正确：{c.get('right', '')}"
        f"\n  依据：{c.get('basis', '')}" + (f"\n  出自：{c['chart']}" if c.get("chart") else "")
        for c in cards
    )
    ids = {c["id"] for c in cards}
    packs: dict[str, dict | None] = {}
    accepted: dict[str, list[dict]] = {t: [] for t in TYPES}
    sem = asyncio.Semaphore(4)

    for rnd in range(1, 4):
        need = {t: plan[t] - len(accepted[t]) for t in TYPES}
        if all(n <= 0 for n in need.values()):
            break
        # 多出几道，审题时丢掉一些也够数
        ask = {t: (n + max(1, n // 3) if n > 0 else 0) for t, n in need.items()}
        done_stems = [q["stem"] for qs in accepted.values() for q in qs]
        prompt = (
            MAKE_TASK.format(size=sum(ask.values()), judge_true=_split_true(ask["judge"]), **ask)
            + f"\n\n【易错点】\n{card_text}"
            + "\n\n【看过的盘】\n" + ("\n".join(f"- {c}" for c in charts) or "（还没有，盘都自己编）")
            + "\n\n【最近出过的题】\n" + ("\n".join(f"- {s[:80]}" for s in recent_stems) or "（没有）")
            + "\n\n【这套已经出好的题】\n" + ("\n".join(f"- {s[:80]}" for s in done_stems) or "（没有）")
        )
        say(f"正在出题（第 {rnd} 轮）")
        try:
            data = await ask_json(provider, prompt, timeout)
        except QuizError:
            if rnd == 3:
                break
            continue
        raw = validate_questions(data.get("questions"), ids)

        say(f"正在排盘核对（第 {rnd} 轮）")
        for q in raw:
            if q["chart"] not in packs:
                packs[q["chart"]] = await chart_pack(q["chart"])
        raw = [q for q in raw if packs.get(q["chart"])]

        done = 0

        async def one(q: dict) -> dict | None:
            nonlocal done
            async with sem:
                got = await review_question(provider, q, packs[q["chart"]]["facts"], ids, timeout)
            done += 1
            say(f"正在逐题审题（第 {rnd} 轮 {done} / {len(raw)}）")
            return got

        for q in await asyncio.gather(*(one(q) for q in raw)):
            seen = {x["stem"] for qs in accepted.values() for x in qs}
            if q and q["stem"] not in seen and len(accepted[q["type"]]) < plan[q["type"]]:
                accepted[q["type"]].append(q)

    out = [q for t in TYPES for q in accepted[t]]
    if not out:
        raise QuizError("模型出的题都没通过审题，再点一次试试")
    for i, q in enumerate(out, 1):
        q["id"] = f"q{i}"
        pack = packs[q["chart"]]
        q["facts"] = pack["facts"]
        q["chart_info"] = pack["info"]
        if q["type"] == "choice":
            _shuffle_options(q)
    return out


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
        if it.get("facts"):
            lines.append(f"这张盘的事实包：\n{it['facts']}")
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
