"""从 FIM 入参中拆解出 (prefix, suffix)。

三种模式，按优先级：
1. explicit_suffix  : 请求显式带了 suffix 字段
2. embedded_tokens  : prompt 里内嵌了模型家族的 FIM 特殊 Token
3. continuation     : 都没有，退化为纯续写（suffix 为空）
"""

from __future__ import annotations

from app.config import FimTokenSet
from app.schemas import ParsedFim

# ── 模板正则 ────────────────────────────────────────────────────────────────
# 用 [\s\S]*? 而不是 .*? 以跨行匹配；re.DOTALL 亦可，这里显式声明更直观。
_PREFIX_BLOCK = "([\\s\\S]*?)"


def _build_pattern(tokens: FimTokenSet) -> tuple[str, str]:
    """返回 (完整三元组正则, 仅 prefix/suffix 的两段正则)。"""
    import re

    p, h, m = re.escape(tokens.prefix), re.escape(tokens.suffix), re.escape(tokens.middle)
    full = f"{p}{_PREFIX_BLOCK}{h}{_PREFIX_BLOCK}{m}"
    partial = f"{p}{_PREFIX_BLOCK}{h}{_PREFIX_BLOCK}$"
    return full, partial


def _match_tokens(prompt: str, token_sets: list[FimTokenSet]) -> tuple[str, str, FimTokenSet] | None:
    """按配置顺序尝试匹配，返回 (prefix, suffix, 命中的 token 集合)。"""
    import re

    for tokens in token_sets:
        full, partial = _build_pattern(tokens)
        m = re.search(full, prompt)
        if m:
            return m.group(1), m.group(2), tokens
        m = re.search(partial, prompt)
        if m:
            return m.group(1), m.group(2), tokens
    return None


def _strip_leading_marker(prompt: str, token_sets: list[FimTokenSet]) -> str:
    """纯续写模式下，若 prompt 以 FIM prefix token 开头，去掉它。"""
    for tokens in token_sets:
        if prompt.startswith(tokens.prefix):
            return prompt[len(tokens.prefix):]
    return prompt


def extract_fim(
    *,
    prompt: str,
    suffix: str | None,
    token_sets: list[FimTokenSet],
    prompt_mode: str = "first",
) -> ParsedFim:
    """核心解析入口。

    >>> extract_fim(prompt="a", suffix="b", token_sets=[], ...)
    ParsedFim(prefix='a', suffix='b', mode='explicit_suffix', ...)
    """
    # 1) 显式 suffix 优先
    if suffix is not None and suffix != "":
        return ParsedFim(prefix=prompt, suffix=suffix, mode="explicit_suffix")

    # 2) 内嵌特殊 Token
    hit = _match_tokens(prompt, token_sets)
    if hit is not None:
        prefix, found_suffix, tokens = hit
        return ParsedFim(
            prefix=prefix,
            suffix=found_suffix,
            mode="embedded_tokens",
            token_family=tokens.name,
        )

    # 3) 纯续写兜底
    return ParsedFim(
        prefix=_strip_leading_marker(prompt, token_sets),
        suffix="",
        mode="continuation",
    )
