"""把模型的回答切成合并转发节点。

只做三件事：按模型自己写的标题切节；去掉 QQ 不渲染的 markdown 符号；某一节太长时按段落再拆。
"""

from __future__ import annotations

import re

# 直角引号统一换成中文双引号，间隔号去掉（这些字符只用转义写，源码里不出现原字）
_QUOTE_MAP = str.maketrans({
    "\u300c": "\u201c",
    "\u300d": "\u201d",
    "\u300e": "\u201c",
    "\u300f": "\u201d",
})
_DOTS = "\u00b7\u30fb\uff65\u2027"
_LEADING_DOT_RE = re.compile(rf"^(\s*)[{_DOTS}]\s*", re.M)
_INNER_DOT_RE = re.compile(rf"\s*[{_DOTS}]\s*")

_ATX_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_BOLD_LINE_RE = re.compile(r"^\s*(?:\*\*|__)(.+?)(?:\*\*|__)\s*[:：]?\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_HR_RE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_BULLET_RE = re.compile(r"^(\s*)[*+]\s+")
_QUOTE_LINE_RE = re.compile(r"^\s*>\s?")


def _fix_chars(text: str) -> str:
    text = text.translate(_QUOTE_MAP)
    text = _LEADING_DOT_RE.sub(r"\1- ", text)
    text = _INNER_DOT_RE.sub(" ", text)
    return text


def _clean_inline(s: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)[^)]*\)", lambda m: m.group(1) or m.group(2), s)

    def _link(m: re.Match) -> str:
        label, url = m.group(1).strip(), m.group(2).strip()
        if not label or label == url:
            return url
        return f"{label}（{url}）"

    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)[^)]*\)", _link, s)
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"__(.+?)__", r"\1", s)
    s = re.sub(r"~~(.+?)~~", r"\1", s)
    s = re.sub(r"(?<![A-Za-z0-9*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![A-Za-z0-9*])", r"\1", s)
    s = re.sub(r"`([^`\n]+)`", r"\1", s)
    s = s.replace("**", "")
    return s


def _clean_line(line: str) -> str | None:
    """清理一行；返回 None 表示这一行整行去掉"""
    if _FENCE_RE.match(line) or (_TABLE_SEP_RE.match(line) and "|" in line):
        return None
    if _HR_RE.match(line):
        return ""
    m = _ATX_RE.match(line)
    if m:
        return _clean_inline(m.group(2)).strip()
    line = _QUOTE_LINE_RE.sub("", line)
    line = _BULLET_RE.sub(r"\1- ", line)
    stripped = line.strip()
    if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        line = " | ".join(cells)
    return _clean_inline(line).rstrip()


def _tidy(lines: list[str]) -> str:
    out: list[str] = []
    for raw in lines:
        cleaned = _clean_line(raw)
        if cleaned is None:
            continue
        out.extend(cleaned.split("\n"))
    text = "\n".join(out)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return _fix_chars(text.strip("\n")).strip()


def _heading_marks(lines: list[str]) -> dict[int, str]:
    """找出作为分节点的标题行：行号 -> 标题文字"""
    in_fence = False
    atx: list[tuple[int, int, str]] = []
    bold: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _ATX_RE.match(line)
        if m and m.group(2).strip():
            atx.append((i, len(m.group(1)), m.group(2).strip()))
            continue
        b = _BOLD_LINE_RE.match(line)
        if b and len(b.group(1).strip()) <= 40 and "**" not in b.group(1):
            bold.append((i, b.group(1).strip()))
    if atx:
        levels = [lv for _, lv, _ in atx]
        repeated = [lv for lv in set(levels) if levels.count(lv) >= 2]
        split_level = min(repeated) if repeated else min(levels)
        return {i: t for i, lv, t in atx if lv <= split_level}
    return {i: t for i, t in bold}


def split_sections(answer: str) -> list[str]:
    text = answer.replace("\r\n", "\n").replace("\r", "\n").strip()
    lines = text.split("\n")
    marks = _heading_marks(lines)
    sections: list[tuple[str | None, list[str]]] = []
    current: tuple[str | None, list[str]] = (None, [])
    for i, line in enumerate(lines):
        if i in marks:
            if current[0] is not None or any(x.strip() for x in current[1]):
                sections.append(current)
            current = (marks[i], [])
        else:
            current[1].append(line)
    sections.append(current)

    rendered: list[str] = []
    carry = ""
    for title, body in sections:
        title_txt = _fix_chars(_clean_inline(title)).strip() if title else ""
        body_txt = _tidy(body)
        if title_txt and not body_txt:
            # 只有标题没有内容（比如总标题后面紧跟小节标题），并到下一节开头
            carry = f"{carry}\n{title_txt}".strip()
            continue
        block = "\n".join(x for x in (carry, title_txt, body_txt) if x)
        carry = ""
        if block.strip():
            rendered.append(block.strip())
    if carry:
        if rendered:
            rendered[-1] = f"{rendered[-1]}\n\n{carry}"
        else:
            rendered.append(carry)
    return rendered


def _hard_split(text: str, limit: int) -> list[str]:
    return [text[i:i + limit] for i in range(0, len(text), limit)]


def _pack(units: list[str], sep: str, limit: int) -> list[str]:
    chunks: list[str] = []
    buf = ""
    for unit in units:
        candidate = f"{buf}{sep}{unit}" if buf else unit
        if len(candidate) <= limit:
            buf = candidate
            continue
        if buf:
            chunks.append(buf)
        buf = unit
    if buf:
        chunks.append(buf)
    return chunks


def split_long(section: str, limit: int) -> list[str]:
    """一节超过上限时按段落拆；单个段落还超就按行拆，单行还超就硬切"""
    if len(section) <= limit:
        return [section]
    units: list[str] = []
    for para in re.split(r"\n\s*\n", section):
        para = para.strip("\n")
        if not para:
            continue
        if len(para) <= limit:
            units.append(para)
            continue
        for line_chunk in _pack(
            [piece for ln in para.split("\n") for piece in (_hard_split(ln, limit) if len(ln) > limit else [ln])],
            "\n",
            limit,
        ):
            units.append(line_chunk)
    return _pack(units, "\n\n", limit)


def to_nodes(answer: str, limit: int) -> list[str]:
    limit = max(int(limit), 200)
    nodes: list[str] = []
    for section in split_sections(answer):
        nodes.extend(split_long(section, limit))
    return [n for n in nodes if n.strip()]
