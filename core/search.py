"""网页搜索：优先用插件里填的 Tavily key；没填就复用 AstrBot 自带网页搜索的配置。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import aiohttp

from astrbot.api import logger

TOOL_NAME = "web_search"
TOOL_DESC = "联网搜索网页，返回相关网页的标题、链接和摘要。"
TOOL_PARAMS = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "搜索关键词"},
    },
    "required": ["query"],
}

# AstrBot 配置里的 websearch_provider 对应的自带工具类
_BUILTIN_TOOL_CLASS = {
    "tavily": ("TavilyWebSearchTool", "websearch_tavily_key"),
    "bocha": ("BochaWebSearchTool", "websearch_bocha_key"),
    "brave": ("BraveWebSearchTool", "websearch_brave_key"),
    "firecrawl": ("FirecrawlWebSearchTool", "websearch_firecrawl_key"),
    "baidu_ai_search": ("BaiduWebSearchTool", "websearch_baidu_app_builder_key"),
    "exa": ("ExaWebSearchTool", "websearch_exa_key"),
}

_SNIPPET_LIMIT = 1500


class SearchUnavailable(Exception):
    pass


def build_toolset():
    """给模型的工具只有一个，参数只有搜索词。这里的 FunctionTool 只用来描述工具，执行在插件里做。"""
    from astrbot.core.agent.tool import FunctionTool, ToolSet

    tool = FunctionTool(name=TOOL_NAME, description=TOOL_DESC, parameters=TOOL_PARAMS)
    return ToolSet(tools=[tool])


class WebSearcher:
    def __init__(self, star_context: Any, tavily_key: str):
        self.star_context = star_context
        self.tavily_key = (tavily_key or "").strip()

    def source(self, event: Any) -> str:
        """当前能用的搜索来源；返回空字符串表示没有可用的搜索"""
        if self.tavily_key:
            return "tavily(plugin)"
        ps = self._astrbot_provider_settings(event)
        name = str(ps.get("websearch_provider", "") or "")
        entry = _BUILTIN_TOOL_CLASS.get(name)
        if not entry:
            return ""
        keys = ps.get(entry[1])
        return f"{name}(astrbot)" if keys else ""

    def _astrbot_provider_settings(self, event: Any) -> dict:
        try:
            cfg = self.star_context.get_config(umo=event.unified_msg_origin)
        except TypeError:
            cfg = self.star_context.get_config()
        except Exception:  # noqa: BLE001
            return {}
        return dict(cfg.get("provider_settings", {}) or {})

    async def search(self, event: Any, query: str) -> str:
        query = str(query or "").strip()
        if not query:
            return "搜索词为空。"
        if self.tavily_key:
            return await self._tavily(query)
        return await self._astrbot_builtin(event, query)

    async def _tavily(self, query: str) -> str:
        payload = {"query": query, "max_results": 6, "search_depth": "basic"}
        headers = {"Authorization": f"Bearer {self.tavily_key}", "Content-Type": "application/json"}
        timeout = aiohttp.ClientTimeout(total=60)
        async with aiohttp.ClientSession(trust_env=True, timeout=timeout) as session:
            async with session.post("https://api.tavily.com/search", json=payload, headers=headers) as resp:
                if resp.status != 200:
                    reason = (await resp.text())[:200]
                    raise RuntimeError(f"Tavily 搜索失败，HTTP {resp.status}：{reason}")
                data = await resp.json()
        results = [
            {
                "title": str(item.get("title") or ""),
                "url": str(item.get("url") or ""),
                "snippet": str(item.get("content") or "")[:_SNIPPET_LIMIT],
            }
            for item in data.get("results", []) or []
        ]
        if not results:
            return "没有搜到结果。"
        return json.dumps({"results": results}, ensure_ascii=False)

    async def _astrbot_builtin(self, event: Any, query: str) -> str:
        ps = self._astrbot_provider_settings(event)
        name = str(ps.get("websearch_provider", "") or "")
        entry = _BUILTIN_TOOL_CLASS.get(name)
        if not entry or not ps.get(entry[1]):
            raise SearchUnavailable("插件没填 Tavily key，AstrBot 自带的网页搜索也没配好 key")
        from astrbot.core.tools import web_search_tools

        tool_cls = getattr(web_search_tools, entry[0], None)
        if tool_cls is None:
            raise SearchUnavailable(f"当前 AstrBot 版本里找不到 {entry[0]}")
        tool = tool_cls()
        # 自带工具只从 context.context.event 和 context.context.context.get_config 读配置，这里照样子垫一层
        wrapper = SimpleNamespace(context=SimpleNamespace(event=event, context=self.star_context))
        result = await tool.call(wrapper, query=query)
        text = result if isinstance(result, str) else str(result)
        logger.debug(f"[kp] AstrBot 自带搜索({name}) 返回 {len(text)} 字")
        return text
