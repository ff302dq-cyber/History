"""直接调协议端接口发私聊合并转发和纯文本。

不走 AstrBot 的回复流程，所以发送后钩子（after_message_sent）不会被触发，记忆插件和计费插件都看不到。
"""

from __future__ import annotations

import asyncio
from typing import Any


def _data(result: Any) -> Any:
    if isinstance(result, dict) and "data" in result and ("retcode" in result or "status" in result):
        return result.get("data")
    return result


def _failed(result: Any) -> str:
    if not isinstance(result, dict):
        return ""
    retcode = result.get("retcode")
    status = str(result.get("status", "")).lower()
    if retcode not in (None, 0, "0") or status in {"failed", "error"}:
        return str(result.get("wording") or result.get("message") or result)[:200]
    return ""


async def bot_nickname(event: Any) -> str:
    try:
        result = await event.bot.api.call_action("get_login_info")
    except Exception:  # noqa: BLE001
        return ""
    data = _data(result)
    if isinstance(data, dict):
        return str(data.get("nickname") or "").strip()
    return ""


async def send_forward(event: Any, texts: list[str], node_name: str) -> None:
    """发送失败时抛出 RuntimeError，原因写在异常里"""
    import astrbot.api.message_components as Comp

    bot_id = str(event.get_self_id() or "0")
    nodes = [Comp.Node(uin=bot_id, name=node_name, content=[Comp.Plain(text=t)]) for t in texts]
    payload = await Comp.Nodes(nodes=nodes).to_dict()
    payload["user_id"] = str(event.get_sender_id())
    try:
        result = await event.bot.api.call_action("send_private_forward_msg", **payload)
    except (asyncio.TimeoutError, TimeoutError) as exc:
        raise RuntimeError(f"协议端响应超时：{exc}") from exc
    reason = _failed(result)
    if reason:
        raise RuntimeError(reason)


async def send_text(event: Any, text: str) -> None:
    await event.bot.api.call_action(
        "send_private_msg",
        user_id=str(event.get_sender_id()),
        message=[{"type": "text", "data": {"text": text}}],
    )
