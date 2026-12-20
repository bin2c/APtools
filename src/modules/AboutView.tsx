import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Copy,
  ExternalLink,
  Github,
  Heart,
  HelpCircle,
  Info,
  MessageCircle,
  QrCode,
  RefreshCw,
  ShieldCheck,
  Tv,
  X,
} from "lucide-react";
import { nativeBridge } from "@/services/nativeBridge";
import { useAppStore } from "@/stores/useAppStore";

const APP_VERSION = "0.1.0";
const AUTHOR_QQ = "3433275204";

// TODO: 填入作者真实的 GitHub 仓库与 B 站空间链接后即可直接一键跳转
const GITHUB_REPO_URL = "";
const GITHUB_ISSUES_URL = "";
const BILIBILI_SPACE_URL = "";

const FAQ_ITEMS: Array<{ q: string; a: string }> = [
  {
    q: "为什么在顶部「选择游戏窗口」里找不到游戏，或者透明浮层盖不住游戏？",
    a: "请确认游戏运行在「无边框窗口」或「窗口模式」（独占全屏会拦截桌面透明层与部分截图）。同时建议以管理员身份启动 APtools，以便兼容以管理员权限运行的游戏窗口。",
  },
  {
    q: "自动任务或图鉴扫描中途想停下来怎么办？",
    a: "随时按下全局急停热键（设置 → 热键与后台捕获） 即可立即停止所有正在运行的后台任务，并安全释放键盘鼠标按键；若游戏切出前台，任务也会自动中止保护。",
  },
  {
    q: "杀毒软件误报或提示未知发布者怎么办？",
    a: "本软件纯本地免费开源，不注入游戏进程、不读写内存，仅使用 Windows 公开截屏接口（WGC）与本地 OCR。若被拦截，请核对下载来源是否为作者 GitHub 官方仓库后添加信任。",
  },
  {
    q: "换电脑或重装系统时，抽卡记录、图鉴与路线数据如何迁移？",
    a: "前往「设置」页面可一键打开本地数据目录或创建数据库快照备份；直接复制数据目录中的 aptools.db 即可完整迁移多账号档案与规则配置。",
  },
];

export function AboutView() {
  const updateResult = useAppStore((s) => s.updateResult);
  const checkingUpdate = useAppStore((s) => s.checkingUpdate);
  const checkUpdates = useAppStore((s) => s.checkUpdates);
  const notify = useAppStore((s) => s.notify);

  const [openFaqIdx, setOpenFaqIdx] = useState<number | null>(0);
  const [sponsorOpen, setSponsorOpen] = useState(false);
  const [alipayMissing, setAlipayMissing] = useState(false);
  const [wechatMissing, setWechatMissing] = useState(false);

  useEffect(() => {
    if (!updateResult && !checkingUpdate) {
      void checkUpdates();
    }
  }, [updateResult, checkingUpdate, checkUpdates]);

  const handleOpenExternal = async (url: string, label: string) => {
    if (!url.trim()) {
      notify(`尚未填入${label}地址，请联系作者 QQ ${AUTHOR_QQ} 或补充链接配置`);
      return;
    }
    try {
      await nativeBridge.openExternalUrl(url);
    } catch (err) {
      notify(`打开${label}失败：${String(err)}`);
    }
  };

  const handleCopyQq = async () => {
    try {
      await navigator.clipboard.writeText(AUTHOR_QQ);
      notify(`已复制联系 QQ：${AUTHOR_QQ}`);
    } catch {
      notify(`作者 QQ：${AUTHOR_QQ}`);
    }
  };

  const isLatest = updateResult ? !updateResult.hasUpdate : true;

  return (
    <div className="h-full overflow-y-auto px-6 py-5">
      <div className="max-w-4xl mx-auto space-y-5">
        {/* Header & About Us */}
        <header className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 shadow-[var(--shadow-card)] flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-4">
            <img
              src="/app-icon.png"
              alt="APtools"
              className="w-14 h-14 rounded-2xl border border-[var(--border-subtle)] object-cover shrink-0 bg-[var(--bg-elevated)]"
            />
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-[20px] font-bold text-[var(--text-primary)] tracking-tight">
                  关于我们 · APtools
                </h1>
                <span className="px-2.5 py-0.5 rounded-full text-[12px] font-semibold bg-[var(--bg-active)] text-[var(--accent)] tabular">
                  v{updateResult?.currentVersion ?? APP_VERSION}
                </span>
                {updateResult && (
                  <span
                    className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[12px] font-semibold ${
                      isLatest
                        ? "bg-[var(--success-soft)] text-[var(--success)]"
                        : "bg-[var(--warning-soft)] text-[var(--warning)]"
                    }`}
                  >
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    <span>
                      {isLatest
                        ? "当前已是最新版本"
                        : `发现新版本 v${updateResult.latestVersion}`}
                    </span>
                  </span>
                )}
              </div>
              <p className="text-[13px] text-[var(--text-secondary)]">
                面向《蓝色星原：旅谣》的开源桌面端工具箱，基于只读视觉识别与本地化数据管理构建。
              </p>
              <p className="text-[12.5px] text-[var(--text-muted)] mt-1.5">
                攻略与配装数据综合自 B站、抖音等公开内容，仅供参考。
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={checkingUpdate}
              onClick={() => void checkUpdates()}
              className="h-9 px-3.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] hover:border-[var(--accent)] text-[13px] font-medium text-[var(--text-primary)] inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${checkingUpdate ? "animate-spin" : ""}`} />
              <span>{checkingUpdate ? "检查中..." : "检查最新版本"}</span>
            </button>

            <button
              type="button"
              onClick={() => setSponsorOpen(true)}
              className="h-9 px-4 rounded-xl text-[13px] font-semibold inline-flex items-center gap-1.5 cursor-pointer transition-colors"
              style={{
                backgroundColor: "var(--accent)",
                color: "var(--accent-fg)",
              }}
            >
              <Heart className="w-4 h-4" />
              <span>打赏</span>
            </button>
          </div>
        </header>

        {/* Disclaimer & Usage Notice */}
        <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 shadow-[var(--shadow-card)] space-y-4">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-5 h-5 text-[var(--accent)]" />
            <h2 className="text-[16px] font-bold text-[var(--text-primary)]">
              免责声明与使用须知
            </h2>
          </div>

          <div className="rounded-xl border border-[var(--danger)]/40 bg-[var(--danger-soft)] px-4 py-3 flex items-center gap-2.5 text-[14px] font-bold text-[var(--danger)]">
            <AlertTriangle className="w-5 h-5 shrink-0" />
            <span>本软件是免费开源的，如果你被收费，请立即退款。</span>
          </div>

          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 p-4 space-y-2.5">
            <div className="text-[14px] font-semibold text-[var(--text-primary)]">
              使用须知
            </div>
            <ol className="list-decimal list-inside space-y-2 text-[13.5px] text-[var(--text-secondary)] leading-relaxed">
              <li>
                仅供个人使用，无修改无注入，用于学习 Python 编程、计算机视觉、UI 自动化等。
              </li>
              <li>请勿用于任何盈利性质或商业用途。</li>
              <li>
                本软件百分百纯绿色，但也有可能导致账号被封，请了解风险后使用。
              </li>
            </ol>
          </div>
        </section>

        {/* Links, Help & Contact Author */}
        <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 shadow-[var(--shadow-card)] space-y-4">
          <div className="flex items-center gap-2">
            <Info className="w-5 h-5 text-[var(--accent)]" />
            <h2 className="text-[16px] font-bold text-[var(--text-primary)]">
              版本信息、寻求帮助与联系作者
            </h2>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            {/* GitHub Link */}
            <button
              type="button"
              onClick={() => void handleOpenExternal(GITHUB_REPO_URL, "GitHub 开源仓库")}
              className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 hover:border-[var(--accent)] p-4 text-left flex items-center justify-between gap-3 cursor-pointer transition-colors"
            >
              <div className="flex items-center gap-3 min-w-0">
                <div className="w-10 h-10 rounded-xl bg-[var(--bg-panel)] border border-[var(--border-subtle)] flex items-center justify-center shrink-0 text-[var(--text-primary)]">
                  <Github className="w-5 h-5" />
                </div>
                <div className="min-w-0">
                  <div className="text-[14px] font-semibold text-[var(--text-primary)]">
                    GitHub 开源仓库
                  </div>
                  <div className="text-[12px] text-[var(--text-muted)] truncate">
                    {GITHUB_REPO_URL || "查看源码、版本发布与更新日志（待绑定仓库链接）"}
                  </div>
                </div>
              </div>
              <ExternalLink className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
            </button>

            {/* Help: GitHub Issues */}
            <button
              type="button"
              onClick={() => void handleOpenExternal(GITHUB_ISSUES_URL || GITHUB_REPO_URL, "GitHub Issues 反馈")}
              className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 hover:border-[var(--accent)] p-4 text-left flex items-center justify-between gap-3 cursor-pointer transition-colors"
            >
              <div className="flex items-center gap-3 min-w-0">
                <div className="w-10 h-10 rounded-xl bg-[var(--bg-panel)] border border-[var(--border-subtle)] flex items-center justify-center shrink-0 text-[var(--accent)]">
                  <HelpCircle className="w-5 h-5" />
                </div>
                <div className="min-w-0">
                  <div className="text-[14px] font-semibold text-[var(--text-primary)]">
                    寻求帮助 · GitHub 问题反馈
                  </div>
                  <div className="text-[12px] text-[var(--text-muted)] truncate">
                    {GITHUB_ISSUES_URL || GITHUB_REPO_URL || "提交 Bug 反馈与功能建议（待绑定链接）"}
                  </div>
                </div>
              </div>
              <ExternalLink className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
            </button>

            {/* Help: Bilibili */}
            <button
              type="button"
              onClick={() => void handleOpenExternal(BILIBILI_SPACE_URL, "B 站主页 / 私信后台")}
              className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 hover:border-[var(--accent)] p-4 text-left flex items-center justify-between gap-3 cursor-pointer transition-colors"
            >
              <div className="flex items-center gap-3 min-w-0">
                <div className="w-10 h-10 rounded-xl bg-[var(--bg-panel)] border border-[var(--border-subtle)] flex items-center justify-center shrink-0 text-[#FB7299]">
                  <Tv className="w-5 h-5" />
                </div>
                <div className="min-w-0">
                  <div className="text-[14px] font-semibold text-[var(--text-primary)]">
                    寻求帮助 · B 站后台私信
                  </div>
                  <div className="text-[12px] text-[var(--text-muted)] truncate">
                    {BILIBILI_SPACE_URL || "跳转作者 B 站空间与私信反馈（待绑定链接）"}
                  </div>
                </div>
              </div>
              <ExternalLink className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
            </button>

            {/* Contact Author QQ */}
            <button
              type="button"
              onClick={() => void handleCopyQq()}
              className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 hover:border-[var(--accent)] p-4 text-left flex items-center justify-between gap-3 cursor-pointer transition-colors"
            >
              <div className="flex items-center gap-3 min-w-0">
                <div className="w-10 h-10 rounded-xl bg-[var(--bg-panel)] border border-[var(--border-subtle)] flex items-center justify-center shrink-0 text-[#12B7F5]">
                  <MessageCircle className="w-5 h-5" />
                </div>
                <div className="min-w-0">
                  <div className="text-[14px] font-semibold text-[var(--text-primary)]">
                    联系作者 QQ：{AUTHOR_QQ}
                  </div>
                  <div className="text-[12px] text-[var(--text-muted)]">
                    点击复制 QQ 号
                  </div>
                </div>
              </div>
              <Copy className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
            </button>
          </div>
        </section>

        {/* FAQ */}
        <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] p-5 shadow-[var(--shadow-card)] space-y-3">
          <div className="flex items-center gap-2">
            <HelpCircle className="w-5 h-5 text-[var(--accent)]" />
            <h2 className="text-[16px] font-bold text-[var(--text-primary)]">
              常见问题
            </h2>
          </div>

          <div className="divide-y divide-[var(--border-subtle)] rounded-xl border border-[var(--border-subtle)] overflow-hidden">
            {FAQ_ITEMS.map((item, idx) => {
              const isOpen = openFaqIdx === idx;
              return (
                <div key={item.q} className="bg-[var(--bg-elevated)]/35">
                  <button
                    type="button"
                    onClick={() => setOpenFaqIdx(isOpen ? null : idx)}
                    className="w-full px-4 py-3 text-left flex items-center justify-between gap-3 hover:bg-[var(--bg-hover)] cursor-pointer"
                  >
                    <span className="text-[13.5px] font-semibold text-[var(--text-primary)]">
                      {item.q}
                    </span>
                    <ChevronDown
                      className={`w-4 h-4 text-[var(--text-muted)] shrink-0 transition-transform ${
                        isOpen ? "rotate-180" : ""
                      }`}
                    />
                  </button>
                  {isOpen && (
                    <div className="px-4 pb-3.5 text-[13px] text-[var(--text-secondary)] leading-relaxed">
                      {item.a}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      </div>

      {/* 打赏收款码弹窗 */}
      {sponsorOpen && (
        <div
          className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setSponsorOpen(false)}
        >
          <div
            className="w-full max-w-lg rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-panel)] p-6 shadow-2xl space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Heart className="w-5 h-5 text-[var(--danger)]" />
                <h3 className="text-[17px] font-bold text-[var(--text-primary)]">
                  打赏支持作者
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setSponsorOpen(false)}
                className="w-8 h-8 rounded-lg hover:bg-[var(--bg-hover)] flex items-center justify-center text-[var(--text-secondary)] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <p className="text-[13px] text-[var(--text-secondary)] leading-relaxed">
              APtools 永久免费开源。如果这个工具帮到了你，欢迎自愿请作者喝杯咖啡（无任何付费功能限制）。
            </p>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {/* Alipay */}
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 flex flex-col items-center gap-2.5">
                <span className="text-[13.5px] font-semibold text-[#1677FF]">
                  支付宝收款码
                </span>
                {alipayMissing ? (
                  <div className="w-44 h-44 rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-panel)] flex flex-col items-center justify-center text-center p-3 gap-1.5 text-[12px] text-[var(--text-muted)]">
                    <QrCode className="w-8 h-8 opacity-50" />
                    <span>请放入支付宝收款码</span>
                    <span className="text-[11px] break-all">
                      public/about-assets/alipay-qr.png
                    </span>
                  </div>
                ) : (
                  <img
                    src="/about-assets/alipay-qr.png"
                    alt="支付宝收款码"
                    onError={() => setAlipayMissing(true)}
                    className="w-48 h-auto max-h-[300px] rounded-xl object-contain border border-[var(--border-subtle)]"
                  />
                )}
              </div>

              {/* WeChat Pay */}
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 flex flex-col items-center gap-2.5">
                <span className="text-[13.5px] font-semibold text-[#07C160]">
                  微信收款码
                </span>
                {wechatMissing ? (
                  <div className="w-44 h-44 rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--bg-panel)] flex flex-col items-center justify-center text-center p-3 gap-1.5 text-[12px] text-[var(--text-muted)]">
                    <QrCode className="w-8 h-8 opacity-50" />
                    <span>请放入微信收款码</span>
                    <span className="text-[11px] break-all">
                      public/about-assets/wechat-qr.png
                    </span>
                  </div>
                ) : (
                  <img
                    src="/about-assets/wechat-qr.png"
                    alt="微信收款码"
                    onError={() => setWechatMissing(true)}
                    className="w-48 h-auto max-h-[300px] rounded-xl object-contain border border-[var(--border-subtle)]"
                  />
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
