import * as vscode from 'vscode';
import { CONFIG_SECTION, CopilotLiteConfig, SECRET_KEY } from '../types';
import { SettingsDeps, SettingsPanel, FIELDS } from './settingsPanel';

/** 需要走 SecretStorage 的键 */
const SECRET_FIELDS = new Set(['apiKey']);

/** 面板可编辑的配置键（排除 secret） */
const EDITABLE_KEYS = FIELDS.filter((f) => !SECRET_FIELDS.has(f.key)).map((f) => f.key);

export interface SettingsBridgeOptions {
  getConfig: () => CopilotLiteConfig;
  secrets: vscode.SecretStorage;
  onSaved: () => Promise<void> | void;
  test: (values: Record<string, unknown>) => Promise<{ ok: boolean; message: string }>;
  log: (msg: string) => void;
}

/**
 * 可视化设置面板的扩展侧桥接：
 * - 读取当前配置（secret 不回传，只回传是否已配置）
 * - 保存时批量写入 settings.json，并触发配置重载
 */
export function createSettingsDeps(options: SettingsBridgeOptions): SettingsDeps {
  const { getConfig, secrets, onSaved, test, log } = options;

  return {
    readValues: () => {
      const config = getConfig();
      const values: Record<string, unknown> = {};
      for (const key of EDITABLE_KEYS) {
        const value = (config as unknown as Record<string, unknown>)[key];
        if (value !== undefined) values[key] = value;
      }
      return values;
    },
    isApiKeySet: async () => {
      const stored = await secrets.get(SECRET_KEY);
      if (stored) return true;
      const config = vscode.workspace.getConfiguration(CONFIG_SECTION);
      const fromSettings = (config.get<string>('apiKey', '') ?? '').trim();
      return fromSettings.length > 0;
    },

    save: async (values) => {
      const failed: string[] = [];
      const written: string[] = [];

      for (const key of EDITABLE_KEYS) {
        if (!(key in values)) continue;
        const next = values[key];

        // 每次都重新取，update 后旧实例会变陈旧
        const config = vscode.workspace.getConfiguration(CONFIG_SECTION);
        if (sameValue(config.get(key), next)) continue;

        try {
          await config.update(key, next, vscode.ConfigurationTarget.Global);
        } catch (err) {
          failed.push(`${key} 写入报错：${err instanceof Error ? err.message : String(err)}`);
          continue;
        }

        // 回读校验，避免「提示成功但没落盘」
        const after = vscode.workspace.getConfiguration(CONFIG_SECTION);
        if (sameValue(after.get(key), next)) {
          written.push(key);
        } else {
          const inspected = after.inspect(key);
          const reason =
            inspected?.workspaceValue !== undefined
              ? '被工作区设置覆盖'
              : inspected?.workspaceFolderValue !== undefined
                ? '被工作区文件夹设置覆盖'
                : '写入未生效';
          failed.push(`${key} ${reason}`);
        }
      }

      log(`设置面板：写入 ${written.length} 项${written.length ? `（${written.join(', ')}）` : ''}`);
      if (failed.length > 0) {
        log(`设置面板：失败 ${failed.length} 项 — ${failed.join('；')}`);
        throw new Error(`有 ${failed.length} 项未保存：${failed.join('；')}`);
      }
      await onSaved();
    },

    saveApiKey: async (key: string) => {
      await secrets.store(SECRET_KEY, key);
      // settings.json 里的明文 key 优先级更高，清掉以免覆盖
      const config = vscode.workspace.getConfiguration(CONFIG_SECTION);
      if ((config.get<string>('apiKey', '') ?? '').trim()) {
        await config.update('apiKey', '', vscode.ConfigurationTarget.Global);
      }
      await onSaved();
    },

    clearApiKey: async () => {
      await secrets.delete(SECRET_KEY);
      const config = vscode.workspace.getConfiguration(CONFIG_SECTION);
      if ((config.get<string>('apiKey', '') ?? '').trim()) {
        await config.update('apiKey', '', vscode.ConfigurationTarget.Global);
      }
      await onSaved();
    },

    test,
    log,
  };
}

/** 打开可视化设置面板 */
export function openSettingsPanel(options: SettingsBridgeOptions): void {
  SettingsPanel.show(createSettingsDeps(options));
}

/** 浅比较，避免无意义的写入触发配置变更事件 */
function sameValue(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (a === undefined || a === null || b === undefined || b === null) return false;
  if (typeof a === 'object' && typeof b === 'object') {
    return JSON.stringify(a) === JSON.stringify(b);
  }
  return false;
}
