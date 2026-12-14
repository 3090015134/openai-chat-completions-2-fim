# FIM(/v1/completions) → Chat Completions 代理转换服务设计方案

## 1. 背景与目标

代码补全 / IDE 插件（Continue、Copilot 类客户端、自建 JetBrains/VSCode 补全后端）普遍以 **OpenAI Legacy Completions（`POST /v1/completions`）** 协议发起 **FIM（Fill-In-the-Middle）** 请求，形式有两种：

- 显式传参：`prompt` 为光标前文本，`suffix` 为光标后文本；
- Token 内嵌：`prompt` 中直接拼接模型家族的 FIM 特殊 Token（Qwen / DeepSeek / CodeLlama / StarCoder）。

而实际部署的 OpenAI /chat/completions 服务（vLLM、SGLang、OneAPI、各类商业 API）往往只提供或只主推 **`POST /v1/chat/completions`** 对话协议，模型也是 Instruct/Chat 版本，没有原生 FIM 能力。

本服务是**协议转换代理中间件**：

1. **FIM 接入**：对外暴露标准 `POST /v1/completions`，兼容 `prompt + suffix` 与内嵌 FIM Token 两种入参。
2. **转 Chat 调用**：从入参拆解 `(prefix, suffix)`，构造强约束的 `messages`，异步调用 OpenAI /chat/completions 服务（流式 / 非流式）。
3. **回包转 FIM**：对 OpenAI /chat/completions 服务的回复做清洗（剥离 Markdown 围栏、标签、边界重叠），重新封装为 `text_completion` 结构（流式 SSE / 非流式 JSON）返回调用方。
4. **数据沉淀（可选）**：异步记录 `(prefix, suffix, middle)` 三元组为 JSONL，用于补全评测与后续微调。

> 一句话：**入口是 FIM，出口是 FIM，中间把请求翻译成 Chat。**

---

## 2. 整体架构与请求流向

### 2.1 数据流向

```text
[IDE 端（FIM 调用方）]
        │  POST /v1/completions        (prompt + suffix  或  内嵌 FIM Token)
        ▼
┌────────────────────────────────────────────────────────────────┐
│                       fim2chat 代理服务                        │
│  1. fim_parser     : 拆解出 (prefix, suffix)                   │
│  2. prompt_builder : 上下文截断 + 构造 System/User messages     │
│  3. upstream       : 调用 /v1/chat/completions (httpx)          │
│  4. cleaner        : 流式状态机 / 非流式清洗                     │
│  5. wrapper        : 封装 text_completion 响应 / SSE           │
│  6. collector      : (可选) 异步落盘 JSONL                      │
└────────────────────────────────────────────────────────────────┘
        │  POST /v1/chat/completions          ▲ chat.completion / chunk
        ▼                                     │
[OpenAI /chat/completions 服务: vLLM / SGLang / OpenAI / 商业 API]
```

### 2.2 模块职责

| 模块 | 职责 |
| :--- | :--- |
| `main.py` | FastAPI 入口，路由 `/v1/completions`、`/v1/models`、`/health`，生命周期管理 |
| `config.py` | 配置加载：服务地址、模型路由映射、FIM Token 表、上下文预算、采集开关 |
| `schemas.py` | Pydantic v2 模型：CompletionRequest / ChatCompletionRequest / 响应结构 |
| `fim_parser.py` | 从 `prompt`/`suffix` 及 FIM Token 中提取 `(prefix, suffix)`，记录命中的模板家族 |
| `prompt_builder.py` | 上下文截断、参数映射（temperature/max_tokens/stop）、messages 组装 |
| `upstream.py` | httpx 异步客户端，SSE 流式转发，错误归一化，IDE 端断连时关闭与服务端的连接 |
| `cleaner.py` | 非流式清洗函数 + 流式三段状态机（LEADING / STREAMING / TRAILING） |
| `collector.py` | asyncio.Queue + 后台协程，JSONL 落盘与文件轮转 |

---

## 3. 核心转换规则

### 3.1 入参解析：提取 `(prefix, suffix)`

按优先级依次尝试：

1. **标准 `prompt + suffix`（最高优先）**
   - `suffix` 字段非空 → `prefix = prompt`，`suffix = suffix`。
   - `prompt` 为 `list[str]` 时，按配置 `prompt_mode: first | join` 处理（默认取首个元素）。

2. **内嵌 FIM 特殊 Token**
   - `suffix` 为空时，按 Token 表逐个正则匹配 `prompt`：
     | 家族 | 模式 |
     | :--- | :--- |
     | Qwen2.5-Coder | `<\|fim_prefix\|>` … `<\|fim_suffix\|>` … `<\|fim_middle\|>` |
     | DeepSeek-Coder | `<|fim▁begin|>` … `<|fim▁hole|>` … `<|fim▁end|>` |
     | CodeLlama | `<PRE> ` … ` <SUF>` … ` <MID>` |
     | StarCoder / SantaCoder | `<fim_prefix>` … `<fim_suffix>` … `<fim_middle>` |
   - 命中后：`prefix` = begin 与 hole 之间内容，`suffix` = hole 与 end 之间内容。
   - 末尾带 `middle` 标记的残片需剔除，避免被当作 suffix 一部分。

3. **纯续写兜底**
   - 都不命中 → `prefix = prompt`，`suffix = ""`，退化为单向续写（仍走 Chat 转换）。

### 3.2 构造发给该服务的 Chat 请求

#### System Prompt（强约束）

````text
你是一个精确的代码中间填充（FIM）引擎。
用户会给出光标前代码 <prefix> 与光标后代码 <suffix>。
你的任务是只输出应当插入两者正中间的代码。

规则：
1. 只输出需要填充的代码本身，禁止任何解释、开场白、总结、注释性说明。
2. 禁止 Markdown 代码块围栏（如 ``` 或 ```python）。
3. 不要重复 <prefix> 末尾已有的行，也不要重复 <suffix> 开头已有的行；拼接后必须语法无缝。
4. 缩进、命名与编码风格必须与上下文一致。
5. 若无需填充，输出空字符串。
````

#### User Prompt

```text
<prefix>
{prefix}
</prefix>
<suffix>
{suffix}
</suffix>
<middle>
```

以 `<middle>` 结尾可显著降低 Chat 模型"重述需求"的概率，并让输出自然落在填充位置。

#### 参数映射

| 客户端字段 | 服务端处理 |
| :--- | :--- |
| `model` | 经 `config.yaml` 路由表映射为该服务的真实模型名 |
| `temperature` / `top_p` | 透传；缺省用配置默认值（代码补全建议 `0.1` / `0.95`） |
| `max_tokens` | 透传并夹在 `[1, max_tokens_cap]`（默认 cap `512`） |
| `stop` | 与默认 stop 合并去重，按该服务限制截断（OpenAI 上限 4 个） |
| `stream` | 与客户端保持一致 |
| `n` | 仅支持 `n=1`，`n>1` 返回 400（Chat 流式多候选支持差） |

### 3.3 输出清洗

#### 非流式（`clean_text`）

1. 剥离首尾 Markdown 围栏：开头的 ```` ```<lang> ```` 行与结尾的 ```` ``` ```` 行。
2. 剥离残留标签：`<middle>`、`</middle>`、`<prefix>`、`</prefix>`、`<suffix>`、`</suffix>`。
3. **边界重叠消除**：设 `k = overlap_max_chars`（默认 64）
   - 若输出开头与 `prefix` 结尾存在长度 `L ∈ [1,k]` 的相同片段 → 裁掉开头 `L` 字符。
   - 若输出结尾与 `suffix` 开头存在长度 `L ∈ [1,k]` 的相同片段 → 裁掉结尾 `L` 字符。
4. 收尾：去除末尾孤立的围栏残片与多余空行（保留至多一个尾换行）。

#### 流式（三段状态机）

为兼顾 TTFT 与纯净度：

- **LEADING_CHECK**：缓冲至出现首个换行或累计 `leading_buffer_chars`（默认 24）字符。若首行为围栏 / 标签 → 丢弃并转 STREAMING；否则整块吐出后转 STREAMING。
- **STREAMING**：保留尾部滑窗 `tail_window_chars`（默认 8）不发送，其余即时封装为 `text_completion` chunk 下发。
- **TRAILING_FLUSH**：收到 `finish_reason` 时，对滑窗执行末尾围栏 / 标签裁剪，下发最后一段有效文本 + `finish_reason` 终帧，随后 `data: [DONE]`。

> 流式不做重叠消除（需要全局视角），改为在 prompt 层强约束；如确有需要，可在配置中开启 `stream_overlap_trim` 的近似实现（仅比对 prefix 末尾 1 个 chunk）。

### 3.4 响应封装（FIM 出口）

非流式：

```json
{
  "id": "cmpl-fim2chat-8f3a1c",
  "object": "text_completion",
  "created": 1797253000,
  "model": "fim-default",
  "choices": [
    {
      "text": "left = [x for x in arr[1:] if x < pivot]\n    right = [x for x in arr[1:] if x >= pivot]",
      "index": 0,
      "logprobs": null,
      "finish_reason": "stop"
    }
  ],
  "usage": {"prompt_tokens": 42, "completion_tokens": 24, "total_tokens": 66}
}
```

流式（SSE）：

```text
data: {"id":"cmpl-fim2chat-8f3a1c","object":"text_completion","created":1797253000,"model":"fim-default","choices":[{"text":"left = ","index":0,"logprobs":null,"finish_reason":null}]}

data: {"id":"cmpl-fim2chat-8f3a1c","object":"text_completion","created":1797253000,"model":"fim-default","choices":[{"text":"","index":0,"logprobs":null,"finish_reason":"stop"}]}

data: [DONE]
```

说明：
- `object` 固定为 `text_completion`；`model` 回填客户端请求的模型名（非该服务的真实模型名）。
- `usage` 由该服务 `chat.completion` 的 usage 直填；未返回时置 `null`。
- `echo=true` 时，`text` 前缀拼接原始 `prefix`（默认 `false`）。

---

## 4. 接口设计

### 4.1 `POST /v1/completions`

请求体兼容 OpenAI `CompletionRequest`：

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `model` | str | 逻辑模型名，走路由表映射 |
| `prompt` | str \| list[str] | FIM prefix 或内嵌 Token 的完整 prompt |
| `suffix` | str? | FIM suffix |
| `max_tokens` | int? | 默认取配置 |
| `temperature` `top_p` `stop` | - | 透传合并 |
| `stream` | bool | 是否 SSE |
| `stream_options.include_usage` | bool | 末帧携带 usage |
| `echo` | bool | 是否回显 prefix |
| `n` | int | 仅允许 1 |

### 4.2 `GET /v1/models`
返回配置中的逻辑模型 ID 列表（`object: "list"`），供插件自动发现。

### 4.3 `GET /health`
返回 `{"status":"ok","upstream":{"reachable":true,"latency_ms":12}}`，附该服务连通性探测（超时 2s，不阻塞主链路）。

---

## 5. 关键边界与稳定性

1. **上下文预算与截断**
   - `len(prefix)+len(suffix) > max_context_chars`（默认 16000）时：
     - `prefix` 保留**尾部** `max_context_chars * prefix_ratio`（默认 0.7）；
     - `suffix` 保留**头部** `max_context_chars * (1 - prefix_ratio)`；
     - 截断处插入 `# ... (truncated)` 提示，避免语法断裂造成模型困惑。
2. **客户端断连**
   - 监听 `asyncio.CancelledError` / `request.is_disconnected()`，立即 `aclose()` 服务端流，停止计费；本次不写采集数据。
3. **错误归一化**
   - 该服务返回 401/429/5xx 或超时 → 统一转 OpenAI 错误体：
     `{"error": {"message": "...", "type": "upstream_error", "code": "upstream_429"}}`，HTTP 状态码对齐（超时 504）。
4. **成对校验**
   - 该服务返回内容若以围栏开头但未闭合（模型截断），仅丢弃围栏首行，不丢弃正文。
5. **采集（可选）**
   - `collector.enabled: true` 时，成功补全后入队：
     `{"id","model","prefix","suffix","middle","finish_reason","latency_ms","created_at"}`
   - 后台协程批量写 JSONL，按 `rotate_mb` 轮转，队列满丢弃并计数告警，绝不影响主链路延迟。

---

## 6. 技术栈与目录结构

- Python 3.10+ / FastAPI / Uvicorn / Pydantic v2 / httpx / PyYAML / pytest + pytest-asyncio
- 桌面化：PyInstaller（`--windowed`，双平台矩阵构建）+ 内置静态管理页（纯 HTML/CSS/JS，无 Node 工具链）

```text
fim2chat/
├── app/
│   ├── __init__.py
│   ├── main.py              # FastAPI 入口与 /v1/completions、/v1/models、/health 路由
│   ├── config.py            # 配置加载 + 用户目录定位 + 首次生成 config.yaml
│   ├── paths.py             # 统一可写路径（用户目录），打包后禁止写安装目录
│   ├── schemas.py
│   ├── fim_parser.py
│   ├── prompt_builder.py
│   ├── upstream.py
│   ├── cleaner.py
│   ├── collector.py
│   ├── launcher.py          # 桌面入口：单实例 → 选端口 → 起 uvicorn → 开浏览器
│   ├── admin.py             # 管理页后端 /admin/api/*
│   └── web/
│       ├── index.html       # 管理页（PyInstaller 内置静态资源）
│       ├── app.js
│       └── style.css
├── packaging/
│   ├── fim2chat.spec        # PyInstaller 配置（双平台共用）
│   ├── build-win.ps1        # Windows 构建脚本
│   ├── build-mac.sh         # macOS 构建脚本（.app / 可选 dmg）
│   ├── icon.ico
│   └── icon.icns
├── tests/
│   ├── test_fim_parser.py
│   ├── test_prompt_builder.py
│   ├── test_cleaner.py
│   ├── test_admin.py
│   └── test_api.py
├── config.example.yaml
├── requirements.txt
├── requirements-dev.txt
├── pyproject.toml
└── README.md
```

### config.yaml 示意

首次启动自动在用户目录生成，打包后配置与数据都不落安装目录（安装目录常为只读）：

- Windows：`%APPDATA%\fim2chat\config.yaml`
- macOS：`~/Library/Application Support/fim2chat/config.yaml`

```yaml
server:
  host: 127.0.0.1        # 默认仅本机可补全；改 0.0.0.0 才对外（管理页仍限本机）
  port: 8000             # 可直接改；保存后自动重启并跳转，被占用时顺延 8001..8010

upstream:
  base_url: http://127.0.0.1:8001/v1
  api_key: env:UPSTREAM_API_KEY
  timeout_s: 60
  connect_timeout_s: 5

app:
  open_browser: true     # 双击启动后自动打开管理页
  single_instance: true  # 已在运行则只打开已有管理页

models:
  fim-default:
    upstream_model: qwen2.5-coder-32b-instruct
    prompt_style: xml_tags
    temperature: 0.1
    top_p: 0.95
    max_tokens_cap: 512
  deepseek-fim:
    upstream_model: deepseek-chat
    prompt_style: xml_tags
    temperature: 0.1
    max_tokens_cap: 512

fim_tokens:
  - name: qwen2.5-coder
    prefix: "<|fim_prefix|>"
    suffix: "<|fim_suffix|>"
    middle: "<|fim_middle|>"
  - name: deepseek-coder
    prefix: "<｜fim▁begin｜>"
    suffix: "<｜fim▁hole｜>"
    middle: "<｜fim▁end｜>"
  - name: codellama
    prefix: "<PRE> "
    suffix: " <SUF>"
    middle: " <MID>"
  - name: starcoder
    prefix: "<fim_prefix>"
    suffix: "<fim_suffix>"
    middle: "<fim_middle>"

context:
  max_context_chars: 16000
  prefix_ratio: 0.7

cleaner:
  strip_markdown_fences: true
  overlap_trim: true
  overlap_max_chars: 64
  leading_buffer_chars: 24
  tail_window_chars: 8

collector:
  enabled: false
  path: "~/fim2chat-data/fim.jsonl"   # 支持 ~ 展开
  rotate_mb: 100
  queue_max: 10000
```

---

## 7. 实施计划

1. **阶段一：解析与构造**
   `fim_parser.py`（三种入参模式 + 四类 Token）、`prompt_builder.py`（截断 + 参数映射 + messages），配套单测覆盖各家族样例。
2. **阶段二：清洗与代理主链路**
   `cleaner.py` 非流式清洗 + 流式三段状态机；`upstream.py` 异步非流式 / SSE 代理；打通 `/v1/completions`，验证断连回收与错误归一化。
3. **阶段三：采集与端到端验证**
   `collector.py` 异步落盘与轮转；用 mock 的 OpenAI /chat/completions 服务做端到端回归，校验 `echo`、`stream_options.include_usage`、`n=1` 限制等边界。
4. **阶段四：桌面化与分发**
   `launcher.py` + `admin.py` + `web/` 管理页；PyInstaller 双平台打包，产出 Windows 免安装 exe 与 macOS `.app`；冒烟覆盖「双击 → 开页 → 测补全 → 退出」全链路。

---

## 8. 双击可运行程序（桌面化）设计

目标：用户拿到一个文件（Windows `.exe`）或一个 `.app`，双击即用，不需要装 Python、不需要命令行。

### 8.1 启动链路（launcher.py）

```text
双击
  │
  ├─ 1. 初始化用户目录（config.yaml / logs/ / data/），不存在则写默认配置
  ├─ 2. 单实例检测（instance.lock + 本地端口探测）
  │      已在运行 → 直接打开浏览器后退出
  ├─ 3. 选定端口：配置端口占用则尝试 +1..+10，全部失败 → 原生错误对话框
  ├─ 4. 后台线程启动 uvicorn（不开终端窗口）
  ├─ 5. 轮询 /health 直到就绪（最多 10s）
  ├─ 6. webbrowser.open("http://127.0.0.1:<port>/") 打开管理页
  └─ 7. 主线程等待退出信号 → 优雅关闭连接池、flush 采集队列
```

关键点：

- **无控制台**：Windows 用 `--windowed` 打包（无黑框），macOS 用 `.app`；异常一律写日志文件。
- **关页不停服务**：关闭浏览器页面不影响 IDE 插件调用；退出入口在管理页「停止服务」按钮（或桌面快捷方式）。
- **单实例**：`instance.lock` 存 `{pid, port}`；二次双击只打开已有管理页，不起第二个进程。
- **崩溃可见**：顶层 `try/except` 写 `crash.log` 并弹原生对话框（Windows `ctypes.windll.user32.MessageBoxW`，macOS `osascript -e 'display dialog'`），避免「双击没反应」。
- **打包路径**：内置静态资源用 `sys._MEIPASS` 定位；所有可写路径统一走 `app/paths.py`。

### 8.2 管理页（/admin）

内置静态单页，默认仅本机访问。

| 区域 | 功能 | 接口 |
| :--- | :--- | :--- |
| 状态卡 | 运行状态、监听地址、该服务可达性、当前模型 | `GET /admin/api/status` |
| 配置编辑 | 读写 `config.yaml`，保存后热重载；改 `server` 段自动重启并把页面搬到新地址 | `GET/PUT /admin/api/config` |
| 测试补全 | 输入 prefix/suffix，直接看填充结果与耗时 | `POST /admin/api/test-completion` |
| 日志 | 尾部 200 行滚动，可开关自动刷新 | `GET /admin/api/logs?tail=200` |
| 数据 | 采集条数、文件路径与大小、开关采集 | `GET/POST /admin/api/collector` |
| 操作 | 重启 / 停止服务 | `POST /admin/api/restart`、`/admin/api/shutdown` |

#### 改端口 → 自动重启 → 自动跳转

监听地址（`server.host` / `server.port`）不能热改，保存后走完整重启链路：

1. `PUT /admin/api/config` 先写盘、热重载其余配置，返回 `need_restart: true` 与 `restart: {host, port, old_host, old_port, url}`；
2. 约 0.8 秒后（确保响应已写回浏览器）本进程启动新实例（`FIM2CHAT_RESTART_FROM` 传旧 pid）并退出；新实例等旧进程释放端口后按新配置监听，**不改端口时不会触发这条路径**；
3. 管理页收到 `restart` 后显示遮罩，每 400ms 跨端口轮询 `GET /health?probe=1`（该模式不 ping OpenAI 服务，且响应带 `Access-Control-Allow-Origin: *` 便于跨源读取）；
4. 只有当探测到的实例 `started_at` 晚于本次保存时刻才算数（防止跳到还没退出的旧进程），命中后 `location.replace` 到新地址；
5. 端口被占时启动器自动顺延，前端按 `port .. port+11` 逐个探测，跳到的始终是真实端口；30 秒未就绪则提示手动打开与重试。

安全默认：

- 默认 `host: 127.0.0.1`，不对外暴露。
- 即使用户改成 `0.0.0.0`，`/admin/*` 仍**强制**只接受回环来源（`request.client.host in {"127.0.0.1", "::1"}`），否则 403；同时校验 `Host` 头防 DNS rebinding。
- `PUT /admin/api/config` 先做 YAML 结构与字段白名单校验，写入前备份 `config.yaml.bak`；校验失败返回错误行号，原配置不受影响。

### 8.3 打包与分发

| 平台 | 产物 | 要点 |
| :--- | :--- | :--- |
| macOS arm64 | `dist/fim2chat-0.1.0-arm64.dmg`（18 MB，拖拽安装） | `bash packaging/build_macos.sh`；ad-hoc 签名；未公证需首次右键→打开 |
| macOS x86_64 / universal2 | 同上，文件名带对应架构 | `F2C_ARCH=x86_64` 或 `F2C_ARCH=universal2` |
| Windows amd64 | `dist/fim2chat/fim2chat.exe` | 必须在 Windows 上构建（PyInstaller 不支持交叉编译）：`pyinstaller packaging\fim2chat.spec` |

> 实测已改用 **onedir**：onefile 与 macOS `BUNDLE` 不兼容（PyInstaller 6.x 明确警告，v7 直接报错），且 onedir 冷启动远快于 onefile 的运行时解包。app 目录 36 MB，压成 DMG 后 18 MB。
>
> **构建校验**：`packaging/verify_macos.sh` 自检 13 项——产物存在、主程序/内嵌 Python/全部 Mach-O 架构一致、静态资源、签名与 bundle id、DMG 可挂载及内容、隔离 HOME 下启动−健康检查−停止全链路。
>
> **签名现状**：ad-hoc（`codesign --sign -`），通过 `codesign --verify --deep --strict` 但不满足 `spctl`，需用户首次右键打开。正式分发需 Apple Developer 账号换 Developer ID + `notarytool` 公证。

spec 关键项（`hiddenimports` 漏掉是打包最高频故障）：

```python
# packaging/fim2chat.spec 要点
a = Analysis(
    [str(ROOT / 'app' / 'launcher.py')],
    datas=[(str(ROOT / 'app' / 'web'), 'app/web')],
    hiddenimports=[
        'uvicorn.logging',
        'uvicorn.loops.auto',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.http.h11_impl',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.lifespan.on',
    ],
)
exe = EXE(..., console=False, exclude_binaries=True)
coll = COLLECT(exe, a.binaries, a.datas, name='fim2chat')
if IS_MAC:
    app = BUNDLE(coll, name='fim2chat.app', info_plist={'LSUIElement': '1'})
```

注意 `ROOT` 必须取 `Path(SPECPATH).resolve().parent`：spec 在 build 目录执行，直接相对写 `app/launcher.py` 会解析到 `packaging/app/launcher.py` 而报找不到。

- CI 用 GitHub Actions `windows-latest` + `macos-14` 矩阵构建，产物挂 Release。
- 发布物附 `config.example.yaml` 与一页快速开始；IDE 插件只需把 base_url 指向 `http://127.0.0.1:8000/v1`。

### 8.4 冒烟验收（双击即用标准）

1. 无 Python 的干净机器双击 → 10s 内自动打开管理页，状态卡显示「运行中 / 服务正常」。
2. 管理页「测试补全」返回非空中间代码，耗时显示合理。
3. IDE 插件补全可用（含流式）。
4. 再次双击 → 不重复起服务，直接打开已有管理页。
5. 端口 8000 被占用 → 自动改用 8001，管理页地址正确。
6. 点「停止服务」→ 进程完全退出（无残留），采集队列已 flush。
7. 写入非法 YAML → 保存被拒并给出错误行号，原配置不被破坏。

---

## 附录：与初版方案的差异

- 初版误将方向定为「Chat 请求 → FIM 服务」，与真实需求相反。
- 现版本方向：**对外 FIM（`/v1/completions`）→ 内部转 Chat（`/v1/chat/completions`）→ 回包再转回 FIM**。
- 新增 `cleaner.py` 作为核心难点（Chat 模型输出带解释/围栏），并给出流式状态机方案。
- 新增第 8 章：双击可运行程序的启动链路、管理页与双平台打包验收标准。

## 附录：实现与方案的偏差（落地后回提）

| 项 | 方案 | 实现 | 原因 |
| :--- | :--- | :--- | :--- |
| 打包模式 | onefile | **onedir** | onefile 与 macOS `BUNDLE` 不兼容，PyInstaller 6.x 已弃用警告 |
| 优雅停止 | 发 `SIGINT` | **置 `Server.should_exit`** | uvicorn 在后台线程运行时不安装信号处理器，发信号无效（实测 shutdown 无反应） |
| 管理页重启 | `os.execv` 原地替换 | **派生子进程 + 旧进程等待退出后自退** | `python -m` 启动时 `sys.argv` 丢失 `-m`，`execv` 会退化成启 REPL |
| 测试补全接口 | 走主链路 | 直接调该服务 + 清洗，返回 `raw_text` | 方便排查清洗规则本身是否过激 |
| 上下文截断 | 按字符预算 | 额外扣除截断标记自身长度 | 保证 `len(prefix)+len(suffix) <= max_context_chars` 严格成立 |

实测补充：
- 全量测试 83 项通过（含流式、清洗、错误映射、管理页、启动器）。
- 端到端实测：非流式/流式代理、三种入参模式、采集落盘、该服务挂掉返回 502、端口顺延、二次双击单实例、打包产物冷启动与管理页停止均正常。
- macOS 非交互环境（CI）下弹窗会阻塞，已加 `FIM2CHAT_NO_DIALOG` 环境变量跳过。

