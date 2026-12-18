import * as vscode from 'vscode';

/** 一条等待以 ghost text 展示的内联结果 */
export interface PendingInline {
  uri: string;
  version: number;
  /** 触发时的光标位置，用于校验结果是否过期 */
  anchorLine: number;
  anchorCharacter: number;
  /** 要替换的范围（必须单行，InlineCompletionItem 的限制） */
  range: {
    startLine: number;
    startCharacter: number;
    endLine: number;
    endCharacter: number;
  };
  text: string;
}

/**
 * Inline Chat 生成结果与补全 Provider 之间的中转队列。
 *
 * 用法：Inline Chat 生成完成后写入，随后触发 `editor.action.inlineSuggest.trigger`，
 * Provider 在显式触发时优先读取这里的内容，从而让结果以 ghost text 呈现，
 * 用户按 Tab 即可接受（与 Copilot 的行内建议体验一致）。
 */
export class PendingInlineStore {
  private pending: PendingInline | undefined;

  set(
    document: vscode.TextDocument,
    anchor: vscode.Position,
    range: vscode.Range,
    text: string
  ): void {
    this.pending = {
      uri: document.uri.toString(),
      version: document.version,
      anchorLine: anchor.line,
      anchorCharacter: anchor.character,
      range: {
        startLine: range.start.line,
        startCharacter: range.start.character,
        endLine: range.end.line,
        endCharacter: range.end.character,
      },
      text,
    };
  }

  /**
   * 取与当前文档/光标位置匹配的内容。
   * 文档被编辑（version 变化）或光标移动后自动失效，避免展示过期结果。
   */
  peek(document: vscode.TextDocument, position: vscode.Position): PendingInline | undefined {
    const p = this.pending;
    if (!p) return undefined;
    if (p.uri !== document.uri.toString()) return undefined;
    if (p.version !== document.version) return undefined;
    if (p.anchorLine !== position.line || p.anchorCharacter !== position.character) {
      return undefined;
    }
    return p;
  }

  /** 取出并清空，保证同一条结果只消费一次 */
  take(document: vscode.TextDocument, position: vscode.Position): PendingInline | undefined {
    const p = this.peek(document, position);
    if (p) this.pending = undefined;
    return p;
  }

  get has(): boolean {
    return this.pending !== undefined;
  }

  clear(): void {
    this.pending = undefined;
  }
}
