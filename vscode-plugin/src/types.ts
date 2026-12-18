export type ProviderKind = 'openai' | 'ollama' | 'custom';
export type ApiMode = 'chat' | 'completions' | 'fim';
export type CompletionMode = 'auto' | 'single' | 'multi';

/** 插件运行时配置快照 */
export interface CopilotLiteConfig {
  enabled: boolean;
  provider: ProviderKind;
  baseUrl: string;
  apiKey: string;
  model: string;
  models: string[];
  apiMode: ApiMode;
  fimTemplate: string;
  mode: CompletionMode;
  maxTokens: number;
  temperature: number;
  numberOfSuggestions: number;
  debounceMs: number;
  requestTimeoutMs: number;
  prefixLines: number;
  suffixLines: number;
  maxPrefixChars: number;
  maxSuffixChars: number;
  contextFiles: number;
  similarSnippets: number;
  excludeLanguages: string[];
  excludeGlobs: string[];
  cacheEnabled: boolean;
  customUrl: string;
  customHeaders: Record<string, string>;
  customBody: string;
  customResponsePath: string;
  debug: boolean;
  /** Inline Chat 专用模型；空则复用 model（对应 Zed 的 inline_assistant_model） */
  inlineChatModel: string;
  /** Inline Chat 的最大输出 token 数 */
  inlineChatMaxTokens: number;
}

/** 模型返回的单个候选 */
export interface RawSuggestion {
  text: string;
  /** 用于多候选去重与稳定排序 */
  score?: number;
}

export const CONFIG_SECTION = 'copilotLite';
export const SECRET_KEY = 'copilotLite.apiKey';
