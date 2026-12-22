"""kp 错题本的调度：出题和批改都放在后台任务里跑，网页轮询进度（网页每个请求最多等 60 秒）。

同一时间只跑一个任务，免得连点几下出好几套、或者一边出题一边批改抢模型。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable

from astrbot.api import logger

from .quiz import (
    QuizError,
    extract_batches,
    extract_cards,
    grade_subjective,
    make_questions,
    merge_cards,
    pick_cards,
)
from .study import StudyStore
from .quizchart import normalize_chart
from .summary import (build_groups, new_summary, pillars_key, raw_update, summarize_all, summary_notice,
                      update_chart, update_notice)

Notify = Callable[[str], Awaitable[None]]
GRADE_PARALLEL = 4  # 主观题同时批几道


class QuizService:
    def __init__(self, store: StudyStore, get_provider: Callable[[], Any], get_int: Callable[[str, int], int],
                 notify: Notify | None = None):
        self.store = store
        self._get_provider = get_provider
        self._get_int = get_int
        self._notify_fn = notify
        self.job: dict = {"running": False, "kind": "", "step": "", "error": "", "set_id": None}
        self._task: asyncio.Task | None = None
        self._bg: set[asyncio.Task] = set()
        self._update_lock = asyncio.Lock()  # kp 更新一条一条排队做，不跟出题批改抢

    # ---------- 任务 ----------
    def busy(self) -> bool:
        return bool(self._task and not self._task.done())

    def _start(self, kind: str, coro_fn: Callable[[], Awaitable[None]]) -> None:
        self.job = {"running": True, "kind": kind, "step": "准备中", "error": "", "set_id": None,
                    "started": int(time.time())}

        async def runner():
            try:
                await coro_fn()
            except QuizError as exc:
                self.job["error"] = str(exc)
            except Exception as exc:  # noqa: BLE001
                logger.error(f"[kp] 错题本任务失败：{type(exc).__name__}: {exc}", exc_info=True)
                self.job["error"] = f"{type(exc).__name__}: {str(exc)[:150]}"
            finally:
                self.job["running"] = False
                self.job["finished"] = int(time.time())

        self._task = asyncio.create_task(runner())

    async def _notify(self, text: str) -> None:
        """所有通知都走 QQ 小窗，发不出去只记日志"""
        if not self._notify_fn:
            return
        try:
            await self._notify_fn(text)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[kp] 错题本通知没发出去：{type(exc).__name__}: {exc}")

    def _step(self, text: str) -> None:
        self.job["step"] = text

    def _provider(self):
        provider = self._get_provider()
        if provider is None or not hasattr(provider, "text_chat"):
            raise QuizError("插件配置里还没选出题模型，kp 专用模型也没选")
        return provider

    def _timeout(self) -> int:
        return max(self._get_int("quiz_timeout", 300), 30)

    # ---------- 出题 ----------
    def start_generate(self) -> str:
        """返回空字符串表示已开工，否则返回不能开工的原因。出好或出错都发 QQ 小窗"""
        if self.busy():
            return "上一个任务还在跑，等它跑完再来"

        async def work():
            try:
                sid = await self._generate()
            except Exception as exc:
                await self._notify(f"kp 错题本：这次没出成题。{exc}")
                raise
            s = self.store.get_set(sid) or {}
            await self._notify(f"kp 错题本：第 {sid} 套题出好了，共 {len(s.get('questions', []))} 道，去 AstrBot 后台的 kp 错题本页面做题。")

        self._start("generate", work)
        return ""

    async def _generate(self) -> int:
        provider = self._provider()
        timeout = self._timeout()
        size = min(max(self._get_int("quiz_size", 10), 4), 30)
        now = int(time.time())
        st = self.store.state()
        entries = self.store.log_entries()
        cards = self.store.cards()

        new = [(i, e) for i, e in enumerate(entries) if i >= st["cursor"]]
        batches = extract_batches(new)
        for bi, batch in enumerate(batches, 1):
            self._step(f"正在整理易错点（第 {bi} 批，共 {len(batches)} 批）")
            found = await extract_cards(provider, batch, cards, timeout)
            merge_cards(cards, found, st, now)
            st["cursor"] = batch[-1][0] + 1
            self.store.save_cards(cards)
            self.store.save_state(st)
        if not cards:
            raise QuizError("还没整理出易错点。多用 kp 看几张盘，看盘时说说自己的判断，被纠正过的地方才会变成错题。")

        self._step("正在出题")
        picked = pick_cards(cards, min(len(cards), max(3, (size + 1) // 2)), now)
        charts: list[str] = []
        for c in picked + [{"chart": e.get("chart", "")} for e in reversed(entries[-40:])]:
            ch = str(c.get("chart") or "").strip()
            if ch and ch not in charts:
                charts.append(ch)
        charts = charts[:8]
        ids = {c["id"] for c in picked}
        recent = []
        for s in self.store.all_sets()[-5:]:
            recent += [q["stem"] for q in s.get("questions", []) if ids & set(q.get("cards", []))]
        questions = await make_questions(provider, picked, charts, recent[-30:], size, timeout, self._step)

        sid = st["next_set"]
        st["next_set"] = sid + 1
        self.store.save_state(st)
        self.store.save_set({
            "id": sid, "created": now, "status": "new", "questions": questions,
            "answers": {}, "results": {}, "score": None, "total": len(questions),
        })
        self.job["set_id"] = sid
        self._step("出好了")
        return sid

    # ---------- 交卷和批改 ----------
    def submit(self, sid: int, answers: dict) -> str:
        """返回空字符串表示收下了，否则返回原因"""
        s = self.store.get_set(sid)
        if not s:
            return "没有这套题"
        if s.get("status") != "new":
            return "这套题已经交过卷了"
        if self.busy():
            return "后台还有任务在跑（可能在出题），等它跑完再交卷"
        answers = answers if isinstance(answers, dict) else {}
        clean_answers, results, pending = {}, {}, []
        for q in s["questions"]:
            v = answers.get(q["id"])
            if q["type"] == "judge":
                v = v if isinstance(v, bool) else None
                results[q["id"]] = {"verdict": "对" if v is not None and v == q["answer"] else "错",
                                    "comment": "" if v is not None else "没作答"}
            elif q["type"] == "choice":
                v = v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < len(q["options"]) else None
                results[q["id"]] = {"verdict": "对" if v is not None and v == q["answer"] else "错",
                                    "comment": "" if v is not None else "没作答"}
            else:
                v = str(v or "").strip()[:3000]
                if v:
                    pending.append({**q, "user": v})
                else:
                    results[q["id"]] = {"verdict": "错", "comment": "没作答"}
            clean_answers[q["id"]] = v
        s["answers"], s["results"], s["submitted_at"] = clean_answers, results, int(time.time())
        if not pending:
            self._finish(s)
            t = asyncio.create_task(self._notify(self._report(s)))
            self._bg.add(t)
            t.add_done_callback(self._bg.discard)
            return ""
        pending = self._with_points(pending)
        s["status"] = "grading"
        self.store.save_set(s)

        async def work():
            self.job["set_id"] = sid
            graded, error = await self._grade_all(pending, "正在批改")
            cur = self.store.get_set(sid) or s
            for it in pending:
                cur["results"][it["id"]] = graded.get(it["id"]) or {"verdict": "未批改", "comment": "模型没给出批改，可以点重新批改"}
            self._finish(cur)
            self._step("批改好了")
            await self._notify(self._report(cur, error))

        self._start("grade", work)
        return ""

    def regrade(self, sid: int) -> str:
        """把没批改成的主观题再批一次"""
        s = self.store.get_set(sid)
        if not s or s.get("status") != "done":
            return "这套题还不能重新批改"
        if self.busy():
            return "后台还有任务在跑，等它跑完再来"
        todo = [q for q in s["questions"] if (s["results"].get(q["id"]) or {}).get("verdict") == "未批改"]
        if not todo:
            return "这套题没有需要重新批改的"
        pending = self._with_points([{**q, "user": s["answers"].get(q["id"], "")} for q in todo])

        async def work():
            self.job["set_id"] = sid
            graded, error = await self._grade_all(pending, "正在重新批改")
            cur = self.store.get_set(sid) or s
            newly = [it for it in pending if it["id"] in graded]
            for it in newly:
                cur["results"][it["id"]] = graded[it["id"]]
            self._score(cur)
            self._update_cards(cur, newly)
            self.store.save_set(cur)
            self._step("批改好了")
            await self._notify(self._report(cur, error, again=True))

        self._start("grade", work)
        return ""

    def _with_points(self, items: list[dict]) -> list[dict]:
        """给批改的模型带上这道题考的易错点，判得更准"""
        cards = {c["id"]: c for c in self.store.cards()}
        for it in items:
            it["points"] = [
                f"{c.get('topic', '')}：{c.get('right', '')}" + (f"（依据：{c['basis']}）" if c.get("basis") else "")
                for c in (cards.get(cid) for cid in it.get("cards", [])) if c
            ]
        return items

    async def _grade_all(self, pending: list[dict], label: str) -> tuple[dict, str]:
        """每道主观题单独调一次模型，几道一起跑；没批成的再单独补批一轮。全部批完才返回"""
        try:
            provider = self._provider()
        except QuizError as exc:
            return {}, str(exc)
        timeout = self._timeout()
        sem = asyncio.Semaphore(GRADE_PARALLEL)
        graded: dict[str, dict] = {}
        errors: list[str] = []
        done = 0

        async def one(it: dict) -> None:
            nonlocal done
            async with sem:
                try:
                    got = await grade_subjective(provider, [it], timeout)
                except Exception as exc:  # noqa: BLE001
                    errors.append(str(exc)[:120])
                    got = {}
                if it["id"] in got:
                    graded[it["id"]] = got[it["id"]]
                done += 1
                self._step(f"{label}（{done} / {len(pending)}）")

        await asyncio.gather(*(one(it) for it in pending))
        left = [it for it in pending if it["id"] not in graded]
        if left:
            done = 0
            label = "没批成的再批一次"
            pending = left
            await asyncio.gather(*(one(it) for it in left))
        failed = [it for it in left if it["id"] not in graded]
        error = f"有 {len(failed)} 道没批成：{errors[-1] if errors else '模型没按格式回答'}" if failed else ""
        if error:
            self.job["error"] = error
        return graded, error

    @staticmethod
    def _report(s: dict, error: str = "", again: bool = False) -> str:
        counts = {"对": 0, "部分对": 0, "错": 0, "未批改": 0}
        for q in s["questions"]:
            v = (s["results"].get(q["id"]) or {}).get("verdict", "未批改")
            counts[v if v in counts else "未批改"] += 1
        score = s.get("score") or 0
        score = int(score) if float(score).is_integer() else round(score, 1)
        parts = [f"对 {counts['对']} 道", f"部分对 {counts['部分对']} 道", f"错 {counts['错']} 道"]
        if counts["未批改"]:
            parts.append(f"没批成 {counts['未批改']} 道，可以在页面上点重新批改")
        head = f"kp 错题本：第 {s['id']} 套{'重新' if again else ''}批改好了，{score} / {len(s['questions'])} 分。"
        tail = "\n去 AstrBot 后台的 kp 错题本页面看每道题的批改，想细问哪道就点那道题的“问小乙”。"
        return head + "\n" + "，".join(parts) + "。" + (f"\n{error}" if error else "") + tail

    @staticmethod
    def _score(s: dict) -> None:
        points = {"对": 1.0, "部分对": 0.5}
        s["score"] = sum(points.get((s["results"].get(q["id"]) or {}).get("verdict"), 0.0) for q in s["questions"])

    def _update_cards(self, s: dict, questions: list[dict]) -> None:
        cards = self.store.cards()
        by_id = {c["id"]: c for c in cards}
        now = int(time.time())
        for q in questions:
            verdict = (s["results"].get(q["id"]) or {}).get("verdict")
            if verdict not in ("对", "部分对", "错"):
                continue
            for cid in q.get("cards", []):
                c = by_id.get(cid)
                if not c:
                    continue
                key = "quiz_right" if verdict == "对" else "quiz_wrong"
                c[key] = int(c.get(key, 0)) + 1
                c["last_quizzed"] = now
        self.store.save_cards(cards)

    def _finish(self, s: dict) -> None:
        self._score(s)
        s["status"] = "done"
        self._update_cards(s, s["questions"])
        self.store.save_set(s)

    # ---------- kp 总结 ----------
    def summary_pending(self) -> int:
        return max(len(self.store.log_entries()) - int(self.store.state().get("summary_cursor", 0)), 0)

    def start_summary(self) -> tuple[str, dict]:
        """返回（不能开工的原因, 这次要总结多少条、几张盘）。原因为空表示已开工"""
        if self.busy():
            return "后台还有任务在跑（出题、批改或者上一次总结），等它跑完再总结", {}
        entries = self.store.log_entries()
        start = int(self.store.state().get("summary_cursor", 0))
        end = len(entries)
        if start >= end:
            return "上次总结之后还没有新的看盘记录", {}
        groups = build_groups(entries, start)
        info = {"count": end - start, "charts": len([c for c in groups if c]), "other": "" in groups}

        async def work():
            try:
                provider = self._provider()
                charts = await summarize_all(provider, entries, start, self._timeout(), self._step)
            except Exception as exc:
                await self._notify(f"kp 总结没成功：{exc}\n记录都还在，下次总结会从同一个地方接着来。")
                raise
            st = self.store.state()
            sid = int(st.get("next_summary", 1))
            summary = new_summary(sid, charts, entries, start, end)
            self.store.add_summary(summary)
            st["next_summary"] = sid + 1
            st["summary_cursor"] = end  # 下次从这里往后总结，不和这次重合
            self.store.save_state(st)
            self.job["summary_id"] = sid
            self._step("总结好了")
            await self._notify(summary_notice(summary))

        self._start("summary", work)
        return "", info

    def _summarized_charts(self) -> list[tuple[str, str]]:
        """总结过的盘（四柱, 完整盘），最近总结的在前"""
        out, seen = [], set()
        for s in sorted(self.store.summaries(), key=lambda x: -int(x.get("created", 0))):
            for c in s.get("charts", []):
                key = pillars_key(c.get("chart", ""))
                if key and key not in seen:
                    seen.add(key)
                    out.append((key, c["chart"]))
        return out

    def start_update(self, uid: str, text: str) -> str:
        """kp 更新：给总结过的盘补命主反馈。返回给用户的回复"""
        text = text.strip()
        if not text:
            return "kp 更新：后面要跟上新的反馈，比如“kp 更新 辛巳 庚寅 戊申 壬子 命主说2025年换了工作”。"
        done = self._summarized_charts()
        key = pillars_key(text)
        if not key:
            if len(done) != 1:
                return "kp 更新：没看出是哪张盘，带上四柱再发一次，比如“kp 更新 辛巳 庚寅 戊申 壬子 命主说2025年换了工作”。"
            key = done[0][0]
        chart = next((c for k, c in done if k == key), "")
        if not chart:
            # 这张盘还没总结过：记进学习记录，下次 kp 总结会带上
            raw = normalize_chart(text) or key
            self.store.add_log(uid, f"命主真实反馈（kp 更新记下的）：{text}", raw, "记下了，下次总结时并进这张盘。")
            return f"kp 更新：{raw} 还没总结过，这条反馈先记下了，下次“kp 总结”会把它写进这张盘。"

        async def work():
            async with self._update_lock:
                items = self._chart_items(chart)
                try:
                    up = await update_chart(self._provider(), chart, items, text, self._timeout())
                except Exception as exc:  # noqa: BLE001
                    logger.error(f"[kp] 更新总结失败：{type(exc).__name__}: {exc}")
                    up = raw_update(text)
                self._save_update(chart, up)  # 存之前重新读一遍，中间别的任务写过也不会被盖掉
                await self._notify(update_notice(chart, up))

        task = asyncio.create_task(work())
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)
        queued = "，前面还有更新在做，排队中" if self._update_lock.locked() else ""
        return f"kp 更新：收到，正在把这条反馈并进 {chart} 的总结{queued}，好了小窗通知你。"

    def _chart_items(self, chart: str) -> list[dict]:
        key = pillars_key(chart)
        return [c for s in sorted(self.store.summaries(), key=lambda x: int(x.get("created", 0)))
                for c in s.get("charts", []) if pillars_key(c.get("chart", "")) == key]

    def _save_update(self, chart: str, up: dict) -> None:
        key = pillars_key(chart)
        for s in sorted(self.store.summaries(), key=lambda x: -int(x.get("created", 0))):
            for c in s.get("charts", []):
                if pillars_key(c.get("chart", "")) == key:
                    c.setdefault("updates", []).append(up)
                    self.store.add_summary(s)
                    return

    def summary_board(self) -> dict:
        """网页用：所有总结过的盘，同一张盘的几次总结合在一起，最近聊过的在前"""
        by: dict[str, dict] = {}
        for s in self.store.summaries():
            for c in s.get("charts", []):
                key = c.get("chart") or ""
                g = by.setdefault(key, {"chart": key, "info": {}, "items": [], "last_t": 0})
                if c.get("info"):
                    g["info"] = c["info"]
                item = {k: v for k, v in c.items() if k != "info"}
                item["summary_id"], item["summary_created"] = s["id"], s.get("created", 0)
                g["items"].append(item)
                g["last_t"] = max([g["last_t"], int(c.get("last_t") or s.get("created", 0))]
                                  + [int(u.get("t", 0)) for u in c.get("updates", [])])
        for g in by.values():
            g["items"].sort(key=lambda x: -int(x.get("summary_created", 0)))
        charts = sorted((g for k, g in by.items() if k), key=lambda g: -g["last_t"])
        return {"charts": charts, "other": by.get(""), "pending": self.summary_pending(),
                "count": len(self.store.summaries())}

    # ---------- 给网页的数据 ----------
    def _rescue_stuck(self) -> None:
        """批改中途 AstrBot 重启的话，那套题会一直停在批改中：没任务在跑时把它收尾，没批的标成未批改"""
        if self.busy():
            return
        for s in self.store.all_sets():
            if s.get("status") != "grading":
                continue
            s.setdefault("results", {})
            for q in s.get("questions", []):
                if q["id"] not in s["results"]:
                    s["results"][q["id"]] = {"verdict": "未批改", "comment": "批改被打断了，可以点重新批改"}
            self._finish(s)

    def overview(self) -> dict:
        self._rescue_stuck()
        st = self.store.state()
        log_n = len(self.store.log_entries())
        sets = [{
            "id": s["id"], "created": s.get("created", 0), "status": s.get("status", "new"),
            "total": len(s.get("questions", [])), "score": s.get("score"),
        } for s in reversed(self.store.all_sets())]
        return {"cards": len(self.store.cards()), "records": log_n, "pending": max(log_n - st["cursor"], 0),
                "notes": len(self.store.notebook()), "summary_pending": max(log_n - int(st.get("summary_cursor", 0)), 0),
                "sets": sets, "job": self.job}

    def public_set(self, sid: int) -> dict | None:
        self._rescue_stuck()
        s = self.store.get_set(sid)
        if not s:
            return None
        if s.get("status") == "new":  # 没交卷前不给答案和解析
            hidden = []
            for q in s["questions"]:
                hidden.append({k: v for k, v in q.items() if k not in ("answer", "explanation", "facts")})
            return {**s, "questions": hidden, "answers": {}, "results": {}}
        cards = {c["id"]: c.get("topic", "") for c in self.store.cards()}
        notes = self.store.note_keys()
        for q in s["questions"]:
            q.pop("facts", None)  # 事实包只给模型看
            q["card_topics"] = [cards[c] for c in q.get("cards", []) if c in cards]
            q["in_notebook"] = self.store.note_key(sid, q["id"]) in notes
        return s

