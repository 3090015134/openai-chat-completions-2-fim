# Copilot Lite

一个 GitHub Copilot 风格的 VSCode AI 代码补全插件：**行内补全（ghost text）**、多候选切换、上下文感知、FIM 支持、自定义模型与请求模板。

不依赖任何官方 SDK，只用标准 `InlineCompletionItemProvider` API，支持任意 OpenAI 兼容服务（OpenAI / DeepSeek / OpenRouter / vLLM / LM Studio / Ollama / 自建网关）。

---

## 功能

| 能力 | 说明 |
| --- | --- |
| 行内 ghost text 补全 | 输入时自动触发，`Tab` 接受 |
| 多行 / 单行补全 | `copilotLite.mode` 控制，auto 由模型决定 |
| 多候选 | `numberOfSuggestions > 1` 时用 `Alt+]` / `Alt+[` 切换 |
| 逐词接受 | 按 `Ctrl+→` 逐词接受（Copilot 同款体验） |
| 手动触发 | `Alt+\` 或右键菜单 |
| Inline Chat | `Ctrl+I` / `Cmd+I`，在光标处按指令生成或改写代码 |
| 上下文感知 | 光标前后文 + 同目录已打开文件 + 当前文件相似片段 |
| FIM 协议 | 支持 StarCoder / DeepSeek FIM / CodeQwen 等补全专用模型 |
| 完全自定义请求 | 自定义 URL / 请求头 / JSON 请求体模板 / 响应路径 |
| 请求优化 | 防抖、可取消、LRU 缓存、in-flight 合并 |
| 状态栏 | 显示耗时 / 缓存命中 / 错误，点击打开菜单 |
| 安全 | API Key 存于 VSCode SecretStorage，或 `${env:VAR}` 环境变量 |

---

## 快速开始

```bash
npm install
npm run build     # 或 npm run watch
```

### 启动调试

1. 用 VSCode 打开本目录
2. 按 `F5`（或「运行 → 启动调试」，配置名 **运行插件**）
3. 会弹出一个「扩展开发主机」窗口
4. 在该窗口打开 `sample/demo.js`，输入代码后停顿即可看到灰色补全建议

> 调试配置在 `.vscode/launch.json`，`preLaunchTask` 会自动执行 `npm: build`。
> 改动源码后：watch 模式下只需在扩展宿主窗口按 `Ctrl+R` 重载。

### 打包安装

```bash
npx @vscode/vsce package
code --install-extension copilot-lite-0.1.0.vsix
```

---

## 配置模型

### 方式一：OpenAI 兼容接口

`settings.json`：

```json
{
  "copilotLite.provider": "openai",
  "copilotLite.baseUrl": "https://api.deepseek.com/v1",
  "copilotLite.model": "deepseek-chat",
  "copilotLite.apiMode": "chat"
}
```

然后执行命令 **Copilot Lite: 设置 API Key**（存进加密存储，不落明文配置）。

也可以直接写环境变量引用：

```json
{ "copilotLite.apiKey": "${env:DEEPSEEK_API_KEY}" }
```

### 方式二：Ollama 本地模型

```json
{
  "copilotLite.provider": "ollama",
  "copilotLite.baseUrl": "http://localhost:11434",
  "copilotLite.model": "qwen2.5-coder:7b"
}
```

插件会自动补上 `/v1` 走 OpenAI 兼容层。

### 方式三：FIM 补全专用模型

```json
{
  "copilotLite.provider": "openai",
  "copilotLite.baseUrl": "http://localhost:8000/v1",
  "copilotLite.model": "deepseek-coder-v2",
  "copilotLite.apiMode": "fim",
  "copilotLite.fimTemplate": "<|fim_begin|>{prefix}<|fim_hole|>{suffix}<|fim_end|><|fim_middle|>"
}
```

常见模板：

| 模型 | 模板 |
| --- | --- |
| StarCoder / CodeLlama | `<fim_prefix>{prefix}<fim_suffix>{suffix}<fim_middle>` |
| DeepSeek Coder | `<|fim_begin|>{prefix}<|fim_hole|>{suffix}<|fim_end|><|fim_middle|>` |
| Qwen 2.5 Coder | `<|fim_prefix|>{prefix}<|fim_suffix|>{suffix}<|fim_middle|>` |

### 方式四：完全自定义

```json
{
  "copilotLite.provider": "custom",
  "copilotLite.customUrl": "https://my-gateway.example.com/complete",
  "copilotLite.customHeaders": { "X-Team": "fe" },
  "copilotLite.customBody": "{\"model\":\"{{model}}\",\"code\":\"{{prefix}}\",\"after\":\"{{suffix}}\",\"max_tokens\":{{maxTokens}}}",
  "copilotLite.customResponsePath": "data.completion"
}
```

可用占位符：`{{model}}` `{{prompt}}` `{{system}}` `{{user}}` `{{prefix}}` `{{suffix}}` `{{maxTokens}}` `{{temperature}}`。

---

### 方式五：本地 fim2chat 代理（无 API Key）

类似 `fim2chat` 这类本地代理只暴露 `/v1/completions`（FIM 接口），没有 `/v1/chat/completions`，也不需要密钥：

```json
{
  "copilotLite.provider": "openai",
  "copilotLite.baseUrl": "http://127.0.0.1:9001/v1",
  "copilotLite.apiKey": "",
  "copilotLite.model": "fim-default",
  "copilotLite.apiMode": "fim",
  "copilotLite.fimTemplate": "<|fim_prefix|>{prefix}<|fim_suffix|>{suffix}<|fim_middle|>",
  "copilotLite.requestTimeoutMs": 60000,
  "copilotLite.debounceMs": 400,
  "copilotLite.maxTokens": 256
}
```

要点：

- `baseUrl` 要写到 `/v1`，**不是**管理页 `http://127.0.0.1:9001/admin`
- `apiKey` 留空即可，本地地址不会被校验拦截
- `apiMode` 必须是 `fim` 或 `completions`，因为该服务没有 chat 接口
- 上游模型较慢时（5s 左右），把 `requestTimeoutMs` 调大、`debounceMs` 调大，避免请求被频繁打断

---

## 主要配置项

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `copilotLite.enabled` | `true` | 总开关 |
| `copilotLite.provider` | `openai` | `openai` / `ollama` / `custom` |
| `copilotLite.apiMode` | `chat` | `chat` / `completions` / `fim` |
| `copilotLite.mode` | `auto` | `auto` / `single` / `multi` |
| `copilotLite.numberOfSuggestions` | `1` | 候选数量 1–5 |
| `copilotLite.debounceMs` | `150` | 自动触发防抖 |
| `copilotLite.maxTokens` | `128` | 补全长度上限 |
| `copilotLite.temperature` | `0.1` | 建议 0–0.3 |
| `copilotLite.prefixLines` / `suffixLines` | `150` / `80` | 上下文行数 |
| `copilotLite.contextFiles` | `2` | 引用其他已打开文件数 |
| `copilotLite.similarSnippets` | `2` | 当前文件相似片段数 |
| `copilotLite.excludeGlobs` | `[]` | 例如 `**/*.min.js` |
| `copilotLite.debug` | `false` | 输出面板打印请求日志 |
| `copilotLite.inlineChatModel` | `""` | Inline Chat 专用模型（同 Zed 的 `inline_assistant_model`），空则复用 `model` |
| `copilotLite.inlineChatMaxTokens` | `512` | Inline Chat 输出上限（改写整段需要更大预算） |

---

## 命令

| 命令 | 说明 |
| --- | --- |
| `Copilot Lite: 启用/禁用补全` | 快速开关 |
| `Copilot Lite: 手动触发补全` | 等同 `Alt+\` |
| `Copilot Lite: Inline Chat（生成/修改代码）` | 等同 `Ctrl+I` / `Cmd+I` |
| `Copilot Lite: 切换模型` | 从 `copilotLite.models` 选择 |
| `Copilot Lite: 设置 API Key` | 写入 SecretStorage |
| `Copilot Lite: 打开设置面板` | 可视化设置界面（推荐） |
| `Copilot Lite: 打开 settings.json` | 原生设置页 / JSON 编辑 |
| `Copilot Lite: 显示菜单` | 状态栏点击入口 |

---

## 快捷键

| 键 | 行为 |
| --- | --- |
| `Tab` | 接受整条补全 |
| `Ctrl+→` | 逐词接受 |
| `Alt+]` / `Alt+[` | 下一条 / 上一条候选 |
| `Alt+\` | 手动触发 |
| `Ctrl+I` / `Cmd+I` | Inline Chat：输入指令生成/改写代码 |
| `Esc` | 关闭建议 |

---

## 目录结构

```
src/
├── extension.ts          激活入口、命令注册
├── types.ts              类型与常量
├── config.ts             配置读取、校验、环境变量解析
├── context.ts            光标上下文、相关文件、相似片段检索
├── prompt.ts             prompt 拼装、FIM 模板、输出清洗
├── completion/provider.ts  InlineCompletionItemProvider
├── model/client.ts       多提供商请求、缓存、取消
├── inline/
│   ├── chat.ts          Inline Chat：输入指令 → 生成/改写 → ghost text
│   └── pending.ts       生成结果与 provider 之间的中转队列
└── ui/
    ├── statusBar.ts      状态栏
    ├── menu.ts           快捷菜单
    ├── settingsPanel.ts  可视化设置面板（Webview）
    └── settingsBridge.ts 面板与 VSCode 配置之间的读写桥接
```

---

## 可视化设置

按 `Ctrl+Shift+P` 执行 **Copilot Lite: 打开设置面板**，或在状态栏菜单、编辑器右键菜单里点「设置面板」。

- 左侧 7 个分组：连接 / 补全 / 上下文 / Inline Chat / 过滤 / 自定义请求 / 高级，覆盖全部 30 个配置项。
- 改动后点底部 **保存** 写入 `settings.json`；**测试连接** 会用当前表单里未保存的值发一个真实小请求，返回耗时与模型输出；**重置** 回到上次读取的值。
- API Key 单独走 `SecretStorage`（不写明文）：输入后点「保存密钥」，留空不修改；旁边徽标显示已配置 / 未配置。
- 「高级」分组里有「打开 settings.json」按钮；命令面板另有 **Copilot Lite: 打开 settings.json** 打开原生设置页。

---

## Inline Chat（内联聊天）

在编辑器内按 `Ctrl+I`（macOS 为 `Cmd+I`）唤起输入框，用自然语言让 AI 生成或改写代码，
效果对齐 Zed 的 inline assistant / Copilot 的 inline chat。

| 场景 | 行为 |
| --- | --- |
| 光标处无选区 | 按指令生成新代码，以 ghost text 显示，`Tab` 接受 |
| 选中单行 | 改写该行，以 ghost text 显示，`Tab` 接受 |
| 选中多行 | 改写整段并直接应用，弹出「撤销」按钮 |

### 独立模型

`copilotLite.inlineChatModel` 对应 Zed 的 `inline_assistant_model`：

```json
{
  "copilotLite.inlineChatModel": "deepseek-v4.1-flash-free",
  "copilotLite.inlineChatMaxTokens": 1024
}
```

留空则复用 `copilotLite.model`。改写整段代码的输出比补全长，
`inlineChatMaxTokens` 建议至少 512。

### 接口兼容

- `apiMode: chat` — 用 `/chat/completions`；若服务端返回 404/405，自动回退到 `/completions`
- `apiMode: completions` / `fim` — 直接把整段指令作为 prompt 发给 `/completions`
- `provider: custom` — 走 `customUrl` + `customBody` 模板，可用 `{{user}}` / `{{system}}` 占位

输出会自动清洗：去掉 markdown 围栏、`Here's the code:` 之类的前言。

---

## 排错

打开输出面板选择 **Copilot Lite** 通道：

- `request ok in 320ms, 1 suggestion(s)` — 正常
- `HTTP 401` — API Key 无效
- `请求超时` — 调大 `copilotLite.requestTimeoutMs`
- 无任何输出 — 检查 `copilotLite.enabled` 与 `editor.inlineSuggest.enabled`

## License

MIT
