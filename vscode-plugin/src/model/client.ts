import * as vscode from 'vscode';
import { CopilotLiteConfig, RawSuggestion } from '../types';
import { buildPrompt, cleanCompletion, splitSuggestions, buildEditPrompt, EditPromptInput } from '../prompt';

export interface ModelRequest {
  prefix: string;
  suffix: string;
  languageId: string;
  relativePath: string;
  relatedSnippets: { path: string; content: string }[];
  similarSnippets: string[];
}

export interface EditResult {
  text: string;
  latencyMs: number;
}

export interface ModelResult {
  suggestions: RawSuggestion[];
  /** 从请求发出到首个响应字节的耗时 */
  latencyMs: number;
  fromCache: boolean;
}

/** 模型调用错误，携带可展示给用户的信息 */
export class ModelError extends Error {
  constructor(message: string, readonly status?: number) {
    super(message);
    this.name = 'ModelError';
  }
}

/** 简单的 LRU 缓存，键为上下文指纹 */
class SuggestionCache {
  private map = new Map<string, RawSuggestion[]>();
  constructor(private readonly maxEntries = 200) {}

  get(key: string): RawSuggestion[] | undefined {
    const value = this.map.get(key);
    if (value) {
      this.map.delete(key);
      this.map.set(key, value);
    }
    return value;
  }

  set(key: string, value: RawSuggestion[]): void {
    if (this.map.has(key)) this.map.delete(key);
    this.map.set(key, value);
    while (this.map.size > this.maxEntries) {
      const oldest = this.map.keys().next().value;
      if (oldest === undefined) break;
      this.map.delete(oldest);
    }
  }

  clear(): void {
    this.map.clear();
  }
}

/** 模型客户端：统一封装 openai / ollama / custom 三种提供商 */
export class ModelClient implements vscode.Disposable {
  private readonly cache = new SuggestionCache();
  private inflight = new Map<string, Promise<ModelResult>>();
  private disposables: vscode.Disposable[] = [];

  constructor(
    private readonly getConfig: () => CopilotLiteConfig,
    private readonly output: vscode.OutputChannel
  ) {}

  dispose(): void {
    this.disposables.forEach((d) => d.dispose());
    this.disposables = [];
    this.cache.clear();
  }

  /** 清空缓存（配置变化时调用） */
  reset(): void {
    this.cache.clear();
    this.inflight.clear();
  }

  /**
   * 连接测试：用给定配置发一个极小的真实请求，验证地址/密钥/模型是否可用。
   * 不读写缓存，不影响正常补全。
   */
  async ping(config: CopilotLiteConfig): Promise<{ ok: boolean; message: string }> {
    const probe: ModelRequest = {
      prefix: 'def add(a, b):\n    ', // 故意留空，只要模型能回一小段即可
      suffix: '',
      languageId: 'python',
      relativePath: 'test.py',
      relatedSnippets: [],
      similarSnippets: [],
    };

    const started = Date.now();
    const abort = new AbortController();
    const timeout = setTimeout(() => abort.abort(), 15000);
    try {
      const prompt = buildPrompt({ ...probe, config });
      const raw =
        config.provider === 'custom'
          ? await this.callCustom(prompt, probe, { ...config, maxTokens: 16 }, abort.signal)
          : config.apiMode === 'chat'
            ? await this.callChat(prompt, { ...config, maxTokens: 16 }, abort.signal)
            : await this.callCompletions(prompt, { ...config, maxTokens: 16 }, abort.signal);
      const text = cleanCompletion(raw, probe.prefix, probe.suffix, config.mode);
      const latency = Date.now() - started;
      if (!text.trim()) {
        return { ok: true, message: `连接成功（${latency}ms），但模型返回内容为空` };
      }
      return {
        ok: true,
        message: `连接成功（${latency}ms）· ${config.model} 返回：${truncate(text.trim(), 60)}`,
      };
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      return { ok: false, message: `连接失败：${message}` };
    } finally {
      clearTimeout(timeout);
    }
  }

  async complete(
    request: ModelRequest,
    token: vscode.CancellationToken
  ): Promise<ModelResult> {
    const config = this.getConfig();
    const started = Date.now();

    const cacheKey = this.cacheKey(request, config);
    if (config.cacheEnabled) {
      const cached = this.cache.get(cacheKey);
      if (cached) {
        this.log(`cache hit (${cached.length} suggestion(s))`);
        return { suggestions: cached, latencyMs: 0, fromCache: true };
      }
      const pending = this.inflight.get(cacheKey);
      if (pending) {
        this.log('join in-flight request');
        return pending;
      }
    }

    const task = this.doRequest(request, config, token, started);
    if (config.cacheEnabled) {
      this.inflight.set(cacheKey, task);
      task.finally(() => this.inflight.delete(cacheKey)).catch(() => undefined);
    }

    const result = await task;
    if (config.cacheEnabled && result.suggestions.length > 0) {
      this.cache.set(cacheKey, result.suggestions);
    }
    return result;
  }

  private async doRequest(
    request: ModelRequest,
    config: CopilotLiteConfig,
    token: vscode.CancellationToken,
    started: number
  ): Promise<ModelResult> {
    const prompt = buildPrompt({
      prefix: request.prefix,
      suffix: request.suffix,
      languageId: request.languageId,
      relativePath: request.relativePath,
      relatedSnippets: request.relatedSnippets,
      similarSnippets: request.similarSnippets,
      config,
    });

    const abort = new AbortController();
    const timeout = setTimeout(() => abort.abort(), config.requestTimeoutMs);
    const cancelSub = token.onCancellationRequested(() => abort.abort());

    try {
      const raw = await this.fetchCompletion(prompt, request, config, abort.signal);
      const latencyMs = Date.now() - started;
      // 先按分隔符拆分候选，再逐个清洗，避免对已清洗文本二次处理
      const suggestions = splitSuggestions(raw, config.numberOfSuggestions)
        .map((s: RawSuggestion) => ({
          ...s,
          text: cleanCompletion(s.text, request.prefix, request.suffix, config.mode),
        }))
        .filter((s: RawSuggestion) => s.text.trim().length > 0);

      this.log(
        `request ok in ${latencyMs}ms, ${suggestions.length} suggestion(s), ` +
          `prompt=${request.prefix.length}+${request.suffix.length} chars`
      );
      return { suggestions, latencyMs, fromCache: false };
    } catch (err) {
      if (err instanceof ModelError) throw err;
      if (abort.signal.aborted) {
        if (token.isCancellationRequested) throw new ModelError('请求已取消');
        throw new ModelError(`请求超时（${config.requestTimeoutMs}ms）`);
      }
      throw new ModelError(err instanceof Error ? err.message : String(err));
    } finally {
      clearTimeout(timeout);
      cancelSub.dispose();
    }
  }

  /**
   * Inline Chat：按用户指令生成或改写代码。
   * 与补全不同的是：使用独立模型（inlineChatModel）与更大的 token 预算，
   * 且不使用缓存（同一指令可能期望不同结果）。
   */
  async edit(input: EditPromptInput, token: vscode.CancellationToken): Promise<EditResult> {
    const config = this.getConfig();
    const started = Date.now();
    const prompt = buildEditPrompt(input);

    // 改写整段代码比补全慢，给一个下限保护
    const timeoutMs = Math.max(config.requestTimeoutMs, 60000);
    const abort = new AbortController();
    const timeout = setTimeout(() => abort.abort(), timeoutMs);
    const cancelSub = token.onCancellationRequested(() => abort.abort());

    try {
      const raw = await this.fetchEdit(prompt, config, abort.signal);
      const text = cleanEditOutput(raw);
      if (!text.trim()) {
        throw new ModelError('模型返回了空内容');
      }
      const latencyMs = Date.now() - started;
      this.log(`inline chat ok in ${latencyMs}ms, ${text.length} chars`);
      return { text, latencyMs };
    } catch (err) {
      if (err instanceof ModelError) throw err;
      if (abort.signal.aborted) {
        if (token.isCancellationRequested) throw new ModelError('请求已取消');
        throw new ModelError(`请求超时（${timeoutMs}ms）`);
      }
      throw new ModelError(err instanceof Error ? err.message : String(err));
    } finally {
      clearTimeout(timeout);
      cancelSub.dispose();
    }
  }

  /**
   * Inline Chat 的请求分发。
   * 优先走 chat；若服务端没有 /chat/completions（如 fim2chat 只有 /completions），
   * 自动回退到 completions 发送整段 prompt。
   */
  private async fetchEdit(
    prompt: { system: string; user: string; raw: string },
    config: CopilotLiteConfig,
    signal: AbortSignal
  ): Promise<string> {
    const model = config.inlineChatModel || config.model;
    const maxTokens = config.inlineChatMaxTokens;

    if (config.provider === 'custom') {
      return this.callCustom(
        { system: prompt.system, user: prompt.user, fimPrompt: prompt.raw },
        { prefix: prompt.user, suffix: '', languageId: '', relativePath: '', relatedSnippets: [], similarSnippets: [] },
        { ...config, maxTokens, model },
        signal
      );
    }

    const useChat = config.apiMode === 'chat';
    if (useChat) {
      try {
        return await this.callChatRaw(prompt, { ...config, maxTokens, model }, signal);
      } catch (err) {
        // 404/405 说明服务端没有 chat 接口，回退到 completions
        const status = err instanceof ModelError ? err.status : undefined;
        if (status !== 404 && status !== 405) throw err;
        this.log(`chat 接口不可用（HTTP ${status}），回退到 /completions`);
      }
    }
    return this.callCompletionsRaw(prompt.raw, { ...config, maxTokens, model }, signal);
  }

  /** chat 接口，任意 messages 内容 */
  private async callChatRaw(
    prompt: { system: string; user: string },
    config: CopilotLiteConfig,
    signal: AbortSignal
  ): Promise<string> {
    const body = {
      model: config.model,
      messages: [
        { role: 'system', content: prompt.system },
        { role: 'user', content: prompt.user },
      ],
      max_tokens: config.maxTokens,
      temperature: config.temperature,
      stream: false,
    };
    const url = this.apiUrl(config, '/chat/completions');
    const json = await this.postJson(url, body, config, signal);
    const content = json?.choices?.[0]?.message?.content ?? json?.choices?.[0]?.text;
    if (typeof content !== 'string') {
      throw new ModelError(`响应格式无法解析: ${truncate(JSON.stringify(json), 300)}`);
    }
    return content;
  }

  /** completions 接口，任意原始 prompt */
  private async callCompletionsRaw(
    raw: string,
    config: CopilotLiteConfig,
    signal: AbortSignal
  ): Promise<string> {
    const body = {
      model: config.model,
      prompt: raw,
      max_tokens: config.maxTokens,
      temperature: config.temperature,
      stream: false,
    };
    const url = this.apiUrl(config, '/completions');
    const json = await this.postJson(url, body, config, signal);
    const text = json?.choices?.[0]?.text ?? json?.choices?.[0]?.message?.content;
    if (typeof text !== 'string') {
      throw new ModelError(`响应格式无法解析: ${truncate(JSON.stringify(json), 300)}`);
    }
    return text;
  }

  private async fetchCompletion(
    prompt: { system: string; user: string; fimPrompt: string },
    request: ModelRequest,
    config: CopilotLiteConfig,
    signal: AbortSignal
  ): Promise<string> {
    if (config.provider === 'custom') {
      return this.callCustom(prompt, request, config, signal);
    }
    if (config.apiMode === 'completions' || config.apiMode === 'fim') {
      return this.callCompletions(prompt, config, signal);
    }
    return this.callChat(prompt, config, signal);
  }

  /** Chat Completions 接口 */
  private async callChat(
    prompt: { system: string; user: string },
    config: CopilotLiteConfig,
    signal: AbortSignal
  ): Promise<string> {
    const body: Record<string, unknown> = {
      model: config.model,
      messages: [
        { role: 'system', content: prompt.system },
        { role: 'user', content: prompt.user },
      ],
      max_tokens: config.maxTokens,
      temperature: config.temperature,
      stream: false,
      stop: ['</PREFIX>', '<SUFFIX>'],
    };
    // 多数服务商支持 n，不支持时会忽略该字段
    if (config.numberOfSuggestions > 1) {
      body.n = config.numberOfSuggestions;
    }
    const url = this.apiUrl(config, '/chat/completions');
    const json = await this.postJson(url, body, config, signal);

    // 优先收集所有 choices，再回退到单条解析
    const choices: any[] = Array.isArray(json?.choices) ? json.choices : [];
    if (choices.length > 0) {
      const parts: string[] = [];
      for (const choice of choices) {
        const content = choice?.message?.content ?? choice?.text;
        if (typeof content === 'string') parts.push(content);
      }
      // 允许多个候选为空，由上层清洗阶段过滤
      if (parts.length > 0) return parts.join('\u0000');
    }

    const fallback = json?.message?.content;
    if (typeof fallback === 'string') return fallback;
    throw new ModelError(`响应格式无法解析: ${truncate(JSON.stringify(json), 300)}`);
  }

  /** 原始 Completions 接口（FIM） */
  private async callCompletions(
    prompt: { fimPrompt: string },
    config: CopilotLiteConfig,
    signal: AbortSignal
  ): Promise<string> {
    const body: Record<string, unknown> = {
      model: config.model,
      prompt: prompt.fimPrompt,
      max_tokens: config.maxTokens,
      temperature: config.temperature,
      stream: false,
      stop: stopSequences(config),
    };
    if (config.numberOfSuggestions > 1) {
      body.n = config.numberOfSuggestions;
    }
    const url = this.apiUrl(config, '/completions');
    const json = await this.postJson(url, body, config, signal);

    const choices: any[] = Array.isArray(json?.choices) ? json.choices : [];
    if (choices.length > 0) {
      const parts: string[] = [];
      for (const choice of choices) {
        const text = choice?.text ?? choice?.message?.content;
        if (typeof text === 'string') parts.push(text);
      }
      if (parts.length > 0) return parts.join('\u0000');
    }

    throw new ModelError(`响应格式无法解析: ${truncate(JSON.stringify(json), 300)}`);
  }

  /** 完全自定义请求 */
  private async callCustom(
    prompt: { system: string; user: string; fimPrompt: string },
    request: ModelRequest,
    config: CopilotLiteConfig,
    signal: AbortSignal
  ): Promise<string> {
    const url = config.customUrl || this.apiUrl(config, '/chat/completions');
    const bodyText = renderTemplate(config.customBody, {
      model: config.model,
      prompt: prompt.fimPrompt,
      system: prompt.system,
      user: prompt.user,
      prefix: request.prefix,
      suffix: request.suffix,
      maxTokens: String(config.maxTokens),
      temperature: String(config.temperature),
    });
    let body: unknown;
    try {
      body = JSON.parse(bodyText);
    } catch {
      throw new ModelError('customBody 不是合法 JSON');
    }
    const json = await this.postJson(url, body, config, signal, true);
    const text = getByPath(json, config.customResponsePath);
    if (typeof text !== 'string') {
      throw new ModelError(`customResponsePath "${config.customResponsePath}" 未取到字符串`);
    }
    return text;
  }

  private async postJson(
    url: string,
    body: unknown,
    config: CopilotLiteConfig,
    signal: AbortSignal,
    custom = false
  ): Promise<any> {
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      ...(custom ? config.customHeaders : {}),
    };
    if (config.apiKey) {
      headers['Authorization'] = `Bearer ${config.apiKey}`;
    }

    if (config.debug) {
      this.log(`POST ${url}`);
      this.log(`body: ${truncate(JSON.stringify(body), 1200)}`);
    }

    let response: Response;
    try {
      response = await fetch(url, {
        method: 'POST',
        headers,
        body: JSON.stringify(body),
        signal,
      });
    } catch (err) {
      throw new ModelError(
        `无法连接 ${url}：${err instanceof Error ? err.message : String(err)}`
      );
    }

    const text = await response.text();
    if (!response.ok) {
      throw new ModelError(
        `HTTP ${response.status} ${response.statusText}: ${truncate(text, 500)}\n${this.diagnose(response.status, url, config)}`,
        response.status
      );
    }

    try {
      return JSON.parse(text);
    } catch {
      throw new ModelError(`响应不是合法 JSON: ${truncate(text, 300)}`);
    }
  }

  /** 针对常见状态码给出地址/协议排查建议 */
  private diagnose(status: number, url: string, config: CopilotLiteConfig): string {
    const hint = (s: string) => `建议：${s}`;
    if (status === 404) {
      const path = url.replace(/^https?:\/\/[^/]+/, '');
      return hint(
        `服务端不存在 ${path}。检查「服务地址」是否多写或漏写了路径（当前 ${config.baseUrl}）；` +
          `本地自建服务（如 llama.cpp / vLLM / LM Studio）通常需要 /v1 结尾；` +
          `若该服务只提供 /v1/completions，把「请求协议」改为 Completions 或 FIM。`
      );
    }
    if (status === 401 || status === 403) {
      return hint('API Key 无效或无权限，请在「连接」页重新保存密钥。');
    }
    if (status === 429) {
      return hint('触发限流或额度用尽，稍后重试或更换密钥。');
    }
    if (status >= 500) {
      return hint('服务端错误，可稍后重试；若持续出现请检查该模型是否可用。');
    }
    return '';
  }

  /** 拼接接口地址；Ollama 自动补 /v1 走 OpenAI 兼容层 */  private apiUrl(config: CopilotLiteConfig, path: string): string {
    const base = config.baseUrl.replace(/\/+$/, '');
    if (config.provider === 'ollama' && !/\/v\d+$/.test(base)) {
      return `${base}/v1${path}`;
    }
    return `${base}${path}`;
  }

  private cacheKey(request: ModelRequest, config: CopilotLiteConfig): string {
    return JSON.stringify([
      config.model,
      config.apiMode,
      config.maxTokens,
      config.temperature,
      config.numberOfSuggestions,
      config.mode,
      request.languageId,
      request.prefix,
      request.suffix,
      request.relatedSnippets.map((s) => s.path),
      request.similarSnippets.length,
    ]);
  }

  log(message: string): void {
    this.output.appendLine(`[${new Date().toISOString()}] ${message}`);
  }
}

function stopSequences(config: CopilotLiteConfig): string[] {
  const stops = ['</PREFIX>', '<SUFFIX>', '<|fim_middle|>', '<|fim_end|>', '<|endoftext|>'];
  return stops;
}

function renderTemplate(
  template: string,
  vars: Record<string, string>
): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => vars[key] ?? '');
}

function getByPath(obj: unknown, path: string): unknown {
  const parts = path
    .replace(/\[(\d+)\]/g, '.$1')
    .split('.')
    .filter((p) => p.length > 0);
  let current: any = obj;
  for (const part of parts) {
    if (current === null || current === undefined) return undefined;
    current = current[part];
  }
  return current;
}

function truncate(text: string, max: number): string {
  return text.length <= max ? text : `${text.slice(0, max)}…`;
}

/** 清洗 Inline Chat 的输出：去围栏、去对话式前言 */
export function cleanEditOutput(raw: string): string {
  let text = raw.replace(/\r\n/g, '\n');
  text = text.replace(/^\uFEFF/, '').replace(/[\u200B-\u200D\uFEFF]/g, '');

  // 取出第一个代码围栏的内容；没有围栏则用全文
  const fenced = /```[\w+-]*\n([\s\S]*?)```/.exec(text);
  if (fenced) {
    text = fenced[1];
  } else {
    text = text.replace(/^\s*```[\w+-]*\s*\n?/, '').replace(/\n?\s*```\s*$/, '');
  }

  // 去掉常见对话式前缀
  text = text.replace(/^(Here(?:'s| is)[^\n]*:\s*\n?)/i, '');
  text = text.replace(/^(Sure[,!][^\n]*\n?)/i, '');
  text = text.replace(/^(改写后的代码[^\n]*:\s*\n?)/, '');

  return text.replace(/\s+$/, '');
}
