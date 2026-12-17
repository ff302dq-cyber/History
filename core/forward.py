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


async def nickname_of(api: Any) -> str:
    try:
        result = await api.call_action("get_login_info")
    except Exception:  # noqa: BLE001
        return ""
    data = _data(result)
    if isinstance(data, dict):
        return str(data.get("nickname") or "").strip()
    return ""


async def self_id_of(api: Any) -> str:
    try:
        result = await api.call_action("get_login_info")
    except Exception:  # noqa: BLE001
        return ""
    data = _data(result)
    return str(data.get("user_id") or "") if isinstance(data, dict) else ""


async def bot_nickname(event: Any) -> str:
    return await nickname_of(event.bot.api)


async def forward_to(api: Any, user_id: str, self_id: str, texts: list[str], node_name: str) -> None:
    """给某个 QQ 号发私聊合并转发。发送失败时抛出 RuntimeError，原因写在异常里"""
    import astrbot.api.message_components as Comp

    nodes = [Comp.Node(uin=str(self_id or "0"), name=node_name, content=[Comp.Plain(text=t)]) for t in texts]
    payload = await Comp.Nodes(nodes=nodes).to_dict()
    payload["user_id"] = str(user_id)
    try:
        result = await api.call_action("send_private_forward_msg", **payload)
    except (asyncio.TimeoutError, TimeoutError) as exc:
        raise RuntimeError(f"协议端响应超时：{exc}") from exc
    reason = _failed(result)
    if reason:
        raise RuntimeError(reason)


async def text_to(api: Any, user_id: str, text: str) -> None:
    await api.call_action(
        "send_private_msg",
        user_id=str(user_id),
        message=[{"type": "text", "data": {"text": text}}],
    )


async def send_forward(event: Any, texts: list[str], node_name: str) -> None:
    """发送失败时抛出 RuntimeError，原因写在异常里"""
    await forward_to(event.bot.api, str(event.get_sender_id()), str(event.get_self_id() or "0"), texts, node_name)


async def send_text(event: Any, text: str) -> None:
    await text_to(event.bot.api, str(event.get_sender_id()), text)
