import pytest

from app.config import Settings, _DS_BEGIN, _DS_END, _DS_HOLE
from app.fim_parser import extract_fim


@pytest.fixture()
def tokens():
    return Settings().fim_tokens


def test_explicit_suffix_wins(tokens):
    parsed = extract_fim(prompt="def f():\n    ", suffix="\n    return 1", token_sets=tokens)
    assert parsed.mode == "explicit_suffix"
    assert parsed.prefix == "def f():\n    "
    assert parsed.suffix == "\n    return 1"


def test_empty_suffix_falls_through(tokens):
    parsed = extract_fim(prompt="plain code", suffix="", token_sets=tokens)
    assert parsed.mode == "continuation"
    assert parsed.suffix == ""


def test_qwen_embedded(tokens):
    prompt = "<|fim_prefix|>A<|fim_suffix|>B<|fim_middle|>"
    parsed = extract_fim(prompt=prompt, suffix=None, token_sets=tokens)
    assert parsed.mode == "embedded_tokens"
    assert parsed.token_family == "qwen2.5-coder"
    assert (parsed.prefix, parsed.suffix) == ("A", "B")


def test_qwen_multiline(tokens):
    prompt = "<|fim_prefix|>def f():\n    x = 1\n<|fim_suffix|>\n    return x\n<|fim_middle|>"
    parsed = extract_fim(prompt=prompt, suffix=None, token_sets=tokens)
    assert parsed.prefix == "def f():\n    x = 1\n"
    assert parsed.suffix == "\n    return x\n"


def test_deepseek_embedded(tokens):
    prompt = _DS_BEGIN + "X" + _DS_HOLE + "Y" + _DS_END
    parsed = extract_fim(prompt=prompt, suffix=None, token_sets=tokens)
    assert parsed.token_family == "deepseek-coder"
    assert (parsed.prefix, parsed.suffix) == ("X", "Y")


def test_deepseek_partial_without_middle(tokens):
    prompt = _DS_BEGIN + "X" + _DS_HOLE + "Y"
    parsed = extract_fim(prompt=prompt, suffix=None, token_sets=tokens)
    assert parsed.token_family == "deepseek-coder"
    assert (parsed.prefix, parsed.suffix) == ("X", "Y")


def test_codellama_embedded(tokens):
    prompt = "<PRE> a = 1 <SUF>\nb = 2 <MID>"
    parsed = extract_fim(prompt=prompt, suffix=None, token_sets=tokens)
    assert parsed.token_family == "codellama"
    # "<PRE> " 带尾随空格，故 prefix 从 "a" 开始
    assert parsed.prefix == "a = 1"
    assert parsed.suffix == "\nb = 2"


def test_starcoder_embedded(tokens):
    prompt = "<fim_prefix>p<fim_suffix>s<fim_middle>"
    parsed = extract_fim(prompt=prompt, suffix=None, token_sets=tokens)
    assert parsed.token_family == "starcoder"
    assert (parsed.prefix, parsed.suffix) == ("p", "s")


def test_continuation_strips_leading_marker(tokens):
    parsed = extract_fim(prompt="<|fim_prefix|>code here", suffix=None, token_sets=tokens)
    assert parsed.mode == "continuation"
    assert parsed.prefix == "code here"


def test_unknown_tokens_are_literal(tokens):
    prompt = "<unknown>abc"
    parsed = extract_fim(prompt=prompt, suffix=None, token_sets=tokens)
    assert parsed.prefix == "<unknown>abc"
