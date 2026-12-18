"""上下文截断 + OpenAI Chat messages 组装 + 推理参数映射。"""

from __future__ import annotations

from app.config import FimTokenSet, ModelConfig, Settings
from app.schemas import (
    ChatCompletionRequest,
    ChatMessage,
    CompletionRequest,
    ParsedFim,
    StreamOptions,
)

TRUNCATION_NOTICE = "# ... (truncated)"

SYSTEM_PROMPT = """你是一个精确的代码中间填充（FIM）引擎。
用户会给出光标前代码 <prefix> 与光标后代码 <suffix>。
你的任务是只输出应当插入两者正中间的代码。

规则：
1. 只输出需要填充的代码本身，禁止任何解释、开场白、总结、注释性说明。
2. 禁止 Markdown 代码块围栏（如三个反引号围起来，或加语言标记）。
3. 不要重复 <prefix> 末尾已有的行，也不要重复 <suffix> 开头已有的行；拼接后必须语法无缝。
4. 缩进、命名与编码风格必须与上下文一致。
5. 若无需填充，输出空字符串。"""


def truncate_context(parsed: ParsedFim, settings: Settings) -> ParsedFim:
    """超预算时按比例保留靠近光标的代码。

    prefix 保留尾部（离光标最近的部分），suffix 保留头部。
    """
    ctx = settings.context
    budget = ctx.max_context_chars
    total = len(parsed.prefix) + len(parsed.suffix)
    if total <= budget:
        return parsed

    prefix_budget = int(budget * ctx.prefix_ratio)
    suffix_budget = budget - prefix_budget

    prefix, truncated_prefix = parsed.prefix, False
    suffix, truncated_suffix = parsed.suffix, False

    # notice 自身也占预算，避免截断后仍超预算
    if len(prefix) > prefix_budget:
        keep = max(0, prefix_budget - len(TRUNCATION_NOTICE) - 1)
        prefix = TRUNCATION_NOTICE + "\n" + (prefix[-keep:] if keep else "")
        truncated_prefix = True
    if len(suffix) > suffix_budget:
        keep = max(0, suffix_budget - len(TRUNCATION_NOTICE) - 1)
        suffix = (suffix[:keep] if keep else "") + "\n" + TRUNCATION_NOTICE
        truncated_suffix = True

    return parsed.model_copy(
        update={
            "prefix": prefix,
            "suffix": suffix,
            "truncated_prefix": truncated_prefix,
            "truncated_suffix": truncated_suffix,
        }
    )


def build_user_message(parsed: ParsedFim) -> str:
    """拼成带 XML 标签的 FIM prompt。

    格式固定为 `<prefix>\n内容\n</prefix>\n<suffix>\n内容\n</suffix>\n<middle>`，
    内容逐字符保留，仅在末尾不换行时补一个\n，避免与标签粘连。
    """

    def block(tag: str, content: str) -> str:
        body = content if (not content or content.endswith("\n")) else content + "\n"
        return f"<{tag}>\n{body}</{tag}>\n"

    return block("prefix", parsed.prefix) + block("suffix", parsed.suffix) + "<middle>"


def build_messages(parsed: ParsedFim) -> list[ChatMessage]:
    return [
        ChatMessage(role="system", content=SYSTEM_PROMPT),
        ChatMessage(role="user", content=build_user_message(parsed)),
    ]


def merge_stop(client_stop: str | list[str] | None, model_cfg: ModelConfig, cap: int = 4) -> list[str] | None:
    """合并客户端 stop 与默认 stop，去重并截断到 cap。"""
    result: list[str] = []
    if client_stop:
        stops = [client_stop] if isinstance(client_stop, str) else list(client_stop)
        for s in stops:
            if isinstance(s, str) and s and s not in result:
                result.append(s)
    return result[:cap] if result else None


def map_request(
    req: CompletionRequest,
    parsed: ParsedFim,
    model_cfg: ModelConfig,
    settings: Settings,
) -> ChatCompletionRequest:
    """把 FIM 请求翻译成发给 OpenAI /chat/completions 服务的请求。"""
    max_tokens = req.max_tokens if req.max_tokens is not None else model_cfg.max_tokens_cap
    max_tokens = max(1, min(int(max_tokens), model_cfg.max_tokens_cap))

    return ChatCompletionRequest(
        model=model_cfg.upstream_model,
        messages=build_messages(parsed),
        temperature=model_cfg.temperature if req.temperature is None else req.temperature,
        top_p=model_cfg.top_p if req.top_p is None else req.top_p,
        max_tokens=max_tokens,
        stop=merge_stop(req.stop, model_cfg),
        stream=req.stream,
        stream_options=req.stream_options or StreamOptions(include_usage=False),
    )


def pick_tokens(settings: Settings) -> list[FimTokenSet]:
    return settings.fim_tokens
