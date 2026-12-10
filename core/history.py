"""kp 专线自己的对话历史：每个 QQ 号一个 JSON 文件，放在插件数据目录里。

不碰 AstrBot 的会话记录，也不经过任何记忆插件。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path


class HistoryStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, uid: str) -> Path:
        safe = re.sub(r"[^0-9A-Za-z_-]", "_", str(uid)) or "unknown"
        return self.root / f"{safe}.json"

    def load(self, uid: str) -> list[dict]:
        path = self._path(uid)
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        turns = data.get("turns", []) if isinstance(data, dict) else []
        return [
            t for t in turns
            if isinstance(t, dict) and isinstance(t.get("user"), str) and isinstance(t.get("assistant"), str)
        ]

    def _save(self, uid: str, turns: list[dict]) -> None:
        path = self._path(uid)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"turns": turns}, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)

    def append(self, uid: str, user_text: str, answer: str, keep_rounds: int) -> None:
        turns = self.load(uid)
        turns.append({"user": user_text, "assistant": answer, "time": int(time.time())})
        keep = max(int(keep_rounds), 0)
        turns = turns[-keep:] if keep else []
        self._save(uid, turns)

    def clear(self, uid: str) -> None:
        path = self._path(uid)
        try:
            path.unlink()
        except FileNotFoundError:
            pass

    @staticmethod
    def to_contexts(turns: list[dict], rounds: int) -> list[dict]:
        """转成 OpenAI 格式的上下文，AstrBot 各家提供商都会自己再转换"""
        rounds = max(int(rounds), 0)
        if not rounds:
            return []
        out: list[dict] = []
        for t in turns[-rounds:]:
            out.append({"role": "user", "content": t["user"]})
            out.append({"role": "assistant", "content": t["assistant"]})
        return out
