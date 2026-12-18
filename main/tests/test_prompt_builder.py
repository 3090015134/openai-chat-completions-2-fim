import pytest

from app.config import Settings
from app.fim_parser import extract_fim
from app.prompt_builder import (
    SYSTEM_PROMPT,
    build_messages,
    build_user_message,
    map_request,
    merge_stop,
    truncate_context,
)
from app.schemas import CompletionRequest, ParsedFim


@pytest.fixture()
def settings():
    return Settings()


def _parsed(prefix="a", suffix="b"):
    return ParsedFim(prefix=prefix, suffix=suffix, mode="explicit_suffix")


def test_user_message_shape():
    msg = build_user_message(_parsed("P", "S"))
    assert msg.startswith("<prefix>\nP\n</prefix>")
    assert msg.endswith("<middle>")
    assert "<suffix>\nS\n</suffix>" in msg


def test_messages_have_system_first():
    msgs = build_messages(_parsed())
    assert [m.role for m in msgs] == ["system", "user"]
    assert msgs[0].content == SYSTEM_PROMPT
    assert "禁止 Markdown 代码块围栏" in msgs[0].content


def test_no_truncation_under_budget(settings):
    parsed = _parsed("a" * 100, "b" * 100)
    out = truncate_context(parsed, settings)
    assert out.prefix == parsed.prefix and out.suffix == parsed.suffix
    assert not out.truncated_prefix and not out.truncated_suffix


def test_truncation_keeps_edges_near_cursor(settings):
    settings.context.max_context_chars = 40
    settings.context.prefix_ratio = 0.5
    parsed = _parsed("P" * 200, "S" * 200)
    out = truncate_context(parsed, settings)

    assert out.truncated_prefix and out.truncated_suffix
    assert len(out.prefix) + len(out.suffix) <= 40
    # prefix 保留尾部
    assert out.prefix.endswith("P")
    # suffix 保留头部
    assert out.suffix.startswith("S")


def test_truncation_only_prefix_over_budget(settings):
    settings.context.max_context_chars = 100
    settings.context.prefix_ratio = 0.5
    parsed = _parsed("P" * 500, "S" * 10)
    out = truncate_context(parsed, settings)
    assert out.truncated_prefix and not out.truncated_suffix
    assert out.suffix == "S" * 10


def test_merge_stop_dedup_and_cap():
    cfg = Settings().model_for("x")
    assert merge_stop(None, cfg) is None
    assert merge_stop(["\n", "\n", "```"], cfg) == ["\n", "```"]
    merged = merge_stop(["a", "b", "c", "d", "e"], cfg, cap=4)
    assert merged == ["a", "b", "c", "d"]
    assert merge_stop("single", cfg) == ["single"]


def test_map_request_defaults_from_model_cfg(settings):
    settings.models["fim-default"] = settings.model_for("x").model_copy(
        update={"upstream_model": "qwen2.5-coder-32b-instruct", "max_tokens_cap": 128}
    )
    req = CompletionRequest(model="fim-default", prompt="p", suffix="s")
    out = map_request(req, _parsed(), settings.model_for("fim-default"), settings)
    assert out.model == "qwen2.5-coder-32b-instruct"
    assert out.max_tokens == 128
    assert out.stream is False
    assert out.messages[0].role == "system"


def test_map_request_clamps_max_tokens(settings):
    cfg = settings.model_for("demo").model_copy(update={"max_tokens_cap": 64})
    req = CompletionRequest(model="demo", prompt="p", suffix="s", max_tokens=9999)
    out = map_request(req, _parsed(), cfg, settings)
    assert out.max_tokens == 64

    req2 = CompletionRequest(model="demo", prompt="p", suffix="s", max_tokens=0)
    out2 = map_request(req2, _parsed(), cfg, settings)
    assert out2.max_tokens == 1


def test_prompt_list_modes(settings):
    from app.fim_parser import extract_fim

    req = CompletionRequest(model="m", prompt=["first", "second"], suffix="s")
    assert req.prompt_text("first") == "first"
    assert req.prompt_text("join") == "firstsecond"

    parsed = extract_fim(prompt=req.prompt_text(), suffix=req.suffix, token_sets=settings.fim_tokens)
    assert parsed.prefix == "first"
