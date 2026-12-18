import * as vscode from 'vscode';
import { CONFIG_SECTION, CopilotLiteConfig, ProviderKind, ApiMode, CompletionMode, SECRET_KEY } from './types';

/** 读取并规范化配置 */
export async function readConfig(secrets: vscode.SecretStorage): Promise<CopilotLiteConfig> {
  const cfg = vscode.workspace.getConfiguration(CONFIG_SECTION);

  const provider = (cfg.get<string>('provider') ?? 'openai') as ProviderKind;
  const storedKey = await secrets.get(SECRET_KEY);
  const rawKey = cfg.get<string>('apiKey', '').trim() || storedKey || '';

  const config: CopilotLiteConfig = {
    enabled: cfg.get<boolean>('enabled', true),
    provider,
    baseUrl: (cfg.get<string>('baseUrl', '') ?? '').trim().replace(/\/+$/, ''),
    apiKey: resolveEnv(rawKey),
    model: (cfg.get<string>('model', '') ?? '').trim(),
    models: cfg.get<string[]>('models', []),
    apiMode: (cfg.get<string>('apiMode', 'chat') ?? 'chat') as ApiMode,
    fimTemplate: cfg.get<string>('fimTemplate', ''),
    mode: (cfg.get<string>('mode', 'auto') ?? 'auto') as CompletionMode,
    maxTokens: clamp(cfg.get<number>('maxTokens', 128), 8, 4096),
    temperature: clamp(cfg.get<number>('temperature', 0.1), 0, 2),
    numberOfSuggestions: clamp(cfg.get<number>('numberOfSuggestions', 1), 1, 5),
    debounceMs: clamp(cfg.get<number>('debounceMs', 150), 0, 2000),
    requestTimeoutMs: clamp(cfg.get<number>('requestTimeoutMs', 10000), 500, 120000),
    prefixLines: clamp(cfg.get<number>('prefixLines', 150), 10, 2000),
    suffixLines: clamp(cfg.get<number>('suffixLines', 80), 0, 2000),
    maxPrefixChars: clamp(cfg.get<number>('maxPrefixChars', 8000), 500, 100000),
    maxSuffixChars: clamp(cfg.get<number>('maxSuffixChars', 3000), 0, 100000),
    contextFiles: clamp(cfg.get<number>('contextFiles', 2), 0, 10),
    similarSnippets: clamp(cfg.get<number>('similarSnippets', 2), 0, 5),
    excludeLanguages: cfg.get<string[]>('excludeLanguages', []),
    excludeGlobs: cfg.get<string[]>('excludeGlobs', []),
    cacheEnabled: cfg.get<boolean>('cacheEnabled', true),
    customUrl: (cfg.get<string>('customUrl', '') ?? '').trim(),
    customHeaders: cfg.get<Record<string, string>>('customHeaders', {}) ?? {},
    customBody: cfg.get<string>('customBody', ''),
    customResponsePath: cfg.get<string>('customResponsePath', 'choices[0].text'),
    debug: cfg.get<boolean>('debug', false),
    inlineChatModel: (cfg.get<string>('inlineChatModel', '') ?? '').trim(),
    inlineChatMaxTokens: clamp(cfg.get<number>('inlineChatMaxTokens', 512), 16, 8192),
  };

  if (provider === 'ollama' && !config.baseUrl) {
    config.baseUrl = 'http://localhost:11434';
  }
  if (provider === 'openai' && !config.baseUrl) {
    config.baseUrl = 'https://api.openai.com/v1';
  }

  return config;
}

/** 支持 ${env:VAR} 与 $ENV_VAR 语法 */
export function resolveEnv(value: string): string {
  if (!value) return '';
  return value.replace(/\$\{env:([^}]+)\}/g, (_, name: string) => process.env[name] ?? '');
}

function clamp(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, value));
}

/** 校验配置是否可用，返回缺失项提示 */
export function validateConfig(config: CopilotLiteConfig): string | undefined {
  if (!config.model) return '未配置模型名称（copilotLite.model）';
  if (!config.baseUrl && !config.customUrl) return '未配置服务地址（copilotLite.baseUrl）';
  if (config.provider === 'custom' && !config.customBody) {
    return 'custom 提供商需要在 copilotLite.customBody 中配置请求体模板';
  }
  // 本地/内网服务通常不鉴权，只在访问公网地址且无 key 时提醒（不阻断）
  if (
    !config.apiKey &&
    config.provider === 'openai' &&
    !isLocalHost(config.baseUrl)
  ) {
    return '未配置 API Key；若服务端不需要鉴权可忽略此提示';
  }
  return undefined;
}

/** 判断是否指向本机或内网地址 */
export function isLocalHost(url: string): boolean {
  if (!url) return false;
  let host: string;
  try {
    host = new URL(url).hostname;
  } catch {
    host = url.replace(/^https?:\/\//, '').split('/')[0].split(':')[0];
  }
  if (!host) return false;
  if (host === 'localhost' || host === '::1' || host === '[::1]') return true;
  if (/^127\./.test(host)) return true;
  if (/^10\./.test(host)) return true;
  if (/^192\.168\./.test(host)) return true;
  if (/^172\.(1[6-9]|2\d|3[01])\./.test(host)) return true;
  if (/\.local$/.test(host)) return true;
  return false;
}

/** 监听配置变化 */
export function onConfigChanged(listener: () => void): vscode.Disposable {
  return vscode.workspace.onDidChangeConfiguration((e) => {
    if (e.affectsConfiguration(CONFIG_SECTION)) listener();
  });
}
