import pytest

from app.cleaner import StreamCleaner, clean_text, iter_cleaned, trim_overlap
from app.config import CleanerConfig


@pytest.fixture()
def cfg():
    return CleanerConfig()


# ── 非流式 ────────────────────────────────────────────────
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("```python\nx = 1\n```", "x = 1"),
        ("```\nx = 1\n```", "x = 1"),
        ("```python\nx = 1\n", "x = 1\n"),
        ("x = 1\n```", "x = 1"),
        ("<middle>y = 2</middle>", "y = 2"),
        ("<prefix>ignored</prefix><middle>z</middle>", "ignoredz"),
        ("plain", "plain"),
        ("", ""),
    ],
)
def test_clean_text_fences_and_tags(cfg, raw, expected):
    assert clean_text(raw, prefix="", suffix="", cfg=cfg) == expected


def test_clean_text_disabled_fences(monkeypatch):
    cfg = CleanerConfig(strip_markdown_fences=False)
    raw = "```python\nx = 1\n```"
    assert clean_text(raw, prefix="", suffix="", cfg=cfg) == raw


def test_overlap_trim_head():
    text = "def f():\n    return 1"
    out = trim_overlap(text, "def f():", "", 64)
    assert out == "\n    return 1"


def test_overlap_trim_tail():
    text = "x = 1\nreturn x"
    out = trim_overlap(text, "", "return x\nend", 64)
    assert out == "x = 1\n"


def test_overlap_trim_both():
    out = trim_overlap("abcXYZdef", "abc", "defxyz", 64)
    assert out == "XYZ"


def test_overlap_limit_respected():
    # limit 限制了最大可裁剪长度：只裁 10 个
    out = trim_overlap("x" * 100, "x" * 100, "", limit=10)
    assert out == "x" * 90
    assert len(out) == 90


def test_clean_text_overlap_uses_prefix_suffix(cfg):
    out = clean_text("def f():\n    pass", prefix="def f():", suffix="", cfg=cfg)
    assert out == "\n    pass"


# ── 流式 ──────────────────────────────────────────────────
def _run(chunks, cfg, prefix="", suffix=""):
    cleaner = StreamCleaner(cfg, prefix=prefix, suffix=suffix)
    out = []
    for c in chunks:
        out.extend(cleaner.feed(c))
    out.extend(cleaner.finish())
    return "".join(out)


def test_stream_fence_stripped(cfg):
    out = _run(["```py", "thon\nx = ", "1\n```"], cfg)
    assert out == "x = 1"


def test_stream_plain_matches_nonStream(cfg):
    chunks = ["left = [x ", "for x in arr", "[1:] if x < pivot]"]
    streamed = _run(chunks, cfg)
    expected = clean_text("".join(chunks), prefix="", suffix="", cfg=cfg)
    assert streamed == expected


def test_stream_short_output_flushed_at_finish(cfg):
    out = _run(["abc"], cfg)
    assert out == "abc"


def test_stream_tail_window_holds_back(cfg):
    cleaner = StreamCleaner(cfg)
    # 首部需凑够 leading_buffer_chars（默认 24）才会开始下发
    got = list(cleaner.feed("a" * 20 + "\n" + "b" * 20))
    assert got, "首部判定后应开始下发"
    emitted = "".join(got)
    # 默认 tail_window_chars=8，末尾 8 个字符应被扣住
    assert emitted == "a" * 20 + "\n" + "b" * 12
    rest = "".join(cleaner.finish())
    assert emitted + rest == "a" * 20 + "\n" + "b" * 20


def test_stream_trailing_fence_removed(cfg):
    out = _run(["x = 1", "\n```"], cfg)
    assert out == "x = 1"


def test_stream_unclosed_fence_at_end(cfg):
    out = _run(["x = 1", "```"], cfg)
    assert out == "x = 1"


def test_stream_tags_removed(cfg):
    out = _run(["<middle>", "code", "</middle>"], cfg)
    assert out == "code"


def test_iter_cleaned_helper(cfg):
    assert "".join(iter_cleaned(["a", "b", "c"], cfg, prefix="", suffix="")) == "abc"


def test_streaming_matches_nonstream_random_long(cfg):
    text = "def f():\n    x = 1\n    " + "y" * 50 + "```\n"
    chunks = [text[i : i + 3] for i in range(0, len(text), 3)]
    streamed = _run(chunks, cfg)
    nonstream = clean_text(text, prefix="", suffix="", cfg=cfg)
    assert streamed == nonstream
