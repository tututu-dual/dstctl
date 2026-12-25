"""Conservative Lua literal parser for leveldataoverride.lua (FR-008/009).

This module **never executes Lua**.  It accepts exactly the shape DST world
config files use — ``return { ... }`` with literal tables and scalars — and
rejects everything else with a clear error, leaving the file untouched.

Format preservation is the whole point: every token records its source
span, and edits splice a replacement literal into the original byte string,
so comments, blank lines, CRLF endings, unknown fields and mod-provided
values survive editing byte-for-byte.
"""

import math
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from ..errors import LuaConfigError

# ------------------------------------------------------------------ tokens


@dataclass(frozen=True)
class Token:
    kind: str  # ident / keyword / string / number / punct
    value: object  # decoded value (str for ident, python value for literals)
    start: int
    end: int
    raw: str


_NUMBER_RE = re.compile(
    r"(?:0[xX][0-9A-Fa-f]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)"
)
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r",
            "t": "\t", "v": "\v", "\\": "\\", '"': '"', "'": "'"}


class LuaLexer:
    def __init__(self, source):
        self.source = source
        self.pos = 0

    def _error(self, message, position=None):
        raise LuaConfigError(
            "Lua 语法错误：{}（位置 {}）。文件保持只读，未被修改。".format(
                message, self.pos if position is None else position
            )
        )

    def _skip_space_and_comments(self):
        while self.pos < len(self.source):
            ch = self.source[self.pos]
            if ch.isspace():
                self.pos += 1
                continue
            if self.source.startswith("--", self.pos):
                if self.source.startswith("--[[", self.pos):
                    self.pos = self._long_bracket_end(self.pos + 4, 0)
                    continue
                newline = self.source.find("\n", self.pos)
                self.pos = len(self.source) if newline == -1 else newline + 1
                continue
            break

    def _long_bracket_end(self, pos, level):
        close = "]" + "=" * level + "]"
        index = self.source.find(close, pos)
        if index == -1:
            self._error("长括号注释没有闭合", pos)
        return index + len(close)

    def _read_long_string(self):
        # at self.pos the source starts with "[[" / "[=[" ...
        match = re.match(r"\[(=*)\[", self.source[self.pos:])
        level = len(match.group(1))
        open_len = len(match.group(0))
        body_start = self.pos + open_len
        close = "]" + "=" * level + "]"
        index = self.source.find(close, body_start)
        if index == -1:
            self._error("长字符串没有闭合")
        body = self.source[body_start:index]
        # Lua skips a leading newline in long strings
        if body.startswith("\n"):
            body = body[1:]
        elif body.startswith("\r\n"):
            body = body[2:]
        token = Token("string", body, self.pos, index + len(close),
                      self.source[self.pos:index + len(close)])
        self.pos = index + len(close)
        return token

    def tokenize(self):
        tokens = []
        while True:
            self._skip_space_and_comments()
            if self.pos >= len(self.source):
                return tokens
            ch = self.source[self.pos]

            # long strings ([[...]], [=[...]=], ...) must be checked before
            # the punctuation branch, which would eat the opening brackets
            if ch == "[" and re.match(r"\[=*\[", self.source[self.pos:]):
                tokens.append(self._read_long_string())
                continue

            if ch in "{}[]=,;()-":
                tokens.append(Token("punct", ch, self.pos, self.pos + 1, ch))
                self.pos += 1
                continue

            if ch in ("'", '"'):
                quote = ch
                start = self.pos
                self.pos += 1
                out = []
                while True:
                    if self.pos >= len(self.source):
                        self._error("字符串没有闭合", start)
                    current = self.source[self.pos]
                    if current == quote:
                        self.pos += 1
                        break
                    if current == "\\":
                        if self.source.startswith("\\\n", self.pos):
                            out.append("\n")
                            self.pos += 2
                            continue
                        if self.source.startswith("\\\r\n", self.pos):
                            out.append("\n")
                            self.pos += 3
                            continue
                        body_from = self.pos + 1
                        self.pos += 2  # past backslash and the escape char
                        esc = self.source[body_from]
                        if esc in _ESCAPES:
                            out.append(_ESCAPES[esc])
                        elif esc == "z":
                            while self.pos < len(self.source) and self.source[self.pos].isspace():
                                self.pos += 1
                        elif esc == "x":
                            if self.pos + 1 >= len(self.source):
                                self._error("\\x 转义不完整")
                            try:
                                out.append(chr(int(self.source[self.pos:self.pos + 2], 16)))
                            except ValueError:
                                self._error("无效的 \\x 转义")
                            self.pos += 2
                        elif esc == "u":
                            match = re.match(r"u\{([0-9A-Fa-f]+)\}", self.source[body_from:])
                            if not match:
                                self._error("无效的 \\u 转义")
                            out.append(chr(int(match.group(1), 16)))
                            self.pos = body_from + len(match.group(0))
                        elif esc.isdigit():
                            match = re.match(r"\d{1,3}", self.source[self.pos:])
                            value = int(match.group(0))
                            if value > 255:
                                self._error("十进制转义超出字节范围")
                            out.append(chr(value))
                            self.pos += len(match.group(0))
                        else:
                            self._error("不支持的转义符 \\{}".format(esc))
                        continue
                    out.append(current)
                    self.pos += 1
                raw = self.source[start:self.pos]
                tokens.append(Token("string", "".join(out), start, self.pos, raw))
                continue

            number = _NUMBER_RE.match(self.source, self.pos)
            if number:
                text = number.group(0)
                tokens.append(Token("number", self._parse_number(text, self.pos),
                                    self.pos, self.pos + len(text), text))
                self.pos += len(text)
                continue

            ident = _IDENT_RE.match(self.source, self.pos)
            if ident:
                text = ident.group(0)
                kind = "keyword" if text in ("true", "false", "nil") else "ident"
                tokens.append(Token(kind, text, self.pos, self.pos + len(text), text))
                self.pos += len(text)
                continue

            self._error("不支持的语法 {!r}".format(ch))

    @staticmethod
    def _parse_number(text, position):
        try:
            if text.lower().startswith("0x"):
                return int(text, 16)
            if "." in text or "e" in text.lower():
                return float(text)
            return int(text)
        except ValueError:
            raise LuaConfigError(
                "Lua 语法错误：无效的数字 {!r}（位置 {}）。".format(text, position)
            )


# ------------------------------------------------------------------- nodes


@dataclass
class LuaNode:
    kind: str  # table / string / number / boolean / nil
    value: object
    start: int
    end: int
    fields: List[Tuple[Optional[object], "LuaNode"]] = None  # (key or None, node)

    def field_map(self):
        result = {}
        for key, node in (self.fields or []):
            if key is not None and key not in result:
                result[key] = node
        return result


class LuaTableParser:
    """Recursive descent over literal tables."""

    def __init__(self, tokens, source):
        self.tokens = tokens
        self.source = source
        self.index = 0

    @property
    def current(self):
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def _take(self, kind=None, value=None):
        token = self.current
        if token is None:
            raise LuaConfigError("Lua 语法错误：意外的文件结尾。文件保持只读。")
        if kind is not None and token.kind != kind:
            raise LuaConfigError(
                "Lua 语法错误：期望 {}，得到 {!r}（位置 {}）。文件保持只读。".format(
                    kind, token.raw, token.start
                )
            )
        if value is not None and token.value != value:
            raise LuaConfigError(
                "Lua 语法错误：期望 {!r}，得到 {!r}（位置 {}）。文件保持只读。".format(
                    value, token.raw, token.start
                )
            )
        self.index += 1
        return token

    def parse(self):
        """Parse the full ``return { ... }`` document; returns the root node."""
        if self.current is None or self.current.kind != "ident" or self.current.value != "return":
            raise LuaConfigError(
                "配置文件必须以 return {{ ... }} 字面量表开始。文件保持只读。"
            )
        self._take("ident")
        root = self._parse_value()
        if self.current is not None and self.current.value == ";":
            self._take("punct")
        if self.current is not None:
            raise LuaConfigError(
                "return 之后存在无法理解的代码（位置 {}）。文件保持只读。".format(self.current.start)
            )
        if root.kind != "table":
            raise LuaConfigError("return 后面必须是 Lua table。文件保持只读。")
        return root

    def _parse_value(self):
        token = self.current
        if token is None:
            raise LuaConfigError("Lua 语法错误：意外的文件结尾。文件保持只读。")

        if token.kind == "punct" and token.value == "{":
            return self._parse_table()
        if token.kind == "string":
            self._take("string")
            return LuaNode("string", token.value, token.start, token.end)
        if token.kind == "number":
            self._take("number")
            return LuaNode("number", token.value, token.start, token.end)
        if token.kind == "punct" and token.value == "-":
            self._take("punct", "-")
            number = self._take("number")
            return LuaNode("number", -number.value, token.start, number.end)
        if token.kind == "keyword":
            self._take("keyword")
            if token.value == "true":
                return LuaNode("boolean", True, token.start, token.end)
            if token.value == "false":
                return LuaNode("boolean", False, token.start, token.end)
            return LuaNode("nil", None, token.start, token.end)
        raise LuaConfigError(
            "不支持的值 {!r}（位置 {}）：只允许字面量表、字符串、数字和布尔值。文件保持只读。".format(
                token.raw, token.start
            )
        )

    def _parse_table(self):
        start = self._take("punct", "{")
        fields = []
        while True:
            token = self.current
            if token is None:
                raise LuaConfigError("Lua table 没有闭合。文件保持只读。")
            if token.kind == "punct" and token.value == "}":
                end = self._take("punct", "}")
                return LuaNode("table", None, start.start, end.end, fields)

            key = None
            if token.kind == "punct" and token.value == "[":
                self._take("punct", "[")
                key_token = self.current
                if key_token is None or key_token.kind not in ("string", "number"):
                    raise LuaConfigError(
                        "Lua table 的 [ ] 键只支持字符串和数字。文件保持只读。"
                    )
                self._take(key_token.kind)
                key = key_token.value
                self._take("punct", "]")
                self._take("punct", "=")
            elif token.kind == "ident" and self._peek_value() == "=":
                self._take("ident")
                key = token.value
                self._take("punct", "=")
            value = self._parse_value()
            fields.append((key, value))

            separator = self.current
            if separator is None:
                raise LuaConfigError("Lua table 没有闭合。文件保持只读。")
            if separator.kind == "punct" and separator.value in (",", ";"):
                self._take("punct")
                continue
            if separator.kind == "punct" and separator.value == "}":
                continue  # let the loop consume it
            raise LuaConfigError(
                "Lua table 字段之间需要逗号或分号（位置 {}）。文件保持只读。".format(separator.start)
            )

    def _peek_value(self):
        """The token two positions ahead (skipping nothing)."""
        if self.index + 1 < len(self.tokens):
            return self.tokens[self.index + 1].value
        return None


# ---------------------------------------------------------------- document

@dataclass(frozen=True)
class LuaSetting:
    key: str
    value: object
    type_name: str
    start: int
    end: int


_TYPE_NAMES = {"string": "string", "number": "number",
               "boolean": "boolean", "nil": "nil", "table": "table"}


class LuaConfigDocument:
    def __init__(self, source):
        self.source = source
        self.tokens = LuaLexer(source).tokenize()
        self.root = LuaTableParser(self.tokens, source).parse()
        self.overrides = None
        for key, node in self.root.fields or []:
            if key == "overrides" and node.kind == "table":
                self.overrides = node
        self._check_duplicate_keys()

    @classmethod
    def parse_file(cls, path):
        with open(path, "r", encoding="utf-8", newline="") as handle:
            return cls(handle.read())

    def _check_duplicate_keys(self):
        for table in self._tables():
            seen = set()
            for key, _node in table.fields or []:
                if key is None:
                    continue
                if key in seen:
                    raise LuaConfigError(
                        "Lua table 存在重复键 {!r}，为避免误改已拒绝编辑。文件保持只读。".format(key)
                    )
                seen.add(key)

    def _tables(self):
        stack = [self.root]
        while stack:
            table = stack.pop()
            yield table
            for _key, node in table.fields or []:
                if node.kind == "table":
                    stack.append(node)

    def is_editable(self):
        return self.overrides is not None

    def settings(self):
        """All overrides entries with string keys, sorted case-insensitively."""
        if self.overrides is None:
            return []
        items = []
        for key, node in self.overrides.fields or []:
            if isinstance(key, str):
                items.append(LuaSetting(
                    key=key, value=node.value,
                    type_name=_TYPE_NAMES.get(node.kind, node.kind),
                    start=node.start, end=node.end,
                ))
        items.sort(key=lambda item: item.key.lower())
        return items

    def setting_node(self, key):
        if self.overrides is None:
            raise LuaConfigError("配置文件没有 overrides 表，无法编辑。文件保持只读。")
        for field_key, node in self.overrides.fields or []:
            if field_key == key:
                return node
        raise LuaConfigError(
            "设置项 {!r} 不存在；不会自动创建未知参数。文件保持只读。".format(key)
        )

    def replace_setting(self, key, literal):
        """Splice *literal* into the value span of setting *key*."""
        node = self.setting_node(key)
        return self.replace_node(node, literal)

    def replace_node(self, node, literal):
        """Splice *literal* into any scalar node's value span (generic)."""
        if node.kind not in ("string", "number", "boolean"):
            raise LuaConfigError(
                "该值的类型（{}）不支持编辑。文件保持只读。".format(node.kind)
            )
        return self.source[:node.start] + literal + self.source[node.end:]

    def table_field(self, table_node, key):
        """Direct child of *table_node* with *key*, or None."""
        for field_key, node in table_node.fields or []:
            if field_key == key:
                return node
        return None

    def table_entries(self, table_node=None):
        """(key, node) pairs of a table's named fields, in file order."""
        table_node = table_node if table_node is not None else self.root
        return [
            (key, node) for key, node in table_node.fields or []
            if key is not None
        ]

    def insert_field(self, table_node, key_literal, value_literal):
        """Append ``<key_literal> = <value_literal>,`` inside *table_node*.

        Used to add brand-new entries (e.g. enabling a mod that has no
        entry yet).  The entry is inserted right before the table's
        closing brace, reusing the table's own indentation style.
        """
        if table_node.kind != "table":
            raise LuaConfigError("只能向 table 插入字段。文件保持只读。")
        close = table_node.end - 1  # the closing '}'
        assert self.source[close] == "}", "table 节点结尾不是 }"
        indent = self._detect_entry_indent(table_node)
        entry = "\n{}{} = {},\n".format(indent, key_literal, value_literal)
        return self.source[:close] + entry + self.source[close:]

    def _detect_entry_indent(self, table_node):
        """Indent for a new entry: first entry line's indent, or the closing
        brace's indent plus one level (tabs or 4 spaces)."""
        after_open = table_node.start + 1
        first_newline = self.source.find("\n", after_open)
        if first_newline == -1:
            return "\t"
        line_end = self.source.find("\n", first_newline + 1)
        if line_end == -1:
            line_end = len(self.source)
        first_line = self.source[first_newline + 1:line_end]
        stripped = first_line.lstrip(" \t")
        if stripped:
            return first_line[: len(first_line) - len(stripped)]
        close_line_start = self.source.rfind("\n", 0, table_node.end) + 1
        close_indent = self.source[close_line_start:table_node.end - 1]
        if "\t" in close_indent:
            return close_indent + "\t"
        return close_indent + "    "


# ------------------------------------------------------------- utilities

def lua_literal(value):
    """Render a Python value as a Lua literal."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise LuaConfigError("不支持 NaN/Inf 数字。")
        return repr(value)
    if isinstance(value, str):
        return _quote_string(value)
    raise LuaConfigError("不支持的值类型：{}".format(type(value).__name__))


def _quote_string(text):
    out = ['"']
    for ch in text:
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 32 or ord(ch) == 127:
            out.append("\\{}".format(ord(ch)))
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def coerce_value(current_type, raw_text):
    """Convert CLI text into a Python value matching *current_type*."""
    if current_type == "string":
        return raw_text
    if current_type == "boolean":
        lowered = raw_text.strip().lower()
        if lowered not in ("true", "false"):
            raise LuaConfigError("布尔值请输入 true 或 false。")
        return lowered == "true"
    if current_type == "number":
        text = raw_text.strip()
        try:
            if re.fullmatch(r"-?\d+", text):
                return int(text)
            value = float(text)
        except ValueError:
            raise LuaConfigError("数字格式无效：{!r}".format(raw_text))
        if not math.isfinite(value):
            raise LuaConfigError("不支持 NaN/Inf 数字。")
        return value
    raise LuaConfigError("类型 {} 不支持编辑。".format(current_type))
