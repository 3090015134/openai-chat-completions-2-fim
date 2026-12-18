import * as vscode from 'vscode';
import { CopilotLiteConfig } from '../types';
import { ModelClient, ModelError } from '../model/client';
import { StatusBar } from '../ui/statusBar';
import { PendingInlineStore } from './pending';

/** 取一行的前导空白 */
function baseIndentOf(line: string): string {
  return /^[ \t]*/.exec(line)?.[0] ?? '';
}

/** 去掉公共缩进，让模型看到相对缩进的代码 */
function dedent(code: string, indent: string): string {
  if (!indent) return code;
  return code
    .split('\n')
    .map((line) => (line.startsWith(indent) ? line.slice(indent.length) : line))
    .join('\n');
}

/**
 * 选区是否从行首缩进开始（包括只选中行首空白的情况）。
 * 若是，替换范围含缩进，首行需要补回缩进；否则首行从光标处插入，不需要补。
 */
function selectionStartsAtLineStart(
  document: vscode.TextDocument,
  selection: vscode.Selection
): boolean {
  const lineText = document.lineAt(selection.start.line).text;
  return /^[ \t]*$/.test(lineText.slice(0, selection.start.character));
}

/**
 * 按基准缩进补回前导空白。
 * skipFirst 为 true 时首行不加（因为它插在光标处，光标前已有缩进）。
 */
function reindent(code: string, indent: string, skipFirst: boolean): string {
  if (!indent) return code;
  return code
    .split('\n')
    .map((line, index) =>
      (skipFirst && index === 0) || line.trim() === '' ? line : indent + line
    )
    .join('\n');
}

/**
 * Inline Chat：在光标处按自然语言指令生成或修改代码。
 *
 * 交互对齐 Zed 的 inline assistant / Copilot 的 inline chat：
 * Ctrl+I（macOS 为 Cmd+I）唤起输入框 → 输入指令 → 结果以内联 ghost text 呈现，
 * Tab 接受、Esc 放弃。多行选区无法用 ghost text 表达替换范围，
 * 因此直接应用编辑并提供撤销入口。
 */
export class InlineChat implements vscode.Disposable {
  constructor(
    private readonly getConfig: () => CopilotLiteConfig,
    private readonly client: ModelClient,
    private readonly status: StatusBar,
    private readonly pending: PendingInlineStore,
    private readonly log: (msg: string) => void
  ) {}

  dispose(): void {
    this.pending.clear();
  }

  /** 命令入口 */
  async run(): Promise<void> {
    const editor = vscode.window.activeTextEditor;
    if (!editor) {
      vscode.window.showInformationMessage('Copilot Lite: 没有活动编辑器');
      return;
    }

    const config = this.getConfig();
    if (!config.enabled) {
      vscode.window.showInformationMessage('Copilot Lite: 插件已禁用，请先启用');
      return;
    }

    const selection = editor.selection;
    const hasSelection = !selection.isEmpty;
    const mode: 'generate' | 'edit' = hasSelection ? 'edit' : 'generate';

    const instruction = await vscode.window.showInputBox({
      title: 'Copilot Lite Inline Chat',
      prompt: hasSelection
        ? `描述要如何修改选中的 ${countLines(editor, selection)} 行代码（Enter 提交，Esc 取消）`
        : '描述要在光标处生成什么代码（Enter 提交，Esc 取消）',
      placeHolder: hasSelection ? '例如：改成 async/await 并加错误处理' : '例如：写一个防抖函数',
      ignoreFocusOut: true,
      validateInput: (value) => (value.trim() ? undefined : '请输入指令'),
    });
    if (instruction === undefined) return;
    const text = instruction.trim();
    if (!text) return;

    // 收集上下文
    const document = editor.document;
    const position = selection.active;
    const versionAtStart = document.version;
    const relativePath = vscode.workspace.asRelativePath(document.uri);

    let code = '';
    let baseIndent = '';
    if (hasSelection) {
      code = document.getText(selection);
      baseIndent = baseIndentOf(document.lineAt(selection.start.line).text);
      code = dedent(code, baseIndent);
    }

    const prefix = hasSelection ? '' : linePrefix(document, position, config);
    const suffix = hasSelection ? '' : lineSuffix(document, position, config);

    const modelName = config.inlineChatModel || config.model;
    this.status.setBusy();

    let result: string;
    try {
      // 生成整段代码较慢，给一个带取消按钮的进度提示
      result = await vscode.window.withProgress(
        {
          location: vscode.ProgressLocation.Notification,
          title: `Copilot Lite: ${modelName} 生成中`,
          cancellable: true,
        },
        async (_progress, cancelToken) => {
          const response = await this.client.edit(
            {
              instruction: text,
              code,
              languageId: document.languageId,
              relativePath,
              prefix,
              suffix,
              mode,
              config,
            },
            cancelToken
          );
          this.log(
            `inline chat: ${response.latencyMs}ms, mode=${mode}, ${response.text.length} chars`
          );
          return response.text;
        }
      );
    } catch (err) {
      this.status.setError();
      const message = err instanceof ModelError ? err.message : String(err);
      this.log(`inline chat failed: ${message}`);
      if (message.includes('取消')) {
        vscode.window.setStatusBarMessage('Copilot Lite: 已取消', 2000);
      } else {
        vscode.window.showErrorMessage(`Copilot Lite Inline Chat: ${message}`);
      }
      return;
    }

    this.status.setIdle();
    if (!result.trim()) {
      vscode.window.showInformationMessage('Copilot Lite: 模型没有返回内容');
      return;
    }

    // 生成期间文档被修改或光标已移动时，插入位置已失效，不再应用
    const anchorDoc = vscode.window.activeTextEditor?.document;
    const anchorPos = vscode.window.activeTextEditor?.selection.active;
    const stillValid =
      anchorDoc?.uri.toString() === document.uri.toString() &&
      document.version === versionAtStart &&
      anchorPos !== undefined &&
      anchorPos.isEqual(position);
    if (!stillValid) {
      this.log('inline chat: 生成期间文档或光标已变化，丢弃结果');
      vscode.window.showWarningMessage(
        'Copilot Lite: 生成期间代码已改动，结果已丢弃（请重新触发）'
      );
      return;
    }

    if (mode === 'edit' && countNewlines(document.getText(selection)) > 0) {
      // 多行选区：InlineCompletionItem.range 必须单行，无法用 ghost text 表达，直接应用
      await this.applyDirectly(editor, selection, reindent(result, baseIndent, false), text);
      return;
    }

    // 用户关闭了内联建议时 ghost text 无法展示，直接应用编辑
    const inlineSuggestOn = vscode.workspace
      .getConfiguration('editor')
      .get<boolean>('inlineSuggest.enabled', true);
    if (!inlineSuggestOn) {
      const target = hasSelection ? selection : new vscode.Range(position, position);
      const refIndent = baseIndentOf(
        document.lineAt(hasSelection ? selection.start.line : position.line).text
      );
      const skipFirst = hasSelection
        ? !selectionStartsAtLineStart(document, selection)
        : true;
      const indented = reindent(result, refIndent, skipFirst);
      this.log('inline chat: 内联建议已禁用，直接应用编辑');
      await this.applyDirectly(editor, target, indented, text);
      return;
    }

    // 单行或无选区：以 ghost text 呈现，等待 Tab 接受
    const skipFirst = hasSelection
      ? !selectionStartsAtLineStart(document, selection)
      : true;
    const range = hasSelection ? selection : new vscode.Range(position, position);
    const refIndent = baseIndentOf(
      document.lineAt(hasSelection ? selection.start.line : position.line).text
    );
    const insert = reindent(result, refIndent, skipFirst);
    this.pending.set(document, position, range, insert);
    this.log(`inline chat: 已注入 ghost text，等待 Tab 接受`);

    // 触发内联建议；provider 会优先消费 pending 队列
    try {
      await vscode.commands.executeCommand('editor.action.inlineSuggest.trigger');
    } catch (err) {
      // 命令不可用（如被禁用）时降级为直接应用
      this.pending.clear();
      this.log(`inline chat: 触发内联建议失败（${String(err)}），降级为直接应用`);
      await this.applyDirectly(editor, range, insert, text);
    }
  }

  /** 多行替换：直接写文档，并给出撤销入口 */
  private async applyDirectly(
    editor: vscode.TextEditor,
    target: vscode.Range | vscode.Selection,
    text: string,
    instruction: string
  ): Promise<void> {
    const original = editor.document.getText(target);
    if (original === text) {
      vscode.window.showInformationMessage('Copilot Lite: 代码没有变化');
      return;
    }

    const ok = await editor.edit((builder) => {
      builder.replace(target, text);
    });
    if (!ok) {
      vscode.window.showErrorMessage('Copilot Lite: 应用编辑失败');
      return;
    }

    this.log(`inline chat: 已替换 ${countNewlines(original) + 1} 行（指令: ${instruction}）`);
    const choice = await vscode.window.showInformationMessage(
      `Copilot Lite: 已应用 Inline Chat 修改（${countNewlines(text) + 1} 行）`,
      '撤销'
    );
    if (choice === '撤销') {
      await vscode.commands.executeCommand('undo');
    }
  }
}

function countNewlines(text: string): number {
  return (text.match(/\n/g) ?? []).length;
}

function countLines(editor: vscode.TextEditor, selection: vscode.Selection): number {
  return selection.end.line - selection.start.line + 1;
}

/** 光标前的上下文：取前若干行 + 当前行光标前部分 */
function linePrefix(
  document: vscode.TextDocument,
  position: vscode.Position,
  config: CopilotLiteConfig
): string {
  const startLine = Math.max(0, position.line - config.prefixLines);
  const range = new vscode.Range(new vscode.Position(startLine, 0), position);
  return truncateHead(document.getText(range), config.maxPrefixChars);
}

/** 光标后的上下文 */
function lineSuffix(
  document: vscode.TextDocument,
  position: vscode.Position,
  config: CopilotLiteConfig
): string {
  const endLine = Math.min(document.lineCount - 1, position.line + config.suffixLines);
  const range = new vscode.Range(position, document.lineAt(endLine).range.end);
  return truncateTail(document.getText(range), config.maxSuffixChars);
}

function truncateHead(text: string, max: number): string {
  return text.length <= max ? text : text.slice(text.length - max);
}

function truncateTail(text: string, max: number): string {
  return text.length <= max ? text : text.slice(0, max);
}
