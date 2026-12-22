"""kp 错题本的数据，全部放在插件数据目录的 study/ 下。

- log.jsonl：学习记录。kp 的每一问每一答都追加一行，不受 kpclear 和历史轮数影响，只给出题用。
- cards.json：易错点卡片。
- sets/<编号>.json：一套套的题。
- notebook.json：错题本。点过“问小乙”的题连同小乙的讲解存在这里。
- summaries.json：kp 总结。每次总结一份，按盘记着看法、看错的地方、命主真实反馈。
- charts.json：盘号登记。每张看过的盘一个编号，第一次出现时发号，“kp 编号 更新”靠它找盘。
- state.json：整理到学习记录第几条、编号计数、旧历史是否已导入。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .quizchart import normalize_chart

CHART_RE = re.compile(r"- 四柱：(\S{2} \S{2} \S{2} \S{2})（(乾造|坤造)）")
CHART_MARK = "\n\n【这张盘】"


def split_recorded_question(text: str) -> tuple[str, str]:
    """kp 历史里带盘的那一问存的是“问题 + 这张盘 + 事实包”，拆成（问题原文, “四柱 乾坤造”）"""
    m = CHART_RE.search(text or "")
    chart = f"{m.group(1)} {m.group(2)}" if m else ""
    question = (text or "").split(CHART_MARK, 1)[0].strip()
    return question, chart


def _write_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


class StudyStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.sets_dir = self.root / "sets"
        self.sets_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.root / "log.jsonl"
        self.cards_path = self.root / "cards.json"
        self.state_path = self.root / "state.json"
        self.notebook_path = self.root / "notebook.json"
        self.summaries_path = self.root / "summaries.json"
        self.book = ChartBook(self.root / "charts.json")

    # ---------- 状态 ----------
    def state(self) -> dict:
        data = _read_json(self.state_path, {})
        data = data if isinstance(data, dict) else {}
        data.setdefault("cursor", 0)
        data.setdefault("imported", False)
        data.setdefault("next_card", 1)
        data.setdefault("next_set", 1)
        data.setdefault("summary_cursor", 0)  # 总结到学习记录第几条，和出题的 cursor 各管各的
        data.setdefault("next_summary", 1)
        return data

    def save_state(self, data: dict) -> None:
        _write_json(self.state_path, data)

    # ---------- 学习记录 ----------
    def add_log(self, uid: str, question: str, chart: str, answer: str, ts: int | None = None) -> None:
        row = {"t": int(ts or time.time()), "uid": str(uid), "q": question, "chart": chart, "a": answer}
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def log_entries(self) -> list[dict]:
        if not self.log_path.exists():
            return []
        rows = []
        for line in self.log_path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("q"), str) and isinstance(row.get("a"), str):
                rows.append(row)
        return rows

    def import_history(self, history_dir: Path) -> int:
        """第一次启用时，把 kp 历史里现存的对话导进学习记录（只做一次）"""
        st = self.state()
        if st["imported"]:
            return 0
        rows = []
        for path in sorted(Path(history_dir).glob("*.json")):
            data = _read_json(path, {})
            for t in (data.get("turns", []) if isinstance(data, dict) else []):
                if isinstance(t, dict) and isinstance(t.get("user"), str) and isinstance(t.get("assistant"), str):
                    q, chart = split_recorded_question(t["user"])
                    rows.append((int(t.get("time") or 0), path.stem, q, chart, t["assistant"]))
        rows.sort(key=lambda r: r[0])
        # 导入的放在最前面，已经记下的新记录接在后面
        existing = self.log_path.read_text(encoding="utf-8") if self.log_path.exists() else ""
        with self.log_path.open("w", encoding="utf-8") as f:
            for ts, uid, q, chart, a in rows:
                f.write(json.dumps({"t": ts, "uid": uid, "q": q, "chart": chart, "a": a}, ensure_ascii=False) + "\n")
            f.write(existing)
        st["imported"] = True
        self.save_state(st)
        return len(rows)

    # ---------- 易错点 ----------
    def cards(self) -> list[dict]:
        data = _read_json(self.cards_path, [])
        return [c for c in data if isinstance(c, dict) and c.get("id")] if isinstance(data, list) else []

    def save_cards(self, cards: list[dict]) -> None:
        _write_json(self.cards_path, cards)

    def delete_card(self, cid: str) -> bool:
        cards = self.cards()
        left = [c for c in cards if c.get("id") != cid]
        if len(left) == len(cards):
            return False
        self.save_cards(left)
        return True

    # ---------- 套题 ----------
    def _set_path(self, sid: int) -> Path:
        return self.sets_dir / f"{int(sid):05d}.json"

    def save_set(self, data: dict) -> None:
        _write_json(self._set_path(data["id"]), data)

    def get_set(self, sid: int) -> dict | None:
        path = self._set_path(sid)
        if not path.exists():
            return None
        data = _read_json(path, None)
        return data if isinstance(data, dict) else None

    def all_sets(self) -> list[dict]:
        out = []
        for path in sorted(self.sets_dir.glob("*.json")):
            data = _read_json(path, None)
            if isinstance(data, dict) and "id" in data:
                out.append(data)
        return out

    # ---------- 错题本 ----------
    @staticmethod
    def note_key(sid: int, qid: str) -> str:
        return f"{int(sid)}-{qid}"

    def notebook(self) -> list[dict]:
        data = _read_json(self.notebook_path, [])
        return [n for n in data if isinstance(n, dict) and n.get("key")] if isinstance(data, list) else []

    def note_keys(self) -> set[str]:
        return {n["key"] for n in self.notebook()}

    def add_note(self, entry: dict) -> None:
        notes = [n for n in self.notebook() if n.get("key") != entry["key"]]
        notes.append(entry)
        _write_json(self.notebook_path, notes)

    # ---------- 总结 ----------
    def summaries(self) -> list[dict]:
        data = _read_json(self.summaries_path, [])
        return [x for x in data if isinstance(x, dict) and "id" in x] if isinstance(data, list) else []

    def add_summary(self, summary: dict) -> None:
        items = [x for x in self.summaries() if x.get("id") != summary["id"]]
        items.append(summary)
        _write_json(self.summaries_path, items)


def chart_key(chart: str) -> str:
    """同一张盘的统一写法：“四柱 乾造/坤造”，月干时干按五虎遁五鼠遁规整"""
    return normalize_chart(chart) or " ".join(str(chart or "").split())


class ChartBook:
    """盘号登记：每张盘一个编号，从 1 开始，发出去就不变"""

    def __init__(self, path: Path):
        self.path = path

    def _load(self) -> dict:
        data = _read_json(self.path, {})
        data = data if isinstance(data, dict) else {}
        data.setdefault("next", 1)
        data.setdefault("items", [])
        return data

    def number(self, chart: str, ts: int | None = None) -> tuple[int, bool]:
        """返回（编号, 是不是这次新发的号）。盘写不出来返回 (0, False)"""
        key = chart_key(chart)
        if not key:
            return 0, False
        data = self._load()
        for it in data["items"]:
            if it.get("chart") == key:
                return int(it["no"]), False
        no = int(data["next"])
        data["items"].append({"no": no, "chart": key, "t": int(ts or time.time())})
        data["next"] = no + 1
        _write_json(self.path, data)
        return no, True

    def find_no(self, chart: str) -> int:
        key = chart_key(chart)
        return next((int(it["no"]) for it in self._load()["items"] if it.get("chart") == key), 0)

    def chart_of(self, no: int) -> str:
        return next((it["chart"] for it in self._load()["items"] if int(it.get("no", 0)) == int(no)), "")


def backfill_numbers(store: StudyStore) -> int:
    """以前聊过、总结过的盘按第一次出现的时间补上编号（已经有号的不动）"""
    seen = []
    for e in store.log_entries():
        if e.get("chart"):
            seen.append((int(e.get("t") or 0), e["chart"]))
    for sm in store.summaries():
        for c in sm.get("charts", []):
            if c.get("chart"):
                seen.append((int(c.get("first_t") or sm.get("created", 0)), c["chart"]))
    n = 0
    for t, chart in sorted(seen, key=lambda x: x[0]):
        n += store.book.number(chart, t)[1]
    return n
