# fim2chat

把 IDE 端发出的 OpenAI **FIM（Fill-In-the-Middle）** 请求，转成对 **OpenAI /chat/completions 服务**的 chat 调用（本地代理服务）。

```
IDE 插件 ──POST /v1/completions (prompt+suffix)──▶ fim2chat ──POST /v1/chat/completions──▶ 推理引擎
                          ◀── text_completion（已清洗）──        ◀── chat.completion ──
```

支持非流式与 SSE 流式，提供本机管理页、配置热重载、可选的 FIM 数据采集。

## 快速开始（开发）

```bash
uv venv .venv
uv pip install -e ".[dev]"
.venv/bin/python -m app.launcher      # 双击等价：起服务 + 自动开浏览器
```

服务默认监听 `127.0.0.1:8000`，管理页 <http://127.0.0.1:8000/admin>。

首次启动会在用户目录生成**带注释**的配置文件：
- macOS：`~/Library/Application Support/fim2chat/config.yaml`
- Windows：`%APPDATA%\fim2chat\config.yaml`
- Linux：`~/.local/share/fim2chat/config.yaml`

设置 `FIM2CHAT_HOME=/some/dir` 可把上述数据目录整体改到别处（便于测试或做成便携版）。

## 调用示例

显式 suffix：

```bash
curl -X POST http://127.0.0.1:8000/v1/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"fim-default","prompt":"def rotate(arr):\n","suffix":"\n    return result\n"}'
```

prompt 内嵌 FIM 特殊 Token（三种模板自动识别，见下）：

```bash
curl -X POST http://127.0.0.1:8000/v1/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"fim-default","prompt":"<|fim_prefix|>A<|fim_suffix|>B<|fim_middle|>"}'
```

流式：

```bash
curl -N -X POST http://127.0.0.1:8000/v1/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"fim-default","prompt":"p","suffix":"s","stream":true}'
```

## 三种入参模式（按优先级）

| 优先级 | 模式 | 触发条件 |
|---|---|---|
| 1 | `explicit_suffix` | 请求带非空 `suffix` 字段 |
| 2 | `embedded_tokens` | `prompt` 内含下表中的 FIM token 模板 |
| 3 | `continuation` | 都没有，退化为纯续写（suffix 为空） |

内置模板：

| 名称 | prefix | suffix | middle |
|---|---|---|---|
| `qwen2.5-coder` | `<\|fim_prefix\|>` | `<\|fim_suffix\|>` | `<\|fim_middle\|>` |
| `deepseek-coder` | `<\uff5cfim\u2581begin\uff5c>` | `<\uff5cfim\u2581hole\uff5c>` | `<\uff5cfim\u2581end\uff5c>` |
| `codellama` | `<PRE> ` | ` <SUF>` | ` <MID>` |
| `starcoder` | `<fim_prefix>` | `<fim_suffix>` | `<fim_middle>` |

> DeepSeek 的 token 含全角竖线 U+FF5C 与下划线 U+2581，源码中一律用 `\u` 转义书写。

## 配置

管理页可直接编辑并热应用。也可以手改 `config.yaml`：

> 管理页展示的内容就是从磁盘读到的原文，**注释会完整保留**；保存时也只覆写你编辑过的那份文本，不会重新序列化、不会丢注释。保存前会自动留一份 `config.yaml.bak`。

```yaml
server:
  host: 127.0.0.1
  port: 8000                     # 改这里保存后自动重启，页面会跳到新地址
upstream:
  base_url: http://127.0.0.1:8001/v1
  api_key: env:DOWNSTREAM_API_KEY   # 支持从环境变量读
  timeout_s: 60.0
models:
  fim-default:
    upstream_model: qwen2.5-coder-32b-instruct
    temperature: 0.1
    top_p: 0.95
    max_tokens_cap: 512
context:
  max_context_chars: 16000
  prefix_ratio: 0.7
cleaner:
  strip_markdown_fences: true
  overlap_trim: true
collector:
  enabled: false
  path: ~/fim2chat-data/fim.jsonl
```

`models` 里的键是**对外逻辑模型名**，`upstream_model` 是真正发给 OpenAI /chat/completions 服务的名字。请求未配置的模型名时，该名字直接透传。

## 输出清洗

Chat 模型爱加解释和 Markdown 围栏，本服务会：

1. 剥离 ` ```lang ` / ` ``` ` 围栏
2. 剥离泄漏的 `<middle>` / `<prefix>` / `<suffix>` 标签
3. 裁掉与 prefix 尾部、suffix 头部的重复片段（防拼接后重复代码行）
4. 流式同样生效（三段状态机：首部判定 → 滑窗下发 → 收尾裁剪），保证流式与非流式结果一致

## 测试

```bash
.venv/bin/python -m pytest -q
```

## 打包成 macOS 安装包（.dmg）

```bash
uv pip install -e ".[build]"
bash packaging/build_macos.sh      # 默认 arm64（Apple Silicon）
bash packaging/verify_macos.sh     # 可选：全项自检
```

产物在 `dist/`：

| 文件 | 说明 |
|---|---|
| `fim2chat.app` | 应用包本体 |
| `fim2chat-0.1.0-arm64.dmg` | 分发包，约 18 MB，拖拽安装 |

出 Intel 包：`F2C_ARCH=x86_64 bash packaging/build_macos.sh`；
出通用包：`F2C_ARCH=universal2 bash packaging/build_macos.sh`（体积翻倍）。

DMG 内含：`fim2chat.app` + `Applications` 快捷方式 + `请先读我.txt`（写明首次需右键打开）。

### 关于 Gatekeeper

产物使用 **ad-hoc 签名**（`codesign --sign -`），已通过 `codesign --verify --deep --strict`，
但没有苹果公证（notarization），`spctl` 会拒绝。用户首次打开方式：

1. 在「应用程序」里 **右键 fim2chat → 打开 → 再点「打开」**（只需一次）
2. 或执行 `xattr -dr com.apple.quarantine /Applications/fim2chat.app`

要做正式分发（双击即开）需要 Apple Developer 账号，在 `build_macos.sh` 里换成
Developer ID 证书签名 + `notarytool` 公证即可。

### 自检项

`verify_macos.sh` 覆盖：产物存在、主程序/内嵌 Python/全部 Mach-O 架构一致、
管理页静态资源、签名有效性与 bundle id、DMG 可挂载及内容完整、
隔离 HOME 下启动 8899 端口 → `/health` 200 → `/admin` 200 → 停止后端口释放。

## 打包成 Windows 安装包

PyInstaller **不支持交叉编译**，Windows 包必须在 Windows 上构建。
在同一仓库的 Windows 机器上执行：

```bat
uv venv .venv && .venv\Scripts\activate
uv pip install -e ".[build]"
pyinstaller packaging\fim2chat.spec --noconfirm
```

产物：`dist\fim2chat\fim2chat.exe`（含依赖目录）。spec 中窗口模式已关闭控制台，
`target_arch` 在 Windows 上为 `None`（跟随本机 Python，amd64 Python 即出 amd64 包）。
若要单文件分发，把 spec 里的 `EXE(... exclude_binaries=True)` + `COLLECT(...)`
改回 `EXE(... a.binaries, a.datas ...)` 即可（onefile），代价是首启慢 1–2 秒。

## 接入 Zed（edit predictions）

Zed 的 `api_url` 是**完整 endpoint**，它不会自动补 `/v1/completions`，必须写全：

```json
{
  "edit_predictions": {
    "provider": "open_ai_compatible_api",
    "open_ai_compatible_api": {
      "api_url": "http://127.0.0.1:8000/v1/completions",
      "model": "fim-default",
      "prompt_format": "qwen",
      "max_output_tokens": 64,
      "prediction_debounce": 250
    }
  }
}
```

`prompt_format` 决定 Zed 把上下文序列化成什么形状，`qwen` 对应
`<|fim_prefix|>…<|fim_suffix|>…<|fim_middle|>`，正好是本服务默认能识别的模板之一。

排查方法：Zed 侧看 `~/Library/Logs/Zed/Zed.log`，本服务侧看管理页日志。
典型错误：

| 错误 | 含义 | 修法 |
|---|---|---|
| `404 Not Found` | 地址指向了不存在的路径 | 确认结尾是 `/v1/completions` |
| `405 Method Not Allowed` | 少了 `/v1/completions`，POST 打到了根路径 | 把路径写全 |

## 管理页

`http://127.0.0.1:<port>/admin` 可查看运行状态、OpenAI /chat/completions 服务连通性与延迟、发测试补全、在线编辑配置（保存即热应用，改 `server` 段会自动重启并把页面搬到新地址，失败回显行号）、查看请求日志、开关数据采集、停止/重启服务。

管理接口仅回环可访问：既校验 `request.client.host`，也校验 `Host` 头属于 `127.0.0.1`/`::1`/`localhost`（防 DNS rebinding）。

## 目录结构

```
app/
  launcher.py      双击入口：日志/单实例/端口顺延/起 uvicorn/开浏览器
  main.py          FastAPI 应用与 /v1/completions 主链路
  admin.py         管理页后端（仅回环可访问）
  runtime.py       运行时状态（配置热重载、日志环形缓冲）
  lifecycle.py     进程内优雅停止/重启
  config.py        配置模型与加载
  schemas.py       OpenAI 请求/响应模型
  fim_parser.py    FIM 入参拆解（三种模式）
  prompt_builder.py 截断 + prompt 组装 + 参数映射
  cleaner.py       输出清洗（含流式状态机）
  upstream.py      OpenAI /chat/completions 服务客户端
  collector.py     FIM 数据异步采集
  paths.py         跨平台可写路径
  web/admin.html   管理页
tests/             83 项单元 + 集成测试
packaging/
  fim2chat.spec    PyInstaller 配置（F2C_ARCH 控制架构）
  build_macos.sh   一键出 .app + .dmg
  verify_macos.sh  产物全项自检
```
