import * as vscode from 'vscode';
import { CopilotLiteConfig } from '../types';

export interface MenuState {
  enabled: boolean;
}

export interface MenuAction {
  action: () => unknown;
}

/** 状态栏点击后的快速菜单，模仿 Copilot 的快速操作面板 */
export async function showQuickMenu(
  config: CopilotLiteConfig,
  onToggle: () => unknown,
  onSwitchModel: () => unknown,
  onSetApiKey: () => unknown
): Promise<void> {
  const items: (vscode.QuickPickItem & MenuAction)[] = [
    {
      label: config.enabled ? '$(circle-slash) 禁用补全' : '$(check) 启用补全',
      description: config.enabled ? '当前：启用' : '当前：禁用',
      action: onToggle,
    },
    {
      label: '$(sparkle) Inline Chat',
      description: 'Ctrl+I / Cmd+I',
      action: () => vscode.commands.executeCommand('copilotLite.inlineChat'),
    },
    {
      label: '$(symbol-method) 切换模型',
      description: config.model,
      action: onSwitchModel,
    },
    {
      label: '$(key) 设置 API Key',
      description: config.apiKey ? '已配置' : '未配置',
      action: onSetApiKey,
    },
    {
      label: '$(settings-gear) 设置面板',
      description: '可视化配置',
      action: () => vscode.commands.executeCommand('copilotLite.openSettings'),
    },
    {
      label: '$(gear) 打开 VSCode 设置',
      description: 'JSON 原生配置',
      action: () => vscode.commands.executeCommand('copilotLite.openSettingsJson'),
    },
    {
      label: '$(output) 查看日志',
      action: () => vscode.commands.executeCommand('workbench.action.output.toggleOutput'),
    },
  ];

  const picked = await vscode.window.showQuickPick(items, {
    placeHolder: 'Copilot Lite',
    title: 'Copilot Lite',
  });
  if (picked) await picked.action();
}

/** 模型切换选择器 */
export async function pickModel(config: CopilotLiteConfig): Promise<string | undefined> {
  const candidates = Array.from(new Set([config.model, ...config.models])).filter(Boolean);
  const items: vscode.QuickPickItem[] = candidates.map((m) => ({
    label: m,
    description: m === config.model ? '当前' : undefined,
  }));
  items.push({
    label: '$(edit) 输入其他模型名…',
    alwaysShow: true,
  });

  const picked = await vscode.window.showQuickPick(items, {
    placeHolder: '选择补全使用的模型',
    title: 'Copilot Lite — 切换模型',
  });
  if (!picked) return undefined;
  if (picked.label.startsWith('$(edit)')) {
    return vscode.window.showInputBox({
      prompt: '输入模型名称',
      value: config.model,
      placeHolder: '例如 gpt-4o-mini / deepseek-chat / qwen2.5-coder:7b',
    });
  }
  return picked.label;
}
