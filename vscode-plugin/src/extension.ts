import * as vscode from 'vscode';
import { readConfig, validateConfig, onConfigChanged, resolveEnv } from './config';
import { CONFIG_SECTION, CopilotLiteConfig, SECRET_KEY } from './types';
import { ModelClient } from './model/client';
import { InlineCompletionProvider } from './completion/provider';
import { StatusBar } from './ui/statusBar';
import { showQuickMenu, pickModel } from './ui/menu';
import { InlineChat } from './inline/chat';
import { PendingInlineStore } from './inline/pending';
import { openSettingsPanel } from './ui/settingsBridge';

let config: CopilotLiteConfig;
let client: ModelClient;
let status: StatusBar;
let providerDisposable: vscode.Disposable | undefined;
let output: vscode.OutputChannel;
let secrets: vscode.SecretStorage;
let acceptCount = 0;
let log: (msg: string) => void = () => undefined;
let pendingInline: PendingInlineStore;
let inlineChat: InlineChat;

export async function activate(context: vscode.ExtensionContext): Promise<void> {
  secrets = context.secrets;
  output = vscode.window.createOutputChannel('Copilot Lite');
  context.subscriptions.push(output);

  config = await readConfig(secrets);
  status = new StatusBar();
  context.subscriptions.push(status);

  client = new ModelClient(() => config, output);
  context.subscriptions.push(client);

  const log_ = (msg: string) => output.appendLine(`[${new Date().toISOString()}] ${msg}`);
  log = log_;

  pendingInline = new PendingInlineStore();
  const provider = new InlineCompletionProvider(() => config, client, status, log_, pendingInline);
  const inlineChat_ = new InlineChat(() => config, client, status, pendingInline, log_);
  inlineChat = inlineChat_;
  context.subscriptions.push(inlineChat_);

  providerDisposable = vscode.languages.registerInlineCompletionItemProvider(
    { pattern: '**' },
    provider
  );
  context.subscriptions.push(providerDisposable);

  context.subscriptions.push(
    onConfigChanged(async () => {
      config = await readConfig(secrets);
      client.reset();
      status.setIdle(0);
      log(`配置已更新: provider=${config.provider}, model=${config.model}, mode=${config.apiMode}`);
      const problem = validateConfig(config);
      if (problem) log(`配置警告: ${problem}`);
    })
  );

  registerCommands(context);

  // 启动时提示配置缺失（仅一次，不打断用户）
  const problem = validateConfig(config);
  if (problem) {
    log(`配置警告: ${problem}`);
    vscode.window.setStatusBarMessage(`$(warning) Copilot Lite: ${problem}`, 8000);
  } else {
    log(`已就绪: ${config.provider} / ${config.model} / ${config.apiMode}`);
  }

  if (!config.enabled) status.setDisabled();
}

function registerCommands(context: vscode.ExtensionContext): void {
  const toggle = async () => {
    const cfg = vscode.workspace.getConfiguration(CONFIG_SECTION);
    const next = !cfg.get<boolean>('enabled', true);
    await cfg.update('enabled', next, vscode.ConfigurationTarget.Global);
    config = { ...config, enabled: next };
    if (next) status.setIdle(0);
    else status.setDisabled();
    vscode.window.setStatusBarMessage(
      `Copilot Lite 已${next ? '启用' : '禁用'}`,
      2000
    );
  };

  const setApiKey = async () => {
    const value = await vscode.window.showInputBox({
      prompt: '输入 API Key（保存到 VSCode 加密存储）',
      password: true,
      ignoreFocusOut: true,
      placeHolder: 'sk-...',
    });
    if (value === undefined) return;
    if (value.trim() === '') {
      await secrets.delete(SECRET_KEY);
      vscode.window.showInformationMessage('Copilot Lite: API Key 已清除');
    } else {
      await secrets.store(SECRET_KEY, value.trim());
      vscode.window.showInformationMessage('Copilot Lite: API Key 已保存');
    }
    config = await readConfig(secrets);
    client.reset();
  };

  const clearApiKey = async () => {
    await secrets.delete(SECRET_KEY);
    config = await readConfig(secrets);
    client.reset();
    vscode.window.showInformationMessage('Copilot Lite: API Key 已清除');
  };

  const switchModel = async () => {
    const model = await pickModel(config);
    if (!model) return;
    await vscode.workspace
      .getConfiguration(CONFIG_SECTION)
      .update('model', model, vscode.ConfigurationTarget.Global);
    config = { ...config, model };
    client.reset();
    vscode.window.setStatusBarMessage(`Copilot Lite: 模型已切换到 ${model}`, 3000);
  };

  const trigger = async () => {
    const editor = vscode.window.activeTextEditor;
    if (!editor) {
      vscode.window.showInformationMessage('Copilot Lite: 没有活动编辑器');
      return;
    }
    await vscode.commands.executeCommand('editor.action.inlineSuggest.trigger');
  };

  const openSettings = () => {
    openSettingsPanel({
      getConfig: () => config,
      secrets,
      onSaved: async () => {
        config = await readConfig(secrets);
        client.reset();
        if (config.enabled) status.setIdle(0);
        else status.setDisabled();
      },
      test: async (values) => {
        // 用面板上尚未保存的值做测试：先读真实配置，再用面板值覆盖
        const base = await readConfig(secrets);
        const probe: CopilotLiteConfig = { ...base };
        for (const [k, v] of Object.entries(values)) {
          (probe as unknown as Record<string, unknown>)[k] = v;
        }
        // 面板不回传 secret，但测试需要真实的 key
        if (!probe.apiKey) {
          probe.apiKey = (await secrets.get(SECRET_KEY)) ?? '';
        }
        if (probe.provider === 'ollama' && !probe.baseUrl) {
          probe.baseUrl = 'http://localhost:11434';
        }
        log(`测试连接：${probe.provider} / ${probe.apiMode} / ${probe.baseUrl} / ${probe.model}`);
        return client.ping(probe);
      },
      log: (msg) => log(msg),
    });
  };

  context.subscriptions.push(
    vscode.commands.registerCommand('copilotLite.toggle', toggle),
    vscode.commands.registerCommand('copilotLite.trigger', trigger),
    vscode.commands.registerCommand('copilotLite.inlineChat', () => inlineChat.run()),
    vscode.commands.registerCommand('copilotLite.setApiKey', setApiKey),
    vscode.commands.registerCommand('copilotLite.clearApiKey', clearApiKey),
    vscode.commands.registerCommand('copilotLite.switchModel', switchModel),
    vscode.commands.registerCommand('copilotLite.openSettings', openSettings),
    vscode.commands.registerCommand('copilotLite.openSettingsJson', () =>
      vscode.commands.executeCommand('workbench.action.openSettings', CONFIG_SECTION)
    ),
    vscode.commands.registerCommand('copilotLite.showMenu', () =>
      showQuickMenu(config, toggle, switchModel, setApiKey)
    ),
    // 补全项被接受时由 provider 通过 command 回调（对应 Copilot 的采用率统计）
    vscode.commands.registerCommand('copilotLite.internal.accept', (text: string) => {
      acceptCount++;
      const lines = typeof text === 'string' ? text.split('\n').length : 0;
      log(`accepted suggestion #${acceptCount} (${lines} line(s))`);
    })
  );

  // 编辑器焦点变化时更新状态栏
  context.subscriptions.push(
    vscode.window.onDidChangeActiveTextEditor((editor) => {
      if (!editor) return;
      if (!config.enabled) status.setDisabled();
      else status.setIdle(0);
    })
  );
}

export function deactivate(): void {
  providerDisposable?.dispose();
  providerDisposable = undefined;
}
