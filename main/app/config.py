"""配置加载：默认值 + config.yaml 覆盖 + 首次启动生成配置文件。"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator

from app import paths

# DeepSeek-Coder 的 FIM 特殊 Token 真身含全角竖线 U+FF5C 与下划线 U+2581，
# 这里一律用转义写死，避免源码在编辑/传输中被改形。
_DS_BEGIN = "<\uff5cfim\u2581begin\uff5c>"
_DS_HOLE = "<\uff5cfim\u2581hole\uff5c>"
_DS_END = "<\uff5cfim\u2581end\uff5c>"


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8000

    @field_validator("port")
    @classmethod
    def _check_port(cls, v: int) -> int:
        if not (1 <= v <= 65535):
            raise ValueError("port 必须在 1..65535 之间")
        return v


class UpstreamConfig(BaseModel):
    base_url: str = "http://127.0.0.1:8001/v1"
    api_key: str | None = None
    timeout_s: float = 60.0
    connect_timeout_s: float = 5.0

    @property
    def resolved_api_key(self) -> str | None:
        """支持 `env:NAME` 形式从环境变量取值。"""
        if self.api_key and self.api_key.startswith("env:"):
            return os.environ.get(self.api_key[4:]) or None
        return self.api_key or None


class AppConfig(BaseModel):
    open_browser: bool = True
    single_instance: bool = True


class ModelConfig(BaseModel):
    upstream_model: str
    prompt_style: str = "xml_tags"
    temperature: float = 0.1
    top_p: float = 0.95
    max_tokens_cap: int = 512


class FimTokenSet(BaseModel):
    name: str
    prefix: str
    suffix: str
    middle: str

    @field_validator("prefix", "suffix", "middle")
    @classmethod
    def _not_empty(cls, v: str) -> str:
        if not v:
            raise ValueError("FIM token 不能为空")
        return v


class ContextConfig(BaseModel):
    max_context_chars: int = 16000
    prefix_ratio: float = 0.7

    @field_validator("prefix_ratio")
    @classmethod
    def _ratio(cls, v: float) -> float:
        if not (0.05 <= v <= 0.95):
            raise ValueError("prefix_ratio 必须在 0.05..0.95 之间")
        return v


class CleanerConfig(BaseModel):
    strip_markdown_fences: bool = True
    overlap_trim: bool = True
    overlap_max_chars: int = 64
    leading_buffer_chars: int = 24
    tail_window_chars: int = 8


class CollectorConfig(BaseModel):
    enabled: bool = False
    path: str = "~/fim2chat-data/fim.jsonl"
    rotate_mb: int = 100
    queue_max: int = 10000

    @property
    def resolved_path(self) -> Path:
        return paths.expand_path(self.path)


DEFAULT_FIM_TOKENS: list[FimTokenSet] = [
    FimTokenSet(name="qwen2.5-coder", prefix="<|fim_prefix|>", suffix="<|fim_suffix|>", middle="<|fim_middle|>"),
    FimTokenSet(name="deepseek-coder", prefix=_DS_BEGIN, suffix=_DS_HOLE, middle=_DS_END),
    FimTokenSet(name="codellama", prefix="<PRE> ", suffix=" <SUF>", middle=" <MID>"),
    FimTokenSet(name="starcoder", prefix="<fim_prefix>", suffix="<fim_suffix>", middle="<fim_middle>"),
]


class Settings(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    upstream: UpstreamConfig = Field(default_factory=UpstreamConfig)
    app: AppConfig = Field(default_factory=AppConfig)
    models: dict[str, ModelConfig] = Field(default_factory=dict)
    fim_tokens: list[FimTokenSet] = Field(default_factory=lambda: [t.model_copy() for t in DEFAULT_FIM_TOKENS])
    context: ContextConfig = Field(default_factory=ContextConfig)
    cleaner: CleanerConfig = Field(default_factory=CleanerConfig)
    collector: CollectorConfig = Field(default_factory=CollectorConfig)
    config_file: Path | None = None

    def model_for(self, requested: str) -> ModelConfig:
        """按逻辑模型名取该服务配置；未配置时把请求名直接当真实模型名。"""
        cfg = self.models.get(requested)
        if cfg is not None:
            return cfg
        return ModelConfig(upstream_model=requested)

    def model_list(self) -> list[str]:
        return list(self.models.keys())


class ConfigError(RuntimeError):
    def __init__(self, message: str, *, line: int | None = None) -> None:
        self.line = line
        super().__init__(f"{message}（第 {line} 行）" if line else message)


def _yaml_line_hint(exc: yaml.YAMLError) -> int | None:
    mark = getattr(exc, "problem_mark", None)
    return (mark.line + 1) if mark is not None else None


def load_yaml_mapping(text: str) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML 语法错误：{exc}", line=_yaml_line_hint(exc)) from exc
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError("配置文件顶层必须是映射（key: value）")
    return raw


def parse_settings(raw: dict[str, Any], *, config_file: Path | None = None) -> Settings:
    try:
        settings = Settings(**raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(p) for p in first.get("loc", ()))
        raise ConfigError(f"配置项 {loc} 非法：{first.get('msg')}") from exc
    # 允许无需配置任何模型时也能启动
    settings.config_file = config_file
    return settings


def load_settings(path: Path | None = None) -> Settings:
    """读取配置；文件不存在时返回默认配置。"""
    target = path or paths.config_path()
    if not target.exists():
        settings = Settings()
        settings.config_file = target
        return settings
    text = target.read_text(encoding="utf-8")
    return parse_settings(load_yaml_mapping(text), config_file=target)


def dump_settings_yaml(settings: Settings) -> str:
    data = settings.model_dump(mode="json", exclude={"config_file"})
    # 用 block 风格、保留 unicode（FIM token 里的全角字符需要可读）
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)


# 带注释的配置文件模板：管理页加载与首次生成都用它，保证用户看到的是可读文档。
# 与 Settings 默认值必须保持一致，tests/test_config.py 会做等价性校验。
CONFIG_TEMPLATE = """\
# fim2chat 配置文件（保存后自动热应用；server 段修改需要重启）
# 完整说明见 fim转chat-completions方案.md

server:
  host: 127.0.0.1          # 监听地址
  port: 8000               # 监听端口（改后保存会自动重启并跳转）

upstream:
  base_url: http://127.0.0.1:8001/v1   # OpenAI /chat/completions 服务地址
  api_key: null            # 该服务密钥；支持 env:NAME 从环境变量读取
  timeout_s: 60.0          # 单次请求超时（秒）
  connect_timeout_s: 5.0   # 连接超时（秒）

app:
  open_browser: true       # 启动后自动打开管理页
  single_instance: true    # 只允许一个实例运行

# 逻辑模型名 -> 该服务真实模型映射；留空表示直接透传请求里的 model
# 例：
# models:
#   qwen2.5-coder:
#     upstream_model: qwen2.5-coder-32b-instruct
#     prompt_style: xml_tags
#     temperature: 0.1
#     top_p: 0.95
#     max_tokens_cap: 512
models: {}

# FIM 特殊 Token 模板；请求里 model 命中 name 时使用对应模板
fim_tokens:
  - name: qwen2.5-coder
    prefix: "<|fim_prefix|>"
    suffix: "<|fim_suffix|>"
    middle: "<|fim_middle|>"
  - name: deepseek-coder
    prefix: "<\uff5cfim\u2581begin\uff5c>"
    suffix: "<\uff5cfim\u2581hole\uff5c>"
    middle: "<\uff5cfim\u2581end\uff5c>"
  - name: codellama
    prefix: "<PRE> "
    suffix: " <SUF>"
    middle: " <MID>"
  - name: starcoder
    prefix: "<fim_prefix>"
    suffix: "<fim_suffix>"
    middle: "<fim_middle>"

context:
  max_context_chars: 16000  # 送进该服务的上下文总字符上限
  prefix_ratio: 0.7         # 超限时 prefix 占比（0.05..0.95）

cleaner:
  strip_markdown_fences: true  # 去掉模型输出外层 ``` 围栏
  overlap_trim: true           # 裁掉与 prefix 尾部的重复内容
  overlap_max_chars: 64        # 重叠裁剪的最大字符数
  leading_buffer_chars: 24     # 跳过开头的通用行（import 等）
  tail_window_chars: 8         # 重叠判定窗口

collector:
  enabled: false           # 是否采集 FIM 样本
  path: ~/fim2chat-data/fim.jsonl  # 采集文件路径
  rotate_mb: 100           # 单文件体积上限（MB），超出后轮转
  queue_max: 10000         # 内存队列上限，超出丢弃
"""


def _format_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _append_scalar(text: str, parts: list[str], value: Any) -> str:
    """把缺失的 key 补进 YAML，不动已有内容与注释。

    支持一层父级：父段存在时插到该段末尾，否则在文件末尾新建。
    """
    lines = text.splitlines()
    parent, target = parts[0], parts[-1]
    item = f"{target}: {_format_scalar(value)}"

    start = None
    for idx, line in enumerate(lines):
        if re.match(rf"^{re.escape(parent)}:\s*(#.*)?$", line.strip()) and not line.startswith((" ", "\t")):
            start = idx
            break

    if start is None:
        if text and not text.endswith("\n"):
            text += "\n"
        return text + f"{parent}:\n  {item}\n"

    # 父段结束位置：下一个顶层行
    end = len(lines)
    for idx in range(start + 1, len(lines)):
        line = lines[idx]
        if line.strip() and not line.startswith((" ", "\t", "#", "\n")):
            end = idx
            break

    # 插在末尾的注释/空行之前，避免把注释挤到新行下面
    insert_at = end
    while insert_at > start + 1 and (not lines[insert_at - 1].strip() or lines[insert_at - 1].lstrip().startswith("#")):
        insert_at -= 1
    lines.insert(insert_at, f"  {item}")
    return "\n".join(lines) + ("\n" if text.endswith("\n") else "")


def patch_yaml_scalar(text: str, dotted: str, value: Any, *, append_if_missing: bool = False) -> str:
    """优先只替换 YAML 原文中某个标量值，保留注释与原有排版。

    找不到对应 key 时：append_if_missing=True 则补写一行，否则抛 KeyError。
    """
    parts = dotted.split(".")
    target, parents = parts[-1], parts[:-1]
    lines = text.splitlines(keepends=True)
    stack: list[tuple[int, str]] = []

    for idx, line in enumerate(lines):
        body = line.rstrip("\r\n")
        eol = line[len(body):]
        stripped = body.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(body) - len(body.lstrip(" "))
        match = re.match(r"^([^\s:#][^:#]*?):(?:\s|$)", stripped)
        if not match:
            continue
        key = match.group(1).strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if key == target and [k for _, k in stack] == parents:
            rest = stripped[match.end():]
            comment = ""
            if "#" in rest and not rest.lstrip().startswith(("'", '"')):
                comment = "  " + rest[rest.index("#"):].rstrip()
            lines[idx] = f"{body[:indent]}{key}: {_format_scalar(value)}{comment}{eol}"
            return "".join(lines)
        stack.append((indent, key))

    if append_if_missing:
        return _append_scalar(text, parts, value)
    raise KeyError(dotted)


def write_example_config(path: Path) -> None:
    """首次启动时把带注释的默认配置写到用户目录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(CONFIG_TEMPLATE, encoding="utf-8")
