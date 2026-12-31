import { invoke } from "@tauri-apps/api/core";
import { isTauriRuntime } from "@/services/nativeBridge";
import {
  loadTaskQueueConfig,
  type NotifyChannel,
  type TaskQueueConfig,
} from "@/modules/autotask/taskQueueConfig";

export const NOTIFY_CONFIG_CHANGED_EVENT = "aptools-notify-config-changed";

export const NOTIFY_CHANNEL_ORDER: readonly NotifyChannel[] = [
  "feishu",
  "wecom",
  "serverchan",
];

export interface NotifyChannelTutorial {
  label: string;
  shortLabel: string;
  placeholder: string;
  hint: string;
  tutorialTitle: string;
  steps: string[];
  tip?: string;
}

export const NOTIFY_CHANNEL_TUTORIALS: Record<NotifyChannel, NotifyChannelTutorial> = {
  feishu: {
    label: "飞书机器人",
    shortLabel: "飞书",
    placeholder: "https://open.feishu.cn/open-apis/bot/v2/hook/...",
    hint: "粘贴飞书群自定义机器人的 Webhook 地址",
    tutorialTitle: "如何创建飞书机器人",
    steps: [
      "1. 在飞书打开一个接收通知的群（也可新建仅自己一人的群）",
      "2. 点群右上角「···」→「设置」→「群机器人」→「添加机器人」",
      "3. 选择「自定义机器人」，填写名称（如 APtools）后点击添加",
      "4. 复制生成的 Webhook 地址（以 open.feishu.cn/open-apis/bot/v2/hook/ 开头）",
      "5. 粘贴到下方输入框，点击「发送测试通知」验证",
    ],
    tip: "若开启了安全设置中的「自定义关键词」，请将关键词设为 APtools（所有通知标题均含 APtools）",
  },
  wecom: {
    label: "企业微信",
    shortLabel: "企业微信",
    placeholder: "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...",
    hint: "粘贴企业微信群机器人的 Webhook 地址",
    tutorialTitle: "如何创建企业微信机器人",
    steps: [
      "1. 在企业微信电脑端打开目标群聊（也可拉小群或个人通知群）",
      "2. 右键群聊或点右上角「···」→「添加群机器人」→「新创建一个机器人」",
      "3. 填写机器人名称（如 APtools 通知）并点击「添加机器人」",
      "4. 复制生成的 Webhook 地址（以 qyapi.weixin.qq.com/cgi-bin/webhook/send?key= 开头）",
      "5. 粘贴到下方输入框，点击「发送测试通知」验证",
    ],
    tip: "需在手机/电脑安装企业微信即可实时弹窗提醒，完全免费无条数限制",
  },
  serverchan: {
    label: "Server酱",
    shortLabel: "Server酱",
    placeholder: "填写 SendKey（如 SCT12345...）或完整推送 URL",
    hint: "直接填 SendKey 即可自动推送至微信（sctapi.ftqq.com）",
    tutorialTitle: "如何获取 Server酱 SendKey",
    steps: [
      "1. 浏览器访问 sct.ftqq.com 并用微信扫码登录",
      "2. 进入左侧「消息通道」，按指引绑定微信推送（方糖服务号或企业微信通道）",
      "3. 进入左侧「Key & API」页面，复制你的 SendKey（SCT 开头）",
      "4. 直接将 SendKey（或完整推送 URL）粘贴到下方输入框",
      "5. 点击「发送测试通知」，手机微信收到测试消息即配置成功",
    ],
    tip: "免费版每日可推送 5 条，刷闪和任务完成提醒完全够用",
  },
};

export function emitNotifyConfigChanged(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(NOTIFY_CONFIG_CHANGED_EVENT));
  }
}

export async function sendTestNotification(
  channel: NotifyChannel,
  target: string,
): Promise<string> {
  if (!isTauriRuntime()) {
    throw new Error("当前为浏览器预览模式，请在桌面端测试推送");
  }
  const chLabel = NOTIFY_CHANNEL_TUTORIALS[channel].label;
  return invoke<string>("send_queue_notification", {
    channel,
    target: target.trim(),
    title: "APtools 通知测试",
    content: `这是一条来自 APtools 的测试消息（渠道：${chLabel}）。看到这条消息说明通知配置已生效，后续刷到闪光奇波或任务完成将自动提醒你！`,
  });
}

export async function sendConfiguredNotification(params: {
  event: "shiny" | "complete";
  title: string;
  content: string;
  configOverride?: TaskQueueConfig;
}): Promise<{ sent: boolean; skippedReason?: string; error?: string }> {
  if (!isTauriRuntime()) {
    return { sent: false, skippedReason: "not_tauri" };
  }
  const cfg = params.configOverride ?? loadTaskQueueConfig();
  if (!cfg.notifyEnabled || !cfg.notifyTarget.trim()) {
    return { sent: false, skippedReason: "disabled_or_empty" };
  }
  if (params.event === "shiny" && cfg.notifyOnShiny === false) {
    return { sent: false, skippedReason: "shiny_off" };
  }
  if (params.event === "complete" && cfg.notifyOnComplete === false) {
    return { sent: false, skippedReason: "complete_off" };
  }
  try {
    await invoke<string>("send_queue_notification", {
      channel: cfg.notifyChannel,
      target: cfg.notifyTarget.trim(),
      title: params.title,
      content: params.content,
    });
    return { sent: true };
  } catch (err) {
    return { sent: false, error: String(err) };
  }
}
