"""配置模板与「保注释」路径改写工具的测试。"""

from __future__ import annotations

import pytest

from app.config import (
    CONFIG_TEMPLATE,
    ConfigError,
    Settings,
    load_yaml_mapping,
    parse_settings,
    patch_yaml_scalar,
    write_example_config,
)


def test_template_matches_defaults():
    """模板必须与 Settings 默认值等价，否则首启生成的配置会与实际行为不符。"""
    from app.config import DEFAULT_FIM_TOKENS

    assert [t.name for t in DEFAULT_FIM_TOKENS] == [
        "qwen2.5-coder",
        "deepseek-coder",
        "codellama",
        "starcoder",
    ], "默认 FIM 模板顺序是 qwen2.5-coder / deepseek-coder / codellama / starcoder"

    tpl = parse_settings(load_yaml_mapping(CONFIG_TEMPLATE))
    default = parse_settings({})
    assert tpl.model_dump(mode="json", exclude={"config_file"}) == default.model_dump(
        mode="json", exclude={"config_file"}
    )


def test_template_parses_and_keeps_comments():
    settings = parse_settings(load_yaml_mapping(CONFIG_TEMPLATE))
    assert settings.server.port == 8000
    assert settings.upstream.base_url == "http://127.0.0.1:8001/v1"
    assert settings.collector.enabled is False
    # DeepSeek 特殊 token 的全角字符必须保持原样
    deepseek = next(t for t in settings.fim_tokens if t.name == "deepseek-coder")
    assert deepseek.prefix == "<\uff5cfim\u2581begin\uff5c>"


def test_write_example_config_has_comments(tmp_path):
    target = tmp_path / "sub" / "config.yaml"
    write_example_config(target)
    text = target.read_text(encoding="utf-8")
    assert "#" in text
    assert "collector:" in text
    # 生成的默认值可被正常解析
    assert parse_settings(load_yaml_mapping(text)).server.port == 8000


def test_patch_scalar_keeps_everything_else():
    out = patch_yaml_scalar(CONFIG_TEMPLATE, "collector.enabled", True)
    assert "  enabled: true  # 是否采集 FIM 样本" in out
    # 其它注释与本行之外的内容一字不差
    assert out.count("\n") == CONFIG_TEMPLATE.count("\n")
    diffs = [
        (a, b)
        for a, b in zip(CONFIG_TEMPLATE.splitlines(), out.splitlines())
        if a != b
    ]
    assert len(diffs) == 1


def test_patch_scalar_reports_missing_key():
    with pytest.raises(KeyError):
        patch_yaml_scalar("server:\n  port: 8000\n", "collector.enabled", True)


def test_patch_scalar_appends_when_missing():
    out = patch_yaml_scalar("server:\n  port: 8000\n", "collector.enabled", True, append_if_missing=True)
    assert "collector:" in out
    assert "  enabled: true" in out
    # 原有内容不被破坏
    assert "port: 8000" in out


def test_patch_scalar_does_not_touch_other_sections():
    text = "server:\n  port: 8000\nother:\n  enabled: false  # 别动我\n"
    out = patch_yaml_scalar(text, "other.enabled", True, append_if_missing=True)
    assert "  enabled: true  # 别动我" in out
    assert "port: 8000" in out


def test_patch_scalar_invalid_value_still_rejected():
    """patch 出来的文本仍要被 parse_settings 校验。"""
    bad = patch_yaml_scalar(CONFIG_TEMPLATE, "server.port", 999999)
    with pytest.raises(ConfigError):
        parse_settings(load_yaml_mapping(bad))


def test_settings_default_roundtrip_is_yaml_safe():
    """默认 Settings 里的特殊字符不应破坏 YAML 结构。"""
    from app.config import dump_settings_yaml

    dumped = dump_settings_yaml(Settings())
    assert parse_settings(load_yaml_mapping(dumped)).server.port == 8000
