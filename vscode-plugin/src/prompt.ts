import { CopilotLiteConfig, RawSuggestion } from './types';

/** 语言友好名称映射，用于 prompt 描述 */
const LANGUAGE_NAMES: Record<string, string> = {
  typescript: 'TypeScript',
  typescriptreact: 'TypeScript React',
  javascript: 'JavaScript',
  javascriptreact: 'JavaScript React',
  python: 'Python',
  java: 'Java',
  go: 'Go',
  rust: 'Rust',
  c: 'C',
  cpp: 'C++',
  csharp: 'C#',
  ruby: 'Ruby',
  php: 'PHP',
  swift: 'Swift',
  kotlin: 'Kotlin',
  scala: 'Scala',
  html: 'HTML',
  css: 'CSS',
  scss: 'SCSS',
  less: 'Less',
  json: 'JSON',
  yaml: 'YAML',
  markdown: 'Markdown',
  sql: 'SQL',
  shellscript: 'Shell',
  powershell: 'PowerShell',
  dockerfile: 'Dockerfile',
  vue: 'Vue',
  svelte: 'Svelte',
  dart: 'Dart',
  lua: 'Lua',
  r: 'R',
  perl: 'Perl',
  'objective-c': 'Objective-C',
  elixir: 'Elixir',
  haskell: 'Haskell',
  zig: 'Zig',
};

export interface PromptPayload {
  system: string;
  user: string;
  /** FIM 模式的原始 prompt */
  fimPrompt: string;
}

export interface EditPromptInput {
  /** 用户的自然语言指令 */
  instruction: string;
  /** 要修改的代码（空表示在光标处生成新代码） */
  code: string;
  languageId: string;
  relativePath: string;
  /** 光标前后的上下文，用于生成场景 */
  prefix: string;
  suffix: string;
  /** 用户选中的是整行/整段还是光标位置 */
  mode: 'generate' | 'edit';
  config: CopilotLiteConfig;
}

export interface EditPromptPayload {
  system: string;
  user: string;
  /** 给 /completions 接口用的单字符串 prompt */
  raw: string;
}

export interface PromptInput {
  prefix: string;
  suffix: string;
  languageId: string;
  relativePath: string;
  relatedSnippets: { path: string; content: string }[];
  similarSnippets: string[];
  config: CopilotLiteConfig;
}

/** 构造发给模型的 prompt（对应 Copilot 的 prompt 拼装策略） */
export function buildPrompt(input: PromptInput): PromptPayload {
  const language = LANGUAGE_NAMES[input.languageId] ?? input.languageId;
  const system = buildSystemPrompt(language, input.config);
  const user = buildUserPrompt(input);

  const fimPrompt = renderFimTemplate(input.config.fimTemplate, {
    prefix: input.prefix,
    suffix: input.suffix,
    language,
    filename: input.relativePath,
  });

  return { system, user, fimPrompt };
}

function buildSystemPrompt(language: string, config: CopilotLiteConfig): string {
  const lines: string[] = [];
  lines.push(
    `You are a code completion engine embedded in an editor, similar to GitHub Copilot. ` +
      `You complete ${language} code at the cursor position marked by the user message.`
  );
  lines.push(
    `Rules:\n` +
      `- Output ONLY the raw code that should be inserted at the cursor.\n` +
      `- Do NOT wrap the code in markdown fences.\n` +
      `- Do NOT repeat the existing prefix or suffix code.\n` +
      `- Do NOT add explanations, comments about yourself, or commentary.\n` +
      `- Match the surrounding indentation, quote style, and naming conventions exactly.\n` +
      `- If the cursor is in the middle of a line, continue that line naturally.`
  );
  if (config.mode === 'single') {
    lines.push(`- The completion MUST be a single line.`);
  } else if (config.mode === 'multi') {
    lines.push(`- Multi-line completions are allowed when they form a coherent block.`);
  } else {
    lines.push(
      `- Prefer a short completion. Use multiple lines only when the code structure clearly requires it.`
    );
  }
  if (config.numberOfSuggestions > 1) {
    lines.push(
      `- Provide exactly ${config.numberOfSuggestions} alternative completions, separated by the line "\u0000" (a single NUL character). Order them from most to least likely.`
    );
  }
  return lines.join('\n\n');
}

function buildUserPrompt(input: PromptInput): string {
  const parts: string[] = [];

  if (input.relatedSnippets.length > 0) {
    parts.push('# Related files');
    for (const snippet of input.relatedSnippets) {
      parts.push(`## ${snippet.path}\n\`\`\`\n${snippet.content}\n\`\`\``);
    }
  }

  if (input.similarSnippets.length > 0) {
    parts.push('# Similar code in this file');
    for (const snippet of input.similarSnippets) {
      parts.push(`\`\`\`\n${snippet}\n\`\`\``);
    }
  }

  parts.push(`# File: ${input.relativePath}`);
  parts.push(
    `# Code (cursor is between <PREFIX> and <SUFFIX>)\n<PREFIX>\n${input.prefix}\n</PREFIX>\n<SUFFIX>\n${input.suffix}\n</SUFFIX>`
  );
  parts.push(`# Completion to insert between </PREFIX> and <SUFFIX>:`);

  return parts.join('\n\n');
}

const EDIT_SYSTEM = [
  'You are an expert programming assistant embedded in a code editor.',
  'The user gives you an instruction and the code it applies to.',
  'You return ONLY the code that should replace the given code.',
].join(' ');

/**
 * 构造 Inline Chat 的 prompt。
 * 同时产出 chat 接口用的 system/user 与 completions 接口用的单串 raw，
 * 以便兼容只有 /v1/completions 的服务（如 fim2chat）。
 */
export function buildEditPrompt(input: EditPromptInput): EditPromptPayload {
  const language = LANGUAGE_NAMES[input.languageId] ?? input.languageId;
  const isEdit = input.mode === 'edit' && input.code.trim().length > 0;

  const rules = [
    'Rules:',
    '- Output ONLY code. No explanations, no markdown fences, no commentary.',
    '- Do not repeat the instruction or the original code.',
    '- Preserve the existing indentation style and naming conventions.',
    isEdit
      ? '- Return the complete rewritten code block that replaces the original, keeping unchanged parts identical.'
      : '- Return the code to insert at the cursor position.',
  ].join('\n');

  const body = isEdit
    ? `# Instruction:\n${input.instruction}\n\n# Language: ${language}\n# File: ${input.relativePath}\n# Code:\n\`\`\`${input.languageId}\n${input.code}\n\`\`\`\n\n# Rewritten code:`
    : `# Instruction:\n${input.instruction}\n\n# Language: ${language}\n# File: ${input.relativePath}\n# Code before cursor:\n\`\`\`${input.languageId}\n${input.prefix}\n\`\`\`\n# Code after cursor:\n\`\`\`${input.languageId}\n${input.suffix}\n\`\`\`\n\n# Code to insert at cursor:`;

  const system = `${EDIT_SYSTEM}\n\n${rules}`;
  const user = body;
  const raw = `${system}\n\n${body}`;

  return { system, user, raw };
}

/** 渲染 FIM 模板 */
export function renderFimTemplate(
  template: string,
  vars: { prefix: string; suffix: string; language: string; filename: string }
): string {
  if (!template) {
    template = '<|fim_prefix|>{prefix}<|fim_suffix|>{suffix}<|fim_middle|>';
  }
  return template
    .replace(/\{prefix\}/g, vars.prefix)
    .replace(/\{suffix\}/g, vars.suffix)
    .replace(/\{language\}/g, vars.language)
    .replace(/\{filename\}/g, vars.filename);
}

const FENCE_RE = /^\s*```[\w+-]*\s*\n?|^\s*```\s*$/gm;

/** 清洗模型输出：去掉 markdown 围栏、回显的前缀等噪声 */
export function cleanCompletion(
  raw: string,
  prefix: string,
  suffix: string,
  mode: CopilotLiteConfig['mode']
): string {
  let text = raw;

  // 去掉 BOM 与零宽字符
  text = text.replace(/^\uFEFF/, '').replace(/[\u200B-\u200D\uFEFF]/g, '');

  // 去掉 markdown 代码围栏
  if (text.trimStart().startsWith('```')) {
    text = text.replace(FENCE_RE, '');
  }

  // 去掉常见对话式前缀
  text = text.replace(/^(Here(?:'s| is)[^\n]*:\s*\n?)/i, '');
  text = text.replace(/^(Sure[,!][^\n]*\n?)/i, '');

  // 模型有时会回显光标前的最后一行，去掉重复部分
  text = stripEchoedPrefix(text, prefix);

  // 模型有时会把光标后的代码也吐出来，去掉
  text = stripEchoedSuffix(text, suffix);

  if (mode === 'single') {
    const nl = text.indexOf('\n');
    if (nl >= 0) text = text.slice(0, nl);
  }

  return text.replace(/\s+$/, '');
}

function stripEchoedPrefix(text: string, prefix: string): string {
  if (!text) return text;
  const lastLine = lastLineOf(prefix);
  if (lastLine.trim().length < 3) return text;

  const head = text.slice(0, Math.min(text.length, lastLine.length + 40));
  if (head.startsWith(lastLine)) {
    return text.slice(lastLine.length);
  }
  // 前缀最后一行被模型以不同缩进回显
  const trimmedLast = lastLine.trim();
  const trimmedHead = head.trimStart();
  if (trimmedLast.length > 5 && trimmedHead.startsWith(trimmedLast)) {
    return text.slice(text.indexOf(trimmedLast) + trimmedLast.length);
  }
  return text;
}

function stripEchoedSuffix(text: string, suffix: string): string {
  if (!text || !suffix) return text;
  const firstSuffixLine = firstLineOf(suffix);
  if (firstSuffixLine.trim().length < 3) return text;

  const idx = text.indexOf(firstSuffixLine);
  if (idx > 0) return text.slice(0, idx);
  return text;
}

function lastLineOf(text: string): string {
  const idx = text.lastIndexOf('\n');
  return idx >= 0 ? text.slice(idx + 1) : text;
}

function firstLineOf(text: string): string {
  const idx = text.indexOf('\n');
  return idx >= 0 ? text.slice(0, idx) : text;
}

/** 把多候选文本切分为候选数组（保留原始缩进） */
export function splitSuggestions(text: string, expected: number): RawSuggestion[] {
  if (!text) return [];
  const chunks = text.split('\u0000');
  const unique: RawSuggestion[] = [];
  const seen = new Set<string>();

  for (const chunk of chunks) {
    // 统一换行符，并把开头多余的空行压成一行
    let normalized = chunk.replace(/\r\n/g, '\n').replace(/^\n{2,}/, '\n');
    if (!normalized.trim()) continue;
    const key = normalized.replace(/\s+/g, ' ').trim();
    if (seen.has(key)) continue;
    seen.add(key);
    unique.push({ text: normalized, score: 1 - unique.length * 0.05 });
    if (unique.length >= Math.max(1, expected)) break;
  }
  return unique;
}
