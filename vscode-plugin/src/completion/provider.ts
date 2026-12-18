import * as vscode from 'vscode';
import { CopilotLiteConfig } from '../types';
import { ModelClient, ModelError } from '../model/client';
import {
  collectRelatedSnippets,
  extractContext,
  findSimilarSnippets,
  shouldSkipDocument,
} from '../context';
import { StatusBar } from '../ui/statusBar';
import { PendingInlineStore } from '../inline/pending';

/**
 * 核心补全 Provider，行为对齐 Copilot：
 * - 防抖 + 请求可取消（新输入立即中断旧请求）
 * - 行中、行尾、空行均可补全
 * - 自动去重、过滤与后缀重复的内容
 * - 多候选、结果缓存、失败静默
 * - 优先消费 Inline Chat 注入的 ghost text
 */
export class InlineCompletionProvider implements vscode.InlineCompletionItemProvider {
  private consecutiveErrors = 0;

  constructor(
    private readonly getConfig: () => CopilotLiteConfig,
    private readonly client: ModelClient,
    private readonly status: StatusBar,
    private readonly log: (msg: string) => void,
    private readonly pending?: PendingInlineStore
  ) {}

  async provideInlineCompletionItems(
    document: vscode.TextDocument,
    position: vscode.Position,
    context: vscode.InlineCompletionContext,
    token: vscode.CancellationToken
  ): Promise<vscode.InlineCompletionList | undefined> {
    const config = this.getConfig();

    if (!config.enabled) return undefined;
    // 尊重 VSCode 自身的内联建议开关
    if (!vscode.workspace.getConfiguration('editor').get<boolean>('inlineSuggest.enabled', true)) {
      return undefined;
    }
    if (document.uri.scheme !== 'file' && document.uri.scheme !== 'untitled') return undefined;
    if (shouldSkipDocument(document, config)) return undefined;
    // 用户正在使用 IntelliSense 时让位，避免两个列表打架
    if (context.selectedCompletionInfo) return undefined;
    if (token.isCancellationRequested) return undefined;

    // Inline Chat 生成的结果优先以 ghost text 呈现（仅显式触发时消费）
    if (this.pending && context.triggerKind === vscode.InlineCompletionTriggerKind.Invoke) {
      const item = this.pending.take(document, position);
      if (item) {
        const range = new vscode.Range(
          new vscode.Position(item.range.startLine, item.range.startCharacter),
          new vscode.Position(item.range.endLine, item.range.endCharacter)
        );
        const inline = new vscode.InlineCompletionItem(item.text, range);
        inline.command = {
          title: 'copilot-lite.accept',
          command: 'copilotLite.internal.accept',
          arguments: [item.text],
        };
        this.log('inline chat: 消费 pending ghost text');
        this.status.setIdle();
        return new vscode.InlineCompletionList([inline]);
      }
    }

    // 自动触发时先等待防抖窗口；期间有新输入会被 VSCode 取消
    if (context.triggerKind === vscode.InlineCompletionTriggerKind.Automatic && config.debounceMs > 0) {
      await delay(config.debounceMs, token);
      if (token.isCancellationRequested) return undefined;
    }

    const ctx = extractContext(document, position, config);
    if (!ctx.prefix.trim()) return undefined;

    this.status.setBusy();
    try {
      const result = await this.client.complete(
        {
          prefix: ctx.prefix,
          suffix: ctx.suffix,
          languageId: document.languageId,
          relativePath: vscode.workspace.asRelativePath(document.uri),
          relatedSnippets: collectRelatedSnippets(document, config),
          similarSnippets: findSimilarSnippets(document, position, config),
        },
        token
      );

      if (token.isCancellationRequested) return undefined;

      this.consecutiveErrors = 0;
      this.status.setIdle(result.latencyMs, result.fromCache);

      if (result.suggestions.length === 0) return undefined;

      const items = this.toItems(
        result.suggestions.map((s: { text: string }) => s.text),
        document,
        position,
        ctx.suffix
      );
      if (items.length === 0) return undefined;

      return new vscode.InlineCompletionList(items);
    } catch (err) {
      if (token.isCancellationRequested) {
        this.status.setIdle();
        return undefined;
      }
      if (err instanceof ModelError && err.message.includes('取消')) {
        this.status.setIdle();
        return undefined;
      }

      this.status.setError();
      this.consecutiveErrors++;
      const message = err instanceof Error ? err.message : String(err);
      this.log(`completion failed: ${message}`);
      if (this.consecutiveErrors === 3) {
        vscode.window.setStatusBarMessage(`$(warning) Copilot Lite: ${message}`, 6000);
      }
      return undefined;
    }
  }

  private toItems(
    texts: string[],
    document: vscode.TextDocument,
    position: vscode.Position,
    suffix: string
  ): vscode.InlineCompletionItem[] {
    const items: vscode.InlineCompletionItem[] = [];
    const seen = new Set<string>();
    for (const text of texts) {
      const normalized = text.replace(/\r\n/g, '\n');
      if (!normalized.trim()) continue;
      const key = normalized.replace(/\s+/g, ' ').trim();
      if (seen.has(key)) continue;
      seen.add(key);

      const prepared = this.prepareItem(document, position, normalized, suffix);
      const item = new vscode.InlineCompletionItem(
        prepared.text,
        prepared.range ?? new vscode.Range(position, position)
      );
      // 接受时回调，用于统计采用率（对应 Copilot 的 telemetry）
      item.command = {
        title: 'copilot-lite.accept',
        command: 'copilotLite.internal.accept',
        arguments: [normalized],
      };
      items.push(item);
    }
    return items;
  }

  /**
   * 计算补全要替换的范围与文本。
   * 光标在行中间时，模型常返回整行而非续写，此时需要把整行替换掉，
   * 否则会插入成 `retu` + `return ...` 这种错误结果；整行情形下范围从行首开始，
   * 避免缩进重复。
   */
  private prepareItem(
    document: vscode.TextDocument,
    position: vscode.Position,
    text: string,
    _suffix: string
  ): { text: string; range?: vscode.Range } {
    const lineText = document.lineAt(position.line).text;
    const restOfLine = lineText.slice(position.character);
    const restTrimmed = restOfLine.trim();
    // 光标后没有内容时直接插入即可
    if (!restTrimmed) return { text };

    const firstLine = text.split('\n')[0];
    const indent = /^[ \t]*/.exec(lineText)?.[0] ?? '';
    const typed = lineText.slice(0, position.character).trimStart();

    // 情形一：模型重写了整行（首行以用户已输入的部分开头）
    const firstTrimmed = firstLine.trimStart();
    if (typed.length >= 2 && firstTrimmed.startsWith(typed.trimEnd())) {
      const lines = text.split('\n');
      lines[0] = firstLine.startsWith(indent) ? firstLine : indent + firstTrimmed;
      return {
        text: lines.join('\n'),
        range: new vscode.Range(
          new vscode.Position(position.line, 0),
          new vscode.Position(position.line, lineText.length)
        ),
      };
    }

    // 情形二：模型把光标后的剩余字符也吐了出来，只替换行尾
    if (firstLine.trimEnd().endsWith(restTrimmed)) {
      return {
        text,
        range: new vscode.Range(
          position,
          new vscode.Position(position.line, lineText.length)
        ),
      };
    }

    return { text };
  }
}

/** 可取消的延迟 */
function delay(ms: number, token: vscode.CancellationToken): Promise<void> {
  return new Promise((resolve) => {
    if (token.isCancellationRequested) return resolve();
    const timer = setTimeout(() => {
      sub.dispose();
      resolve();
    }, ms);
    const sub = token.onCancellationRequested(() => {
      clearTimeout(timer);
      sub.dispose();
      resolve();
    });
  });
}
