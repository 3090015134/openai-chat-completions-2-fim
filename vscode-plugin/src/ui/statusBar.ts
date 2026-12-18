import * as vscode from 'vscode';

/** 状态栏指示器，模仿 Copilot 的补全状态展示 */
export class StatusBar implements vscode.Disposable {
  private readonly item: vscode.StatusBarItem;
  private lastLatency = 0;
  private lastFromCache = false;
  private busyTimer: NodeJS.Timeout | undefined;

  constructor() {
    this.item = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
    this.item.command = 'copilotLite.showMenu';
    this.item.tooltip = 'Copilot Lite 代码补全';
    this.setIdle();
    this.item.show();
  }

  setIdle(latencyMs?: number, fromCache = false): void {
    if (latencyMs !== undefined) {
      this.lastLatency = latencyMs;
      this.lastFromCache = fromCache;
    }
    this.clearBusyTimer();
    if (this.lastFromCache) {
      this.item.text = '$(copilot) cache';
    } else if (this.lastLatency > 0) {
      this.item.text = `$(copilot) ${this.lastLatency}ms`;
    } else {
      this.item.text = '$(copilot) Copilot Lite';
    }
    this.item.backgroundColor = undefined;
  }

  setBusy(): void {
    this.clearBusyTimer();
    this.item.text = '$(sync~spin) Copilot Lite';
    // 请求卡住时不至于一直转圈
    this.busyTimer = setTimeout(() => this.setIdle(), 15000);
  }

  setError(): void {
    this.clearBusyTimer();
    this.item.text = '$(copilot) 错误';
    this.item.backgroundColor = new vscode.ThemeColor('statusBarItem.warningBackground');
  }

  setDisabled(): void {
    this.clearBusyTimer();
    this.item.text = '$(copilot) 已禁用';
    this.item.backgroundColor = undefined;
  }

  dispose(): void {
    this.clearBusyTimer();
    this.item.dispose();
  }

  private clearBusyTimer(): void {
    if (this.busyTimer) {
      clearTimeout(this.busyTimer);
      this.busyTimer = undefined;
    }
  }
}
