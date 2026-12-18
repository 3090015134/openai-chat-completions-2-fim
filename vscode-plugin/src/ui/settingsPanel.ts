import * as vscode from 'vscode';
import { CONFIG_SECTION } from '../types';

/** 分组定义 */
export interface GroupDef {
  id: string;
  label: string;
  hint: string;
}

/** 字段定义（序列化后传给 webview 渲染） */
export interface FieldDef {
  key: string;
  label: string;
  type: 'string' | 'number' | 'boolean' | 'select' | 'array' | 'json' | 'secret';
  group: string;
  description?: string;
  placeholder?: string;
  options?: { value: string; label: string }[];
  min?: number;
  max?: number;
  step?: number;
  rows?: number;
  /** 条件显示：依赖其他字段的当前值 */
  when?: { key: string; in?: string[]; notIn?: string[]; isTrue?: boolean };
}

export const GROUPS: GroupDef[] = [
  { id: 'connection', label: '连接', hint: '提供商、地址与模型' },
  { id: 'completion', label: '补全', hint: '触发方式与生成参数' },
  { id: 'context', label: '上下文', hint: '送进模型的代码范围' },
  { id: 'inlineChat', label: 'Inline Chat', hint: 'Ctrl+I 生成/改写' },
  { id: 'filter', label: '过滤', hint: '哪些文件不补全' },
  { id: 'custom', label: '自定义请求', hint: 'custom 提供商的模板' },
  { id: 'advanced', label: '高级', hint: 'FIM 模板与调试' },
];

export const FIELDS: FieldDef[] = [
  // ---------- 连接 ----------
  {
    key: 'enabled',
    label: '启用补全',
    type: 'boolean',
    group: 'connection',
    description: '关闭后不再请求模型，状态栏会变灰。',
  },
  {
    key: 'provider',
    label: '提供商',
    type: 'select',
    group: 'connection',
    description: 'openai 兼容任意 OpenAI 协议服务；ollama 走本地默认地址。',
    options: [
      { value: 'openai', label: 'OpenAI 兼容' },
      { value: 'ollama', label: 'Ollama 本地' },
      { value: 'custom', label: '完全自定义' },
    ],
  },
  {
    key: 'baseUrl',
    label: '服务地址',
    type: 'string',
    group: 'connection',
    placeholder: 'https://api.openai.com/v1',
    description: '包含 /v1 等路径前缀，末尾不要带 /。',
    when: { key: 'provider', in: ['openai', 'ollama'] },
  },
  {
    key: 'apiKey',
    label: 'API Key',
    type: 'secret',
    group: 'connection',
    description: '保存在 VSCode 加密存储中，不会写入 settings.json。',
    when: { key: 'provider', in: ['openai', 'ollama'] },
  },
  {
    key: 'model',
    label: '补全模型',
    type: 'string',
    group: 'connection',
    placeholder: 'gpt-4o-mini',
    description: '补全请求使用的模型名称。',
  },
  {
    key: 'models',
    label: '候选模型列表',
    type: 'array',
    group: 'connection',
    rows: 4,
    description: '每行一个，「切换模型」命令会从这里选择。',
  },
  {
    key: 'apiMode',
    label: '请求协议',
    type: 'select',
    group: 'connection',
    description: 'FIM 训练过的补全模型选「FIM」效果最好。',
    options: [
      { value: 'chat', label: 'Chat Completions' },
      { value: 'completions', label: 'Completions' },
      { value: 'fim', label: 'FIM 补全专用' },
    ],
    when: { key: 'provider', notIn: ['custom'] },
  },

  // ---------- 补全 ----------
  {
    key: 'mode',
    label: '补全粒度',
    type: 'select',
    group: 'completion',
    description: 'auto 让模型自己决定单行还是多行。',
    options: [
      { value: 'auto', label: '自动' },
      { value: 'single', label: '仅单行' },
      { value: 'multi', label: '允许多行' },
    ],
  },
  {
    key: 'maxTokens',
    label: '最大 token 数',
    type: 'number',
    group: 'completion',
    min: 8,
    max: 4096,
    step: 8,
    description: '单次补全的长度上限。多行补全建议 256 以上。',
  },
  {
    key: 'temperature',
    label: '温度',
    type: 'number',
    group: 'completion',
    min: 0,
    max: 2,
    step: 0.05,
    description: '补全场景建议 0 ~ 0.3，越低越稳定。',
  },
  {
    key: 'numberOfSuggestions',
    label: '候选数量',
    type: 'number',
    group: 'completion',
    min: 1,
    max: 5,
    step: 1,
    description: '大于 1 时可用 Alt+] / Alt+[ 切换候选。',
  },
  {
    key: 'debounceMs',
    label: '防抖延迟（毫秒）',
    type: 'number',
    group: 'completion',
    min: 0,
    max: 2000,
    step: 10,
    description: '停止输入多久后自动请求，越大越省请求。',
  },
  {
    key: 'requestTimeoutMs',
    label: '请求超时（毫秒）',
    type: 'number',
    group: 'completion',
    min: 500,
    max: 120000,
    step: 500,
    description: '本地大模型较慢时调大。',
  },
  {
    key: 'cacheEnabled',
    label: '启用结果缓存',
    type: 'boolean',
    group: 'completion',
    description: '相同上下文直接复用上次结果，减少重复请求。',
  },

  // ---------- 上下文 ----------
  {
    key: 'prefixLines',
    label: '光标前行数',
    type: 'number',
    group: 'context',
    min: 10,
    max: 2000,
    step: 10,
  },
  {
    key: 'suffixLines',
    label: '光标后行数',
    type: 'number',
    group: 'context',
    min: 0,
    max: 2000,
    step: 10,
    description: 'FIM 模型需要后缀才能正确补全中间内容。',
  },
  {
    key: 'maxPrefixChars',
    label: '前缀字符上限',
    type: 'number',
    group: 'context',
    min: 500,
    max: 100000,
    step: 500,
  },
  {
    key: 'maxSuffixChars',
    label: '后缀字符上限',
    type: 'number',
    group: 'context',
    min: 0,
    max: 100000,
    step: 500,
  },
  {
    key: 'contextFiles',
    label: '引用其他文件数',
    type: 'number',
    group: 'context',
    min: 0,
    max: 10,
    step: 1,
    description: '从已打开的同语言文件里取相似片段，0 关闭。',
  },
  {
    key: 'similarSnippets',
    label: '相似片段数',
    type: 'number',
    group: 'context',
    min: 0,
    max: 5,
    step: 1,
    description: '从当前文件里检索结构相似的代码，0 关闭。',
  },

  // ---------- Inline Chat ----------
  {
    key: 'inlineChatModel',
    label: 'Inline Chat 模型',
    type: 'string',
    group: 'inlineChat',
    placeholder: '留空则复用补全模型',
    description: '对应 Zed 的 inline_assistant_model。',
  },
  {
    key: 'inlineChatMaxTokens',
    label: 'Inline Chat 输出上限',
    type: 'number',
    group: 'inlineChat',
    min: 16,
    max: 8192,
    step: 64,
    description: '改写整段代码需要比补全更大的预算，建议 ≥ 512。',
  },

  // ---------- 过滤 ----------
  {
    key: 'excludeLanguages',
    label: '排除语言',
    type: 'array',
    group: 'filter',
    rows: 4,
    placeholder: 'markdown\nplaintext',
    description: '每行一个语言 ID，例如 markdown、plaintext。',
  },
  {
    key: 'excludeGlobs',
    label: '排除文件',
    type: 'array',
    group: 'filter',
    rows: 4,
    placeholder: '**/*.min.js\n**/dist/**',
    description: '每行一个 glob 模式。',
  },

  // ---------- 自定义请求 ----------
  {
    key: 'customUrl',
    label: '请求 URL',
    type: 'string',
    group: 'custom',
    placeholder: 'https://example.com/api/complete',
    description: '留空则使用服务地址 + 接口路径。',
    when: { key: 'provider', in: ['custom'] },
  },
  {
    key: 'customHeaders',
    label: '附加请求头',
    type: 'json',
    group: 'custom',
    rows: 5,
    placeholder: '{ "X-Api-Key": "..." }',
    description: 'JSON 对象，会合并到每个请求的 headers。',
    when: { key: 'provider', in: ['custom'] },
  },
  {
    key: 'customBody',
    label: '请求体模板',
    type: 'json',
    group: 'custom',
    rows: 8,
    placeholder: '{\n  "model": "{{model}}",\n  "prompt": "{{prompt}}"\n}',
    description: '可用占位符 {{model}} {{prompt}} {{system}} {{user}} {{prefix}} {{suffix}}。',
    when: { key: 'provider', in: ['custom'] },
  },
  {
    key: 'customResponsePath',
    label: '响应文本路径',
    type: 'string',
    group: 'custom',
    placeholder: 'choices[0].text',
    description: '从响应 JSON 里取补全文本的路径。',
    when: { key: 'provider', in: ['custom'] },
  },

  // ---------- 高级 ----------
  {
    key: 'fimTemplate',
    label: 'FIM 模板',
    type: 'string',
    group: 'advanced',
    placeholder: '<|fim_prefix|>{prefix}<|fim_suffix|>{suffix}<|fim_middle|>',
    description: '占位符：{prefix} {suffix} {language} {filename}。',
    when: { key: 'apiMode', in: ['fim'] },
  },
  {
    key: 'debug',
    label: '调试日志',
    type: 'boolean',
    group: 'advanced',
    description: '在输出面板打印完整请求与响应，排查问题用。',
  },
];

/** 所有可保存的键（不含 secret） */
export const ALL_KEYS = FIELDS.filter((f) => f.type !== 'secret').map((f) => f.key);

/** 面板依赖，由扩展侧注入 */
export interface SettingsDeps {
  readValues: () => Record<string, unknown>;
  isApiKeySet: () => Promise<boolean>;
  save: (values: Record<string, unknown>) => Promise<void>;
  saveApiKey: (key: string) => Promise<void>;
  clearApiKey: () => Promise<void>;
  test: (values: Record<string, unknown>) => Promise<{ ok: boolean; message: string }>;
  log: (msg: string) => void;
}

type InboundMessage =
  | { type: 'ready' }
  | { type: 'save'; values: Record<string, unknown> }
  | { type: 'test'; values: Record<string, unknown> }
  | { type: 'saveApiKey'; value: string }
  | { type: 'clearApiKey' }
  | { type: 'openJson' };

/** 可视化设置面板 */
export class SettingsPanel {
  private static current: SettingsPanel | undefined;

  static show(deps: SettingsDeps): void {
    if (SettingsPanel.current) {
      SettingsPanel.current.panel.reveal();
      return;
    }
    SettingsPanel.current = new SettingsPanel(deps);
  }

  private readonly panel: vscode.WebviewPanel;
  private readonly disposables: vscode.Disposable[] = [];
  private apiKeySet = false;
  private disposed = false;

  private constructor(private readonly deps: SettingsDeps) {
    this.panel = vscode.window.createWebviewPanel(
      'copilotLite.settings',
      'Copilot Lite 设置',
      vscode.ViewColumn.One,
      {
        enableScripts: true,
        retainContextWhenHidden: true,
        localResourceRoots: [],
      }
    );

    this.panel.webview.html = renderHtml(this.panel.webview);

    this.panel.onDidDispose(
      () => {
        SettingsPanel.current = undefined;
        this.dispose();
      },
      null,
      this.disposables
    );

    this.panel.webview.onDidReceiveMessage(
      (msg: InboundMessage) => void this.handle(msg),
      null,
      this.disposables
    );

    this.panel.iconPath = new vscode.ThemeIcon('sparkle');
  }

  private async handle(msg: InboundMessage): Promise<void> {
    const post = (m: unknown) => void this.panel.webview.postMessage(m);

    try {
      switch (msg.type) {
        case 'ready': {
          this.apiKeySet = await this.deps.isApiKeySet();
          post({
            type: 'init',
            groups: GROUPS,
            fields: FIELDS,
            values: this.deps.readValues(),
            apiKeySet: this.apiKeySet,
          });
          break;
        }

        case 'save': {
          await this.deps.save(msg.values);
          // 回传权威值：面板用它更新本地状态，避免切分组后显示旧值
          post({ type: 'saved', message: '设置已保存', values: this.deps.readValues() });
          this.deps.log('设置面板：配置已保存');
          break;
        }

        case 'test': {
          post({ type: 'testing' });
          const result = await this.deps.test(msg.values);
          post({ type: 'testResult', ...result });
          this.deps.log(`设置面板：连接测试 ${result.ok ? '成功' : '失败'} — ${result.message}`);
          break;
        }

        case 'saveApiKey': {
          if (!msg.value.trim()) {
            post({ type: 'toast', kind: 'warn', message: 'API Key 不能为空' });
            break;
          }
          await this.deps.saveApiKey(msg.value.trim());
          this.apiKeySet = true;
          post({ type: 'apiKeyState', set: true, message: 'API Key 已保存' });
          break;
        }

        case 'clearApiKey': {
          await this.deps.clearApiKey();
          this.apiKeySet = false;
          post({ type: 'apiKeyState', set: false, message: 'API Key 已清除' });
          break;
        }

        case 'openJson': {
          await vscode.commands.executeCommand(
            'workbench.action.openSettings',
            CONFIG_SECTION
          );
          break;
        }
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      post({ type: 'toast', kind: 'error', message });
      this.deps.log(`设置面板错误: ${message}`);
    }
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    while (this.disposables.length) this.disposables.pop()?.dispose();
    this.panel.dispose();
  }
}

/** 生成 webview HTML。脚本内不使用模板字符串，避免与 TS 模板冲突 */
function renderHtml(webview: vscode.Webview): string {
  const nonce = createNonce();
  const csp = [
    `default-src 'none'`,
    `style-src ${webview.cspSource} 'unsafe-inline'`,
    `script-src 'nonce-${nonce}'`,
    `img-src ${webview.cspSource} data:`,
  ].join('; ');

  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Copilot Lite 设置</title>
<style>
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0; height: 100%;
    font-family: var(--vscode-font-family);
    font-size: var(--vscode-font-size, 13px);
    color: var(--vscode-foreground);
    background: var(--vscode-editor-background);
  }
  body { display: flex; flex-direction: column; overflow: hidden; }

  header {
    padding: 14px 20px;
    border-bottom: 1px solid var(--vscode-panel-border, rgba(128,128,128,.28));
    display: flex; align-items: baseline; gap: 10px; flex: 0 0 auto;
  }
  header h1 { font-size: 15px; font-weight: 600; margin: 0; }
  header .sub { font-size: 11.5px; color: var(--vscode-descriptionForeground); }

  main { display: flex; flex: 1 1 auto; min-height: 0; }

  nav {
    width: 190px; flex: 0 0 190px; padding: 10px 8px;
    border-right: 1px solid var(--vscode-panel-border, rgba(128,128,128,.28));
    overflow-y: auto;
  }
  nav button {
    display: block; width: 100%; text-align: left;
    background: transparent; border: none; border-radius: 5px;
    color: var(--vscode-foreground); cursor: pointer;
    padding: 7px 10px; margin-bottom: 2px;
    font-family: inherit; font-size: 12.5px;
  }
  nav button:hover { background: var(--vscode-list-hoverBackground); }
  nav button.active {
    background: var(--vscode-list-activeSelectionBackground);
    color: var(--vscode-list-activeSelectionForeground);
  }
  nav button .hint {
    display: block; font-size: 10.5px; opacity: .62; margin-top: 2px;
  }

  section {
    flex: 1 1 auto; overflow-y: auto; padding: 18px 22px 90px;
    min-width: 0;
  }
  section[hidden] { display: none; }
  section > .title { font-size: 13px; font-weight: 600; margin-bottom: 14px; }

  .card {
    border: 1px solid var(--vscode-panel-border, rgba(128,128,128,.28));
    border-radius: 6px; padding: 14px 16px; margin-bottom: 12px;
    background: var(--vscode-editorWidget-background, transparent);
  }

  .row { display: grid; grid-template-columns: 190px 1fr; gap: 12px 16px; align-items: start; }
  .row + .row { margin-top: 14px; }
  @media (max-width: 620px) { .row { grid-template-columns: 1fr; gap: 6px; } }

  label.lbl { font-size: 12.5px; padding-top: 5px; line-height: 1.4; }
  .ctl { min-width: 0; }
  .desc {
    font-size: 11px; color: var(--vscode-descriptionForeground);
    margin-top: 5px; line-height: 1.5;
  }

  input[type=text], input[type=number], input[type=password], select, textarea {
    width: 100%; padding: 6px 8px;
    background: var(--vscode-input-background);
    color: var(--vscode-input-foreground);
    border: 1px solid var(--vscode-input-border, transparent);
    border-radius: 3px; outline: none;
    font-family: inherit; font-size: 12.5px;
  }
  input[type=number] { max-width: 160px; }
  textarea { resize: vertical; line-height: 1.5; font-family: var(--vscode-editor-font-family, monospace); font-size: 12px; }
  input:focus, select:focus, textarea:focus { border-color: var(--vscode-focusBorder); }
  input::placeholder, textarea::placeholder { color: var(--vscode-input-placeholderForeground); }
  select { cursor: pointer; }

  .check { display: flex; align-items: center; gap: 8px; cursor: pointer; padding-top: 3px; }
  .check input { width: 15px; height: 15px; cursor: pointer; accent-color: var(--vscode-button-background); margin: 0; }
  .check span { font-size: 12.5px; }

  .inline { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .inline input { flex: 1 1 220px; }

  button.btn {
    padding: 6px 14px; border-radius: 3px; cursor: pointer;
    border: 1px solid transparent; font-family: inherit; font-size: 12.5px;
    background: var(--vscode-button-secondaryBackground, rgba(128,128,128,.18));
    color: var(--vscode-button-secondaryForeground, var(--vscode-foreground));
  }
  button.btn:hover { background: var(--vscode-button-secondaryHoverBackground, rgba(128,128,128,.3)); }
  button.btn.primary {
    background: var(--vscode-button-background);
    color: var(--vscode-button-foreground);
  }
  button.btn.primary:hover { background: var(--vscode-button-hoverBackground); }
  button.btn:disabled { opacity: .55; cursor: default; }

  .badge {
    display: inline-block; padding: 1px 7px; border-radius: 10px;
    font-size: 10.5px; margin-left: 6px; vertical-align: 1px;
  }
  .badge.on { background: rgba(80,180,90,.22); color: #5db36b; }
  .badge.off { background: rgba(200,80,80,.18); color: #cf6b6b; }

  footer {
    position: sticky; bottom: 0; flex: 0 0 auto;
    display: flex; align-items: center; gap: 10px;
    padding: 11px 20px;
    border-top: 1px solid var(--vscode-panel-border, rgba(128,128,128,.28));
    background: var(--vscode-editor-background);
  }
  footer .msg { flex: 1 1 auto; font-size: 12px; line-height: 1.4; white-space: pre-line; }
  footer .msg.ok { color: #5db36b; }
  footer .msg.err { color: #cf6b6b; }
  footer .msg.info { color: var(--vscode-descriptionForeground); }
  footer .spacer { flex: 1 1 auto; }
</style>
</head>
<body>
<header>
  <h1>Copilot Lite</h1>
  <span class="sub">代码补全与 Inline Chat</span>
</header>

<main>
  <nav id="nav"></nav>
  <section id="content"></section>
</main>

<footer>
  <span class="msg info" id="msg">修改后点击「保存」生效</span>
  <span class="spacer"></span>
  <button class="btn" id="btnTest">测试连接</button>
  <button class="btn" id="btnReset">重置</button>
  <button class="btn primary" id="btnSave">保存</button>
</footer>

<script nonce="${nonce}">
(function () {
  var vscode = acquireVsCodeApi();
  var state = { groups: [], fields: [], values: {}, apiKeySet: false, initial: {} };
  var activeGroup = 'connection';

  var navEl = document.getElementById('nav');
  var contentEl = document.getElementById('content');
  var msgEl = document.getElementById('msg');

  function setMsg(text, kind) {
    msgEl.textContent = text;
    msgEl.className = 'msg ' + (kind || 'info');
  }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }

  function inputId(key) { return 'f_' + key; }

  /** 读取某个字段当前的表单值 */
  function currentValue(key) {
    var node = document.getElementById(inputId(key));
    if (!node) return undefined;
    if (node.type === 'checkbox') return node.checked;
    return node.value;
  }

  function isVisible(field) {
    var cond = field.when;
    if (!cond) return true;
    var v = currentValue(cond.key);
    if (cond.in && cond.in.indexOf(v) < 0) return false;
    if (cond.notIn && cond.notIn.indexOf(v) >= 0) return false;
    if (cond.isTrue !== undefined && Boolean(v) !== cond.isTrue) return false;
    return true;
  }

  function applyVisibility() {
    state.fields.forEach(function (f) {
      var node = document.getElementById('row_' + f.key);
      if (node) node.hidden = !isVisible(f);
    });
  }

  function makeControl(field) {
    var v = state.values[field.key];
    var wrap = el('div', 'ctl');

    if (field.type === 'boolean') {
      var lab = el('label', 'check');
      var cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.id = inputId(field.key);
      cb.checked = Boolean(v);
      cb.addEventListener('change', applyVisibility);
      lab.appendChild(cb);
      lab.appendChild(el('span', null, cb.checked ? '已开启' : '已关闭'));
      cb.addEventListener('change', function () {
        lab.lastChild.textContent = cb.checked ? '已开启' : '已关闭';
      });
      wrap.appendChild(lab);
    } else if (field.type === 'select') {
      var sel = document.createElement('select');
      sel.id = inputId(field.key);
      (field.options || []).forEach(function (o) {
        var opt = document.createElement('option');
        opt.value = o.value;
        opt.textContent = o.label;
        sel.appendChild(opt);
      });
      sel.value = v === undefined ? '' : String(v);
      sel.addEventListener('change', applyVisibility);
      wrap.appendChild(sel);
    } else if (field.type === 'number') {
      var num = document.createElement('input');
      num.type = 'number';
      num.id = inputId(field.key);
      if (field.min !== undefined) num.min = String(field.min);
      if (field.max !== undefined) num.max = String(field.max);
      if (field.step !== undefined) num.step = String(field.step);
      num.value = v === undefined || v === null ? '' : String(v);
      wrap.appendChild(num);
    } else if (field.type === 'array') {
      var ta = document.createElement('textarea');
      ta.id = inputId(field.key);
      ta.rows = field.rows || 4;
      ta.placeholder = field.placeholder || '';
      ta.value = Array.isArray(v) ? v.join('\\n') : '';
      ta.spellcheck = false;
      wrap.appendChild(ta);
    } else if (field.type === 'json') {
      var tj = document.createElement('textarea');
      tj.id = inputId(field.key);
      tj.rows = field.rows || 5;
      tj.placeholder = field.placeholder || '';
      tj.spellcheck = false;
      try {
        tj.value = v && Object.keys(v).length ? JSON.stringify(v, null, 2) : '';
      } catch (e) { tj.value = ''; }
      wrap.appendChild(tj);
    } else if (field.type === 'secret') {
      var box = el('div', 'inline');
      var pw = document.createElement('input');
      pw.type = 'password';
      pw.id = inputId(field.key);
      pw.placeholder = state.apiKeySet ? '已配置，留空则不修改' : '未配置';
      var saveBtn = el('button', 'btn', '保存密钥');
      saveBtn.type = 'button';
      var clearBtn = el('button', 'btn', '清除');
      clearBtn.type = 'button';
      saveBtn.addEventListener('click', function () {
        vscode.postMessage({ type: 'saveApiKey', value: pw.value });
        pw.value = '';
      });
      clearBtn.addEventListener('click', function () {
        vscode.postMessage({ type: 'clearApiKey' });
        pw.value = '';
      });
      box.appendChild(pw);
      box.appendChild(saveBtn);
      box.appendChild(clearBtn);
      wrap.appendChild(box);
      var badge = el('span', 'badge ' + (state.apiKeySet ? 'on' : 'off'), state.apiKeySet ? '已配置' : '未配置');
      badge.id = 'badge_apiKey';
      wrap.appendChild(badge);
    } else {
      var txt = document.createElement('input');
      txt.type = 'text';
      txt.id = inputId(field.key);
      txt.placeholder = field.placeholder || '';
      txt.value = v === undefined || v === null ? '' : String(v);
      txt.spellcheck = false;
      wrap.appendChild(txt);
    }

    if (field.description) wrap.appendChild(el('div', 'desc', field.description));
    return wrap;
  }

  function renderGroup(groupId) {
    contentEl.innerHTML = '';
    var group = null;
    for (var i = 0; i < state.groups.length; i++) {
      if (state.groups[i].id === groupId) { group = state.groups[i]; break; }
    }
    if (!group) return;

    var title = el('div', 'title', group.label);
    contentEl.appendChild(title);

    var card = el('div', 'card');
    var fields = state.fields.filter(function (f) { return f.group === groupId; });
    fields.forEach(function (f) {
      var row = el('div', 'row');
      row.id = 'row_' + f.key;
      row.appendChild(el('label', 'lbl', f.label));
      row.appendChild(makeControl(f));
      card.appendChild(row);
    });
    contentEl.appendChild(card);

    // 高级分组附加「打开 settings.json」入口
    if (groupId === 'advanced') {
      var extra = el('div', 'card');
      var line = el('div', 'inline');
      var btn = el('button', 'btn', '打开 settings.json');
      btn.type = 'button';
      btn.addEventListener('click', function () {
        vscode.postMessage({ type: 'openJson' });
      });
      line.appendChild(btn);
      extra.appendChild(line);
      extra.appendChild(el('div', 'desc', '需要直接编辑 JSON 或查看全部原始配置项时使用。'));
      contentEl.appendChild(extra);
    }

    applyVisibility();
  }

  function renderNav() {
    navEl.innerHTML = '';
    state.groups.forEach(function (g) {
      var b = document.createElement('button');
      b.textContent = g.label;
      var hint = el('span', 'hint', g.hint);
      b.appendChild(hint);
      if (g.id === activeGroup) b.className = 'active';
      b.addEventListener('click', function () {
        // 切组前先把当前表单值回写 state，避免未保存的修改丢失
        syncFromDom();
        activeGroup = g.id;
        Array.prototype.forEach.call(navEl.children, function (c) {
          c.className = '';
        });
        b.className = 'active';
        renderGroup(g.id);
      });
      navEl.appendChild(b);
    });
  }

  /** 把当前 DOM 里已渲染字段的值回写到 state.values（切组、保存后调用） */
  function syncFromDom() {
    state.fields.forEach(function (f) {
      if (f.type === 'secret') return;
      var node = document.getElementById(inputId(f.key));
      if (!node) return;
      if (f.type === 'boolean') state.values[f.key] = node.checked;
      else if (f.type === 'number') {
        if (node.value !== '') state.values[f.key] = Number(node.value);
      } else if (f.type === 'array') {
        state.values[f.key] = node.value.split('\\n').map(function (s) { return s.trim(); }).filter(Boolean);
      } else if (f.type === 'json') {
        try { state.values[f.key] = JSON.parse(node.value || '{}'); } catch (e) { /* 保留旧值 */ }
      } else {
        state.values[f.key] = node.value;
      }
    });
  }

  /** 收集表单值，遇到非法 JSON 抛错。未渲染的字段（其他分组）从 state.values 兜底 */
  function collect() {
    var out = {};
    state.fields.forEach(function (f) {
      if (f.type === 'secret') return;
      var node = document.getElementById(inputId(f.key));
      if (!node) {
        // 当前分组未渲染该字段：沿用已有值，避免切换分组后保存丢字段
        if (state.values[f.key] !== undefined) out[f.key] = state.values[f.key];
        return;
      }
      if (f.type === 'boolean') {
        out[f.key] = node.checked;
      } else if (f.type === 'number') {
        if (node.value === '') return;
        var n = Number(node.value);
        if (!isFinite(n)) throw new Error(f.label + ' 必须是数字');
        if (f.min !== undefined && n < f.min) throw new Error(f.label + ' 不能小于 ' + f.min);
        if (f.max !== undefined && n > f.max) throw new Error(f.label + ' 不能大于 ' + f.max);
        out[f.key] = n;
      } else if (f.type === 'array') {
        out[f.key] = node.value.split('\\n').map(function (s) { return s.trim(); }).filter(Boolean);
      } else if (f.type === 'json') {
        var raw = node.value.trim();
        if (!raw) { out[f.key] = {}; return; }
        try {
          var parsed = JSON.parse(raw);
          if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
            throw new Error('必须是 JSON 对象');
          }
          out[f.key] = parsed;
        } catch (e) {
          throw new Error(f.label + ' 不是合法的 JSON 对象');
        }
      } else {
        out[f.key] = node.value;
      }
    });
    return out;
  }

  function disableButtons(on) {
    ['btnSave', 'btnTest', 'btnReset'].forEach(function (id) {
      document.getElementById(id).disabled = on;
    });
  }

  document.getElementById('btnSave').addEventListener('click', function () {
    try {
      var values = collect();
      disableButtons(true);
      setMsg('保存中…', 'info');
      vscode.postMessage({ type: 'save', values: values });
    } catch (e) {
      setMsg(e.message, 'err');
    }
  });

  document.getElementById('btnTest').addEventListener('click', function () {
    try {
      var values = collect();
      disableButtons(true);
      setMsg('正在测试连接…', 'info');
      vscode.postMessage({ type: 'test', values: values });
    } catch (e) {
      setMsg(e.message, 'err');
    }
  });

  document.getElementById('btnReset').addEventListener('click', function () {
    state.values = JSON.parse(JSON.stringify(state.initial));
    renderNav();
    renderGroup(activeGroup);
    setMsg('已恢复为上次读取的值（尚未保存）', 'info');
  });

  window.addEventListener('message', function (event) {
    var msg = event.data;
    if (msg.type === 'init') {
      state.groups = msg.groups;
      state.fields = msg.fields;
      state.values = msg.values || {};
      state.initial = JSON.parse(JSON.stringify(state.values));
      state.apiKeySet = Boolean(msg.apiKeySet);
      renderNav();
      renderGroup(activeGroup);
    } else if (msg.type === 'saved') {
      // 用扩展回传的权威值刷新本地状态，否则切分组会渲染出保存前的旧值
      state.values = msg.values || collect();
      state.initial = JSON.parse(JSON.stringify(state.values));
      disableButtons(false);
      renderNav();
      renderGroup(activeGroup);
      setMsg(msg.message || '已保存', 'ok');
    } else if (msg.type === 'testing') {
      setMsg('正在测试连接…', 'info');
    } else if (msg.type === 'testResult') {
      disableButtons(false);
      setMsg(msg.message, msg.ok ? 'ok' : 'err');
    } else if (msg.type === 'apiKeyState') {
      state.apiKeySet = msg.set;
      var badge = document.getElementById('badge_apiKey');
      if (badge) {
        badge.textContent = msg.set ? '已配置' : '未配置';
        badge.className = 'badge ' + (msg.set ? 'on' : 'off');
      }
      var pw = document.getElementById('f_apiKey');
      if (pw) pw.placeholder = msg.set ? '已配置，留空则不修改' : '未配置';
      setMsg(msg.message || '', 'ok');
    } else if (msg.type === 'toast') {
      disableButtons(false);
      setMsg(msg.message, msg.kind === 'error' ? 'err' : 'info');
    }
  });

  vscode.postMessage({ type: 'ready' });
})();
</script>
</body>
</html>`;
}

function createNonce(): string {
  const chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';
  let out = '';
  for (let i = 0; i < 32; i++) {
    out += chars.charAt(Math.floor(Math.random() * chars.length));
  }
  return out;
}
