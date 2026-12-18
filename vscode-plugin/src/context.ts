import * as vscode from 'vscode';
import { CopilotLiteConfig } from './types';

export interface ExtractedContext {
  prefix: string;
  suffix: string;
  /** 其他文件的引用片段，供 prompt 使用 */
  relatedSnippets: RelatedSnippet[];
}

export interface RelatedSnippet {
  path: string;
  content: string;
  score: number;
}

/**
 * 提取光标前后上下文。
 * 逻辑对齐 Copilot：优先保留靠近光标的行，超长时从远端截断。
 */
export function extractContext(
  document: vscode.TextDocument,
  position: vscode.Position,
  config: CopilotLiteConfig
): ExtractedContext {
  const prefix = getPrefix(document, position, config);
  const suffix = getSuffix(document, position, config);
  return { prefix, suffix, relatedSnippets: [] };
}

function getPrefix(
  document: vscode.TextDocument,
  position: vscode.Position,
  config: CopilotLiteConfig
): string {
  const startLine = Math.max(0, position.line - config.prefixLines);
  const range = new vscode.Range(startLine, 0, position.line, position.character);
  let text = document.getText(range);

  if (text.length > config.maxPrefixChars) {
    text = text.slice(text.length - config.maxPrefixChars);
    // 避免从行中间切开造成语法噪声，回退到最近的换行
    const nl = text.indexOf('\n');
    if (nl >= 0 && nl < text.length - 1) text = text.slice(nl + 1);
  }
  return text;
}

function getSuffix(
  document: vscode.TextDocument,
  position: vscode.Position,
  config: CopilotLiteConfig
): string {
  if (config.suffixLines <= 0 || config.maxSuffixChars <= 0) return '';
  const endLine = Math.min(document.lineCount - 1, position.line + config.suffixLines);
  const range = new vscode.Range(position.line, position.character, endLine, Number.MAX_SAFE_INTEGER);
  let text = document.getText(range);

  if (text.length > config.maxSuffixChars) {
    text = text.slice(0, config.maxSuffixChars);
    const nl = text.lastIndexOf('\n');
    if (nl > 0) text = text.slice(0, nl);
  }
  return text;
}

/**
 * 收集其他已打开文件的片段（模拟 Copilot 的相关文件上下文）。
 * 策略：同语言、非当前文件、按“与当前文件路径前缀重合度 + 最近编辑”排序。
 */
export function collectRelatedSnippets(
  document: vscode.TextDocument,
  config: CopilotLiteConfig
): RelatedSnippet[] {
  if (config.contextFiles <= 0) return [];

  const currentPath = document.uri.fsPath;
  const currentDir = dirname(currentPath);
  const candidates: RelatedSnippet[] = [];

  for (const doc of vscode.workspace.textDocuments) {
    if (doc.uri.toString() === document.uri.toString()) continue;
    if (doc.languageId !== document.languageId) continue;
    if (doc.isUntitled) continue;
    if (doc.lineCount < 2) continue;

    const text = doc.getText();
    if (!text.trim()) continue;

    const snippet = takeHead(text, 1200);
    const sameDir = dirname(doc.uri.fsPath) === currentDir ? 3 : 0;
    const sameExt = extname(doc.uri.fsPath) === extname(currentPath) ? 1 : 0;
    const size = Math.min(text.length / 4000, 1);

    candidates.push({
      path: vscode.workspace.asRelativePath(doc.uri),
      content: snippet,
      score: sameDir + sameExt + size,
    });
  }

  candidates.sort((a, b) => b.score - a.score);
  return candidates.slice(0, config.contextFiles);
}

/**
 * 从当前文件中检索与光标位置相似的片段（简单的 n-gram 相似度）。
 * 用于帮助模型学习当前文件的风格与命名习惯。
 */
export function findSimilarSnippets(
  document: vscode.TextDocument,
  position: vscode.Position,
  config: CopilotLiteConfig
): string[] {
  if (config.similarSnippets <= 0) return [];

  const total = document.lineCount;
  if (total < 12) return [];

  // 取光标前 5 行作为查询
  const queryStart = Math.max(0, position.line - 5);
  const query = document.getText(new vscode.Range(queryStart, 0, position.line, position.character));
  const queryGrams = ngrams(query, 3);
  if (queryGrams.size === 0) return [];

  const windowSize = 8;
  const stride = Math.max(1, Math.floor(total / 200)); // 大文件降采样
  const results: { start: number; score: number }[] = [];

  for (let line = 0; line + windowSize <= total; line += stride) {
    // 跳过与光标重叠的窗口
    if (line < position.line + 2 && line + windowSize > position.line - 6) continue;
    const chunk = document.getText(new vscode.Range(line, 0, line + windowSize, Number.MAX_SAFE_INTEGER));
    if (chunk.length < 40) continue;
    const score = jaccard(queryGrams, ngrams(chunk, 3));
    if (score > 0.08) results.push({ start: line, score });
  }

  results.sort((a, b) => b.score - a.score);
  const picked: string[] = [];
  const usedLines: number[] = [];
  for (const r of results) {
    if (picked.length >= config.similarSnippets) break;
    if (usedLines.some((l) => Math.abs(l - r.start) < windowSize)) continue;
    usedLines.push(r.start);
    const end = Math.min(total, r.start + windowSize);
    picked.push(document.getText(new vscode.Range(r.start, 0, end, Number.MAX_SAFE_INTEGER)).trimEnd());
  }
  return picked;
}

function ngrams(text: string, n: number): Set<string> {
  const normalized = text.replace(/\s+/g, ' ').trim();
  const set = new Set<string>();
  for (let i = 0; i + n <= normalized.length; i++) set.add(normalized.slice(i, i + n));
  return set;
}

function jaccard(a: Set<string>, b: Set<string>): number {
  if (a.size === 0 || b.size === 0) return 0;
  let inter = 0;
  const [small, big] = a.size < b.size ? [a, b] : [b, a];
  for (const g of small) if (big.has(g)) inter++;
  return inter / (a.size + b.size - inter);
}

function takeHead(text: string, maxChars: number): string {
  if (text.length <= maxChars) return text;
  const cut = text.slice(0, maxChars);
  const nl = cut.lastIndexOf('\n');
  return nl > 0 ? cut.slice(0, nl) : cut;
}

function dirname(p: string): string {
  const idx = p.lastIndexOf('/');
  return idx >= 0 ? p.slice(0, idx) : p;
}

function extname(p: string): string {
  const base = p.slice(p.lastIndexOf('/') + 1);
  const idx = base.lastIndexOf('.');
  return idx >= 0 ? base.slice(idx) : '';
}

/** 判断文件是否应跳过补全 */
export function shouldSkipDocument(
  document: vscode.TextDocument,
  config: CopilotLiteConfig
): boolean {
  if (config.excludeLanguages.includes(document.languageId)) return true;
  if (config.excludeGlobs.length > 0) {
    const relative = vscode.workspace.asRelativePath(document.uri, false);
    for (const glob of config.excludeGlobs) {
      if (matchGlob(relative, glob)) return true;
    }
  }
  return false;
}

/** 极简 glob 匹配，支持 ** 与 * */
export function matchGlob(path: string, glob: string): boolean {
  const escaped = glob.replace(/[.+^${}()|[\]\\]/g, '\\$&');
  const pattern = escaped
    .replace(/\*\*\//g, '\u0000')
    .replace(/\*\*/g, '\u0001')
    .replace(/\*/g, '[^/]*')
    .replace(/\?/g, '.')
    .replace(/\u0000/g, '(?:.*/)?')
    .replace(/\u0001/g, '.*');
  try {
    return new RegExp(`^${pattern}$`).test(path);
  } catch {
    return false;
  }
}
