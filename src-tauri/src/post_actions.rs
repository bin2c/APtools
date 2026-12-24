//! Post-queue completion actions: webhook notifications (ServerChan / Feishu / WeCom),
//! exit game, and scheduled Windows shutdown / cancel.

use std::io::Write;
use std::process::{Command, Stdio};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn build_webhook_request(
    channel: &str,
    target: &str,
    title: &str,
    content: &str,
) -> Result<(String, serde_json::Value), String> {
    let trimmed = target.trim();
    if trimmed.is_empty() {
        return Err("请先填写通知地址（SendKey 或 Webhook URL）".into());
    }
    match channel.trim().to_lowercase().as_str() {
        "serverchan" | "server_chan" => {
            let url = if trimmed.starts_with("http://") || trimmed.starts_with("https://") {
                trimmed.to_string()
            } else {
                format!("https://sctapi.ftqq.com/{trimmed}.send")
            };
            let body = serde_json::json!({
                "title": title,
                "desp": content,
            });
            Ok((url, body))
        }
        "feishu" => {
            if !(trimmed.starts_with("http://") || trimmed.starts_with("https://")) {
                return Err("飞书通知需要填写完整的机器人 Webhook URL".into());
            }
            let body = serde_json::json!({
                "msg_type": "text",
                "content": {
                    "text": format!("{title}\n\n{content}")
                }
            });
            Ok((trimmed.to_string(), body))
        }
        "wecom" | "wechat" => {
            if !(trimmed.starts_with("http://") || trimmed.starts_with("https://")) {
                return Err("微信通知需要填写完整的企业微信机器人 Webhook URL".into());
            }
            let body = serde_json::json!({
                "msgtype": "text",
                "text": {
                    "content": format!("{title}\n\n{content}")
                }
            });
            Ok((trimmed.to_string(), body))
        }
        other => Err(format!("不支持的通知渠道：{other}")),
    }
}

#[tauri::command]
pub fn send_queue_notification(
    channel: String,
    target: String,
    title: String,
    content: String,
) -> Result<String, String> {
    let (url, body) = build_webhook_request(&channel, &target, &title, &content)?;
    let payload = serde_json::to_vec(&body).map_err(|e| format!("序列化通知内容失败：{e}"))?;

    let mut cmd = Command::new("curl.exe");
    cmd.args([
        "-sS",
        "--fail-with-body",
        "--max-time",
        "15",
        "-X",
        "POST",
        "-H",
        "Content-Type: application/json; charset=utf-8",
        "--data-binary",
        "@-",
        &url,
    ])
    .stdin(Stdio::piped())
    .stdout(Stdio::piped())
    .stderr(Stdio::piped());
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("调用 curl.exe 发送通知失败：{e}"))?;
    if let Some(mut stdin) = child.stdin.take() {
        stdin
            .write_all(&payload)
            .map_err(|e| format!("写入通知负载失败：{e}"))?;
    }
    let output = child
        .wait_with_output()
        .map_err(|e| format!("等待通知请求返回失败：{e}"))?;

    let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
    if !output.status.success() {
        let detail = if !stderr.is_empty() { stderr } else { stdout };
        return Err(format!("通知发送失败：{detail}"));
    }
    Ok(if stdout.is_empty() {
        "通知已发送".to_string()
    } else {
        stdout
    })
}

#[tauri::command]
pub fn execute_post_queue_action(action: String) -> Result<String, String> {
    match action.trim().to_lowercase().as_str() {
        "none" | "" => Ok("无后续操作".into()),
        "exit_game" => {
            #[cfg(windows)]
            {
                let mut cmd = Command::new("taskkill");
                cmd.args(["/IM", "AzurPromilia.exe", "/T", "/F"])
                    .stdout(Stdio::piped())
                    .stderr(Stdio::piped())
                    .creation_flags(CREATE_NO_WINDOW);
                let out = cmd
                    .output()
                    .map_err(|e| format!("退出游戏失败：{e}"))?;
                if out.status.success() {
                    Ok("已退出蓝色星原游戏进程".into())
                } else {
                    let msg = String::from_utf8_lossy(&out.stderr).trim().to_string();
                    Ok(if msg.is_empty() {
                        "游戏进程未运行或已退出".into()
                    } else {
                        format!("退出游戏返回：{msg}")
                    })
                }
            }
            #[cfg(not(windows))]
            {
                Err("仅支持 Windows 平台退出游戏".into())
            }
        }
        "shutdown" => {
            #[cfg(windows)]
            {
                let mut cmd = Command::new("shutdown");
                cmd.args([
                    "/s",
                    "/t",
                    "60",
                    "/c",
                    "APtools 自动任务队列已全部完成，系统将在 60 秒后关机",
                ])
                .stdout(Stdio::piped())
                .stderr(Stdio::piped())
                .creation_flags(CREATE_NO_WINDOW);
                let out = cmd
                    .output()
                    .map_err(|e| format!("发起关机失败：{e}"))?;
                if out.status.success() {
                    Ok("已安排 60 秒后自动关机（可随时点击取消关机）".into())
                } else {
                    let msg = String::from_utf8_lossy(&out.stderr).trim().to_string();
                    Err(format!("关机指令失败：{msg}"))
                }
            }
            #[cfg(not(windows))]
            {
                Err("仅支持 Windows 平台自动关机".into())
            }
        }
        "cancel_shutdown" => {
            #[cfg(windows)]
            {
                let mut cmd = Command::new("shutdown");
                cmd.args(["/a"])
                    .stdout(Stdio::piped())
                    .stderr(Stdio::piped())
                    .creation_flags(CREATE_NO_WINDOW);
                let out = cmd
                    .output()
                    .map_err(|e| format!("取消关机失败：{e}"))?;
                if out.status.success() {
                    Ok("已取消计划关机".into())
                } else {
                    Ok("当前没有正在倒计时的关机计划".into())
                }
            }
            #[cfg(not(windows))]
            {
                Err("仅支持 Windows 平台".into())
            }
        }
        other => Err(format!("未知的完成后操作：{other}")),
    }
}
