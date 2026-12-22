from __future__ import annotations

import asyncio
import re
import time
from types import SimpleNamespace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.api.web import error_response, json_response, request

from .core.charting import ChartError
from .core.facts import DEFAULT_FACT_PROMPT, chart_facts
from .core.forward import bot_nickname, forward_to, nickname_of, self_id_of, send_forward, send_text, text_to
from .core.history import HistoryStore
from .core.llm import KpError, run_chat
from .core.quiz import TYPE_NAMES
from .core.quizchart import chart_pack, normalize_chart
from .core.quiz_service import QuizService
from .core.render import to_nodes
from .core.search import WebSearcher
from .core.study import StudyStore, backfill_numbers

PLUGIN_NAME = "astrbot_plugin_kp"
VERSION = "2.10"
SHANGHAI = ZoneInfo("Asia/Shanghai")
# 比消息合并插件（200000）等所有已知插件都高，保证最先拿到 kp 消息
KP_PRIORITY = 1_000_000_000
KP_RE = re.compile(r"^\s*kp(.*)$", re.I | re.S)
WEEKDAYS = "一二三四五六日"
DEFAULT_QUXIANG_PROMPT = "取象要从盘里推出来，再落到现实里。\n- 职业分开想三件事：做的是哪个领域，用什么方式做（上班、合伙、开店、接单、做自媒体等），面对的是谁。三件事各自从盘里找依据，可以自由组合，比如同样是体育，可以在学校教，可以开馆，也可以做内容。\n- 不要默认盘主在单位上班。官杀不只是领导，印不只是编制，财不只是工资，落象时回到干支本身的五行物象去想。\n- 职业之外，感情、家庭、居所、身体、钱怎么来怎么去，也都可以取象，用户问到哪块就往哪块落。\n- 落到常见的、普通人对得上号的行业和做法上。冷门新奇的职业名，只有盘里证据很具体或者用户自己提到时才说；拿不准时说清领域和做事方式就够了，不要编具体岗位名。\n- 拿不准某个行业现在的真实情况（怎么赚钱、门槛高不高、在扩张还是收缩），可以联网搜一下再说。搜索只用来核实现状，别拿它去找稀奇职业。"
# kpclear（kp clear 也行，不分大小写）和 kp 清空 都是清掉 kp 的历史对话
CLEAR_WORDS = {"clear", "清空"}
# kpquiz（kp quiz 也行）和 kp 出题：整理易错点再出一套题，题在 AstrBot 后台的 kp 页面里做
QUIZ_WORDS = {"quiz", "出题"}
# kp 总结（kpsummary 也行）：把上次总结之后的看盘记录按盘总结，写在网页上，写好了小窗通知一句
SUMMARY_WORDS = {"总结", "summary"}
# kp 编号 更新 反馈内容（更新、反馈都行，要写在“kp 编号 问题”前面判断）：当成一轮对话回答，总结过的盘还在后台把反馈并进总结
UPDATE_RE = re.compile(r"^(\d{1,6})\s*(?:号盘?)?\s*(?:更新|反馈|update)(?:[\s:：,，]+|$)(.*)$", re.S | re.I)
# kp 编号 问题：直接问某张盘。“115号盘 …”一定当盘号；“115 …”只有这个号存在时才当盘号
ASK_NO_RE = re.compile(r"^(\d{1,6})\s*号盘?[\s:：,，]*(.*)$", re.S)
ASK_BARE_RE = re.compile(r"^(\d{1,6})(?:[\s:：,，]+(.*))?$", re.S)
# 以前不带编号的写法，现在提示带上编号
OLD_UPDATE_RE = re.compile(r"^(?:更新|反馈|update)(?:[\s:：,，]+|$)", re.I)
LETTERS = "ABCDE"
ASK_TASK = """【问小乙】这是我在 kp 错题本里做过的一道题，帮我把它讲透。
请讲清楚：这道题考的是什么；正确的思路一步一步怎么走，每一步落在盘里或规则里的哪一处；我的答案对在哪、错在哪（答对了也说说还能想得更深的地方）；以后遇到类似的情况怎么判断，容易和什么搞混。
按盲派的方法讲，不混用别的流派，也不要提起别的流派。
参考答案和出题时的解析是模型写的，如果你认为它们本身有错，直接指出来，按你认为对的讲。"""


class KpTrigger(filter.CustomFilter):
    """只有“私聊 + 白名单 + kp 开头”才放行。

    其他消息这个处理器根本不会被激活：不拦截、不唤醒、不改动任何东西，消息照原流程走。
    """

    plugin: "KpPlugin | None" = None

    def filter(self, event: AstrMessageEvent, cfg) -> bool:  # noqa: ARG002
        plugin = KpTrigger.plugin
        if plugin is None:
            return False
        try:
            return plugin.parse(event) is not None
        except Exception:  # noqa: BLE001
            return False


@register(
    PLUGIN_NAME,
    "菌菌",
    "私聊 kp 开头的消息交给单独模型的看盘问答助手，带盘时自动附事实包，可联网搜索，回复用合并转发",
    VERSION,
    "https://github.com/ff302dq-cyber/History",
)
class KpPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.history: HistoryStore | None = None
        self._locks: dict[str, asyncio.Lock] = {}
        self._nick_cache: dict[str, str] = {}
        self.study: StudyStore | None = None
        self.quiz: QuizService | None = None
        self._asking: dict[str, asyncio.Task] = {}
        KpTrigger.plugin = self
        self._register_web()

    async def initialize(self):
        try:
            data_dir = Path(StarTools.get_data_dir(PLUGIN_NAME))
        except Exception:  # noqa: BLE001
            from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

            data_dir = Path(get_astrbot_plugin_data_path()) / PLUGIN_NAME
        self.history = HistoryStore(data_dir / "history")
        self.study = StudyStore(data_dir / "study")
        try:
            n = self.study.import_history(data_dir / "history")
            if n:
                logger.info(f"[kp] 错题本：已把现有 kp 历史里的 {n} 轮对话导进学习记录")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[kp] 错题本：导入旧历史失败：{type(exc).__name__}: {exc}")
        try:
            n = backfill_numbers(self.study)
            if n:
                logger.info(f"[kp] 给以前看过的 {n} 张盘补上了编号")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[kp] 补盘号失败：{type(exc).__name__}: {exc}")
        self.quiz = QuizService(self.study, self._quiz_provider, self._int, self._notify_text)
        logger.info(f"[kp] 已加载，白名单 {len(self._whitelist())} 个，数据目录 {data_dir}")

    async def terminate(self):
        if KpTrigger.plugin is self:
            KpTrigger.plugin = None
        if self.quiz and self.quiz.busy() and self.quiz._task:
            self.quiz._task.cancel()
        for task in self._asking.values():
            task.cancel()

    # ---------- 配置 ----------
    def _whitelist(self) -> set[str]:
        raw = self.config.get("whitelist", ["2913391415"])
        if isinstance(raw, str):
            raw = re.split(r"[\s,，]+", raw)
        return {str(x).strip() for x in (raw or []) if str(x).strip()}

    def _int(self, key: str, default: int) -> int:
        try:
            return int(self.config.get(key, default))
        except (TypeError, ValueError):
            return default

    # ---------- 触发 ----------
    def parse(self, event: AstrMessageEvent) -> str | None:
        """命中时返回 kp 后面的内容（可能为空字符串），没命中返回 None"""
        if event.get_group_id() or not event.is_private_chat():
            return None
        if str(event.get_sender_id()) not in self._whitelist():
            return None
        m = KP_RE.match(str(event.message_str or ""))
        return m.group(1).strip() if m else None

    @filter.custom_filter(KpTrigger, False, priority=KP_PRIORITY)
    async def on_kp(self, event: AstrMessageEvent):
        """kp 专线：私聊白名单里 kp 开头的消息"""
        # 先把事件停住：原人设、默认 LLM 流程、合并/计费/记忆插件和发送后钩子都不会再碰这条消息
        event.stop_event()
        event.should_call_llm(True)  # 这个接口传 True 才是“禁止默认 LLM 请求”

        question = self.parse(event)
        if question is None:
            return
        uid = str(event.get_sender_id())
        self._remember_target(event)

        if question.lower() in CLEAR_WORDS:
            self.history.clear(uid)
            await self._say(event, "kp 对话历史已清空。")
            return

        if question.lower() in QUIZ_WORDS:
            await self._start_quiz(event)
            return

        if question.lower() in SUMMARY_WORDS:
            await self._start_summary(event)
            return

        if OLD_UPDATE_RE.match(question):
            await self._say(event, "kp 更新现在要带盘的编号：kp 115 更新 反馈内容。编号在看盘回复的开头，网页“总结”里也有。")
            return

        lock = self._locks.setdefault(uid, asyncio.Lock())
        async with lock:
            m = UPDATE_RE.match(question)
            if m:
                await self._feedback_turn(event, uid, int(m.group(1)), m.group(2).strip())
                return
            if await self._ask_by_no(event, uid, question):
                return
            await self._answer(event, uid, question)

    async def _ask_by_no(self, event: AstrMessageEvent, uid: str, question: str) -> bool:
        """kp 编号 问题：把那张盘带上再问。不是这种写法返回 False，照普通提问走"""
        explicit = ASK_NO_RE.match(question)
        m = explicit or ASK_BARE_RE.match(question)
        if not m or self.study is None:
            return False
        no, ask = int(m.group(1)), (m.group(2) or "").strip()
        chart = self.study.book.chart_of(no)
        if not chart:
            if explicit:
                await self._say(event, f"kp 没有 {no} 号盘。编号在看盘回复的开头，网页“总结”里也有。")
                return True
            return False  # 比如“kp 2028 年运势”，没有这个号就当普通问题
        if not ask:
            await self._say(event, f"kp {no} 后面跟上要问的内容。")
            return True
        await self._answer(event, uid, f"问的是 {no} 号盘：{chart}\n{ask}", lead=f"这是 {no} 号盘（{chart}）。")
        return True

    async def _feedback_turn(self, event: AstrMessageEvent, uid: str, no: int, content: str) -> None:
        """kp 编号 更新：命主反馈当成一轮对话回答，能接着追问；总结过的盘同时在后台更新总结"""
        chart = self.study.book.chart_of(no) if self.study else ""
        if not chart:
            await self._say(event, f"kp 没有 {no} 号盘。编号在看盘回复的开头，网页“总结”里也有。")
            return
        if not content:
            await self._say(event, f"kp {no} 更新 后面要跟上命主的反馈内容。")
            return
        status = self.quiz.start_update(no, content) if self.quiz else ""
        status = status or f"{no} 号盘还没总结过，这条反馈下次“kp 总结”会写进去。"
        question = f"这是 {no} 号盘的命主真实反馈。\n这张盘：{chart}\n反馈：{content}"
        await self._answer(event, uid, question, lead=f"收到 {no} 号盘的反馈。{status}")

    async def _start_quiz(self, event: AstrMessageEvent) -> None:
        if self.quiz is None:
            await self._say(event, "kp 错题本还没准备好，稍后再试。")
            return

        reason = self.quiz.start_generate()
        if reason:
            await self._say(event, f"kp 出题：{reason}")
        else:
            await self._say(event, "开始出题了：先整理新的易错点，再出一套题，大概一两分钟，出好了告诉你。")

    async def _start_summary(self, event: AstrMessageEvent) -> None:
        if self.quiz is None:
            await self._say(event, "kp 总结还没准备好，稍后再试。")
            return
        reason, info = self.quiz.start_summary()
        if reason:
            await self._say(event, f"kp 总结：{reason}")
            return
        what = f"{info['charts']} 张盘" + ("，还有没带盘的问答" if info.get("other") else "")
        await self._say(event, f"开始总结：上次总结之后有 {info['count']} 条看盘记录，涉及 {what}。写好了放到网页的“总结”里，再在小窗通知你。")

    # ---------- 回答 ----------
    async def _answer(self, event: AstrMessageEvent, uid: str, question: str, lead: str = "") -> None:
        try:
            image_urls = await self._collect_images(event)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[kp] 读取图片失败：{type(exc).__name__}: {exc}")
            await self._say(event, f"kp 出错了：图片没读出来（{type(exc).__name__}）")
            return
        if not question and not image_urls:
            await self._say(event, "kp 后面跟上要问的内容。")
            return

        facts = None
        if question and bool(self.config.get("facts_enabled", True)):
            school = str(self.config.get("facts_school", "盲派") or "盲派")
            school = school if school in ("盲派", "子平") else "盲派"
            now = datetime.now(SHANGHAI)
            try:
                fact_prompt = str(self.config.get("fact_prompt", DEFAULT_FACT_PROMPT) or "")
                facts = await chart_facts(question, school, now.year, now.month, fact_prompt)
            except ChartError as exc:
                await self._say(event, f"kp 没排出这张盘：{exc}")
                return
            except Exception as exc:  # noqa: BLE001
                logger.error(f"[kp] 事实包计算失败：{type(exc).__name__}: {exc}", exc_info=True)
                await self._say(event, f"kp 出错了：事实包没算出来（{type(exc).__name__}）")
                return
        # 每张盘一个编号：新盘发新号，回复开头告诉用户
        no, new = 0, False
        if facts and facts.chart and self.study is not None:
            try:
                no, new = self.study.book.number(facts.chart)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[kp] 盘号没记上：{type(exc).__name__}: {exc}")
        if not lead and no:
            lead = f"当前这个盘的编号是 {no}。" if new else f"这张盘之前看过，编号是 {no}。"
        # 事实包附在这一问后面，连同问题一起记进历史，后面追问时模型还看得到
        full_question = f"{question}\n\n{facts.block}" if facts else question
        if no:
            full_question += f"\n（这张盘在用户这里编号 {no} 号）"

        pid = str(self.config.get("provider_id", "") or "").strip()
        provider = self.context.get_provider_by_id(pid) if pid else None
        if provider is None or not hasattr(provider, "text_chat"):
            await self._say(event, "kp 出错了：插件配置里还没选 kp 专用模型，或者选的模型不存在。")
            return

        searcher = None
        if bool(self.config.get("search_enabled", True)):
            searcher = WebSearcher(self.context, str(self.config.get("tavily_key", "") or ""))
            if not searcher.source(event):
                logger.warning("[kp] 联网搜索已开启，但插件没填 Tavily key，AstrBot 自带网页搜索也没配 key，本次不提供搜索")
                searcher = None

        rounds = self._int("history_rounds", 20)
        contexts = HistoryStore.to_contexts(self.history.load(uid), rounds)
        timeout = max(self._int("timeout", 300), 10)
        try:
            answer = await asyncio.wait_for(
                run_chat(
                    provider=provider,
                    event=event,
                    system_prompt=self._system_prompt(),
                    contexts=contexts,
                    question=full_question,
                    image_urls=image_urls,
                    searcher=searcher,
                    max_tool_rounds=self._int("max_tool_rounds", 5),
                ),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            await self._say(event, f"kp 超时了：{timeout} 秒内没等到回答。")
            return
        except KpError as exc:
            await self._say(event, f"kp 出错了：{exc}")
            return
        except Exception as exc:  # noqa: BLE001
            logger.error(f"[kp] 模型调用失败：{type(exc).__name__}: {exc}", exc_info=True)
            await self._say(event, f"kp 出错了：{type(exc).__name__}: {str(exc)[:200]}")
            return

        record = full_question
        if image_urls:
            record = f"{full_question}\n[图片 {len(image_urls)} 张]".strip()
        self.history.append(uid, record, answer, rounds)
        if self.study is not None:
            try:
                q = f"{question}\n[图片 {len(image_urls)} 张]".strip() if image_urls else question
                self.study.add_log(uid, q, facts.chart if facts else "", answer)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[kp] 学习记录没写进去：{type(exc).__name__}: {exc}")

        nodes = to_nodes(answer, self._int("node_max_chars", 3000))
        if nodes and facts and facts.zi_note:
            nodes.insert(0, "提醒：" + facts.zi_note)
        if nodes and lead:
            nodes[0] = f"{lead}\n\n{nodes[0]}"
        if not nodes:
            await self._say(event, "kp 出错了：模型的回答整理后是空的。")
            return
        name = await self._node_name(event)
        try:
            await send_forward(event, nodes, name)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"[kp] 合并转发发送失败：{type(exc).__name__}: {exc}")
            await self._say(event, f"kp 出错了：回答已生成，但合并转发没发出去（{str(exc)[:150]}）")

    def _system_prompt(self) -> str:
        prompt = str(self.config.get("system_prompt", "") or "").strip()
        quxiang = str(self.config.get("quxiang_prompt", DEFAULT_QUXIANG_PROMPT) or "").strip()
        if quxiang:
            prompt = f"{prompt}\n\n【取象】\n{quxiang}" if prompt else f"【取象】\n{quxiang}"
        if not bool(self.config.get("append_date", True)):
            return prompt
        now = datetime.now(SHANGHAI)
        line = f"当前日期：{now.year}年{now.month}月{now.day}日 星期{WEEKDAYS[now.weekday()]}（北京时间）"
        return f"{prompt}\n\n{line}" if prompt else line

    async def _collect_images(self, event: AstrMessageEvent) -> list[str]:
        """消息里的图片，加上引用消息里的图片"""
        import astrbot.api.message_components as Comp

        images = []
        for comp in event.get_messages():
            if isinstance(comp, Comp.Image):
                images.append(comp)
            elif isinstance(comp, Comp.Reply) and getattr(comp, "chain", None):
                images.extend(c for c in comp.chain if isinstance(c, Comp.Image))
        paths = []
        for img in images:
            paths.append(await img.convert_to_file_path())
        return paths

    async def _node_name(self, event: AstrMessageEvent) -> str:
        name = str(self.config.get("node_name", "") or "").strip()
        if name:
            return name
        self_id = str(event.get_self_id() or "")
        if self_id not in self._nick_cache or not self._nick_cache[self_id]:
            self._nick_cache[self_id] = await bot_nickname(event)
        return self._nick_cache[self_id] or self_id or "kp"

    # ---------- QQ 小窗通知（错题本的出题、批改、问小乙都从这里发） ----------
    def _remember_target(self, event: AstrMessageEvent) -> None:
        """记下最近一次用 kp 的是谁、走的哪个 QQ 机器人，网页上的操作就往这里发通知"""
        if self.study is None:
            return
        try:
            target = {"platform": str(event.get_platform_id() or ""), "uid": str(event.get_sender_id()),
                      "self_id": str(event.get_self_id() or "")}
            st = self.study.state()
            if st.get("notify") != target:
                st["notify"] = target
                self.study.save_state(st)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[kp] 没记下通知对象：{type(exc).__name__}: {exc}")

    async def _qq_target(self) -> tuple:
        """返回（协议端接口, 发给谁, 机器人 QQ 号），找不到时抛 RuntimeError"""
        saved = (self.study.state().get("notify") if self.study else None) or {}
        platform = self.context.get_platform_inst(saved["platform"]) if saved.get("platform") else None
        if platform is None:
            for inst in getattr(self.context.platform_manager, "platform_insts", []):
                if getattr(inst.meta(), "name", "") == "aiocqhttp":
                    platform = inst
                    break
        if platform is None or not hasattr(platform, "get_client"):
            raise RuntimeError("找不到 QQ 机器人（aiocqhttp）")
        api = platform.get_client().api
        uid = saved.get("uid") or next(iter(self._whitelist_list()), "")
        if not uid:
            raise RuntimeError("不知道该发给谁：白名单是空的")
        self_id = saved.get("self_id") or await self_id_of(api)
        return api, uid, self_id

    def _whitelist_list(self) -> list[str]:
        raw = self.config.get("whitelist", ["2913391415"])
        if isinstance(raw, str):
            raw = re.split(r"[\s,，]+", raw)
        return [str(x).strip() for x in (raw or []) if str(x).strip()]

    async def _notify_text(self, text: str) -> None:
        api, uid, _ = await self._qq_target()
        await text_to(api, uid, text)

    async def _notify_forward(self, texts: list[str]) -> None:
        api, uid, self_id = await self._qq_target()
        name = str(self.config.get("node_name", "") or "").strip()
        if not name:
            if not self._nick_cache.get(self_id):
                self._nick_cache[self_id] = await nickname_of(api)
            name = self._nick_cache[self_id] or self_id or "kp"
        await forward_to(api, uid, self_id, texts, name)

    # ---------- 问小乙：讲一道题，讲解发 QQ 小窗，这道题进错题本 ----------
    def start_ask(self, sid: int, qid: str) -> tuple[str, str]:
        """返回（状态, 给页面看的话）。状态：started / exists / pending / error"""
        s = self.study.get_set(sid) if self.study else None
        if not s:
            return "error", "没有这套题"
        if s.get("status") != "done":
            return "error", "交卷批改完才能问小乙"
        idx = next((i for i, q in enumerate(s["questions"]) if q["id"] == qid), None)
        if idx is None:
            return "error", "没有这道题"
        key = self.study.note_key(sid, qid)
        if key in self.study.note_keys():
            return "exists", "这道题已经进入错题本啦"
        if key in self._asking and not self._asking[key].done():
            return "pending", "小乙正在讲这道题，讲好了发到 QQ 小窗"
        task = asyncio.create_task(self._ask(s, idx))
        self._asking[key] = task
        task.add_done_callback(lambda _t, k=key: self._asking.pop(k, None))
        return "started", "已经去问小乙了，讲解会发到 QQ 小窗"

    async def _ask(self, s: dict, idx: int) -> None:
        q = s["questions"][idx]
        r = (s.get("results") or {}).get(q["id"]) or {}
        mine = self._fmt_answer(q, (s.get("answers") or {}).get(q["id"]))
        title = f"第 {s['id']} 套（{self._fmt_day(s.get('created'))}）第 {idx + 1} 题，{TYPE_NAMES.get(q['type'], q['type'])}"
        try:
            text, recap = await self._ask_model(q, r, mine)
            nodes = to_nodes(text, self._int("node_max_chars", 3000))
            if not nodes:
                raise KpError("模型的讲解整理后是空的")
            cards = {c["id"]: c for c in self.study.cards()}
            self.study.add_note({
                "key": self.study.note_key(s["id"], q["id"]), "set_id": s["id"], "qid": q["id"], "no": idx + 1,
                "set_created": s.get("created", 0), "type": q["type"], "stem": q.get("stem", ""),
                "chart": q.get("chart", ""), "chart_info": q.get("chart_info") or {},
                "options": q.get("options", []), "answer": q.get("answer"),
                "explanation": q.get("explanation", ""), "user_answer": (s.get("answers") or {}).get(q["id"]),
                "verdict": r.get("verdict", ""), "comment": r.get("comment", ""),
                "card_topics": [cards[c].get("topic", "") for c in q.get("cards", []) if c in cards],
                "xiaoyi": nodes, "created": int(time.time()),
            })
        except Exception as exc:  # noqa: BLE001
            logger.error(f"[kp] 问小乙失败：{type(exc).__name__}: {exc}", exc_info=not isinstance(exc, KpError))
            reason = "模型超时了" if isinstance(exc, asyncio.TimeoutError) else str(exc)[:150]
            await self._safe_notify(f"kp 错题本：问小乙没成功（{title}）。{reason}\n可以在页面上再点一次。")
            return
        head = f"kp 错题本｜{title}\n\n{recap}"
        try:
            await self._notify_forward([head] + nodes)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"[kp] 问小乙的讲解没发出去：{type(exc).__name__}: {exc}")
            await self._safe_notify(f"kp 错题本：{title}的讲解已经存进错题本，但合并转发没发出去（{str(exc)[:100]}），去页面的错题本里看。")

    async def _safe_notify(self, text: str) -> None:
        try:
            await self._notify_text(text)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[kp] 通知没发出去：{type(exc).__name__}: {exc}")

    async def _ask_model(self, q: dict, r: dict, mine: str) -> tuple[str, str]:
        """返回（小乙的讲解, 发在最前面的题目回顾）"""
        recap = [f"题目：{q.get('stem', '')}"]
        if q.get("chart"):
            recap.append(f"盘：{q['chart']}")
        if q["type"] == "choice":
            recap += [f"{LETTERS[i]}. {o}" for i, o in enumerate(q.get("options", []))]
        recap += [f"你的答案：{mine or '没作答'}", f"参考答案：{self._fmt_answer(q, q.get('answer'))}"]
        verdict = r.get("verdict", "")
        recap.append(f"批改：{verdict}" + (f"，{r['comment']}" if r.get("comment") and r.get("comment") != "没作答" else ""))
        recap_text = "\n".join(recap)

        cards = {c["id"]: c for c in self.study.cards()}
        points = [cards[c] for c in q.get("cards", []) if c in cards]
        prompt = ASK_TASK + "\n\n" + recap_text.replace("你的答案：", "我的答案：", 1)
        if q.get("explanation"):
            prompt += f"\n出题时的解析：{q['explanation']}"
        if points:
            prompt += "\n\n这道题考的易错点（从我以前看盘的对话里整理的）：\n" + "\n".join(
                f"- {c.get('topic', '')}：我当时说“{c.get('wrong', '')}”，正确的是“{c.get('right', '')}”" for c in points)

        # 这道题的盘出题时已经排过，事实包存在题里；老题没存的现排一次（错题本一律按盲派）
        facts_block = q.get("facts") or ""
        if not facts_block and q.get("chart"):
            pack = await chart_pack(normalize_chart(q["chart"]))
            facts_block = pack["facts"] if pack else ""
        if facts_block:
            prompt += f"\n\n{facts_block}"

        pid = str(self.config.get("provider_id", "") or "").strip()
        provider = self.context.get_provider_by_id(pid) if pid else None
        if provider is None or not hasattr(provider, "text_chat"):
            raise KpError("插件配置里还没选 kp 专用模型")
        saved = self.study.state().get("notify") or {}
        fake_event = SimpleNamespace(unified_msg_origin=f"{saved.get('platform') or 'aiocqhttp'}:FriendMessage:{saved.get('uid', '')}")
        searcher = None
        if bool(self.config.get("search_enabled", True)):
            searcher = WebSearcher(self.context, str(self.config.get("tavily_key", "") or ""))
            try:
                if not searcher.source(fake_event):
                    searcher = None
            except Exception:  # noqa: BLE001
                searcher = None
        text = await asyncio.wait_for(
            run_chat(provider=provider, event=fake_event, system_prompt=self._system_prompt(), contexts=[],
                     question=prompt, image_urls=[], searcher=searcher,
                     max_tool_rounds=self._int("max_tool_rounds", 5)),
            timeout=max(self._int("timeout", 300), 10),
        )
        return text, recap_text

    @staticmethod
    def _fmt_answer(q: dict, v) -> str:
        if q["type"] == "judge":
            return ("对" if v else "错") if isinstance(v, bool) else ""
        if q["type"] == "choice":
            opts = q.get("options", [])
            return f"{LETTERS[v]}. {opts[v]}" if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < len(opts) else ""
        return str(v or "")

    @staticmethod
    def _fmt_day(ts) -> str:
        if not ts:
            return "日期不详"
        d = datetime.fromtimestamp(int(ts), SHANGHAI)
        return f"{d.month}月{d.day}日"

    def _quiz_provider(self):
        pid = str(self.config.get("quiz_provider_id", "") or "").strip()
        pid = pid or str(self.config.get("provider_id", "") or "").strip()
        return self.context.get_provider_by_id(pid) if pid else None

    # ---------- 错题本网页接口（页面在 pages/quiz，挂在 AstrBot 后台里） ----------
    def _register_web(self) -> None:
        base = f"/{PLUGIN_NAME}/quiz"
        routes = [
            ("/overview", self.web_overview, ["GET"], "kp 错题本：概览"),
            ("/generate", self.web_generate, ["POST"], "kp 错题本：出一套新题"),
            ("/job", self.web_job, ["GET"], "kp 错题本：后台任务进度"),
            ("/sets/<sid>", self.web_set, ["GET"], "kp 错题本：一套题"),
            ("/sets/<sid>/submit", self.web_submit, ["POST"], "kp 错题本：交卷"),
            ("/sets/<sid>/regrade", self.web_regrade, ["POST"], "kp 错题本：重新批改"),
            ("/cards", self.web_cards, ["GET"], "kp 错题本：易错点"),
            ("/cards/<cid>/delete", self.web_card_delete, ["POST"], "kp 错题本：删掉一条易错点"),
            ("/sets/<sid>/ask/<qid>", self.web_ask, ["POST"], "kp 错题本：问小乙"),
            ("/notebook", self.web_notebook, ["GET"], "kp 错题本：错题本"),
            ("/summaries", self.web_summaries, ["GET"], "kp 错题本：总结过的盘"),
            ("/summarize", self.web_summarize, ["POST"], "kp 错题本：总结新的看盘记录"),
        ]
        try:
            for path, handler, methods, desc in routes:
                self.context.register_web_api(base + path, handler, methods, desc)
        except Exception as exc:  # noqa: BLE001 - 老版本 AstrBot 没有这个接口时，kp 照常用，只是没有错题本页面
            logger.warning(f"[kp] 错题本网页接口注册失败，kpquiz 出的题在网页上看不到：{type(exc).__name__}: {exc}")

    @staticmethod
    def _sid(sid: str) -> int | None:
        return int(sid) if str(sid).isdigit() else None

    async def web_overview(self):
        if self.quiz is None:
            return error_response("插件还没初始化好", status_code=503)
        return json_response(self.quiz.overview())

    async def web_generate(self):
        if self.quiz is None:
            return error_response("插件还没初始化好", status_code=503)
        reason = self.quiz.start_generate()
        return error_response(reason, status_code=409) if reason else json_response({"job": self.quiz.job})

    async def web_job(self):
        if self.quiz is None:
            return error_response("插件还没初始化好", status_code=503)
        return json_response(self.quiz.job)

    async def web_set(self, sid: str):
        n = self._sid(sid)
        data = self.quiz.public_set(n) if (self.quiz and n is not None) else None
        return json_response(data) if data else error_response("没有这套题", status_code=404)

    async def web_submit(self, sid: str):
        n = self._sid(sid)
        if self.quiz is None or n is None:
            return error_response("没有这套题", status_code=404)
        payload = await request.json(default={})
        reason = self.quiz.submit(n, payload.get("answers") if isinstance(payload, dict) else {})
        return error_response(reason, status_code=409) if reason else json_response({"job": self.quiz.job})

    async def web_regrade(self, sid: str):
        n = self._sid(sid)
        if self.quiz is None or n is None:
            return error_response("没有这套题", status_code=404)
        reason = self.quiz.regrade(n)
        return error_response(reason, status_code=409) if reason else json_response({"job": self.quiz.job})

    async def web_cards(self):
        if self.quiz is None:
            return error_response("插件还没初始化好", status_code=503)
        cards = sorted(self.study.cards(), key=lambda c: (-(int(c.get("quiz_wrong", 0)) + int(c.get("seen", 1))),
                                                           -int(c.get("last_seen", 0))))
        return json_response({"cards": cards})

    async def web_ask(self, sid: str, qid: str):
        n = self._sid(sid)
        if self.study is None or n is None:
            return error_response("没有这套题", status_code=404)
        status, message = self.start_ask(n, str(qid))
        if status == "error":
            return error_response(message, status_code=409)
        return json_response({"state": status, "message": message})

    async def web_notebook(self):
        if self.study is None:
            return error_response("插件还没初始化好", status_code=503)
        notes = sorted(self.study.notebook(), key=lambda x: -int(x.get("created", 0)))
        return json_response({"notes": notes})

    async def web_summaries(self):
        if self.quiz is None:
            return error_response("插件还没初始化好", status_code=503)
        return json_response(self.quiz.summary_board())

    async def web_summarize(self):
        if self.quiz is None:
            return error_response("插件还没初始化好", status_code=503)
        reason, info = self.quiz.start_summary()
        return error_response(reason, status_code=409) if reason else json_response({"job": self.quiz.job, **info})

    async def web_card_delete(self, cid: str):
        if self.study is None or not self.study.delete_card(str(cid)):
            return error_response("没有这条易错点", status_code=404)
        return json_response({"deleted": cid})

    async def _say(self, event: AstrMessageEvent, text: str) -> None:
        try:
            await send_text(event, text)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"[kp] 私聊消息发送失败：{type(exc).__name__}: {exc}")
