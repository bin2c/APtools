//! Isolated cloud page. No browser debugging port and no global keyboard/mouse events.
use serde_json::{json, Value};
use std::{
    io::{BufRead, BufReader, Read, Write},
    net::TcpListener,
    sync::atomic::{AtomicU64, Ordering},
    time::{Duration, Instant},
};
use tauri::{
    webview::WebviewBuilder, AppHandle, LogicalPosition, LogicalSize, Manager, WebviewUrl,
};
static EPOCH: AtomicU64 = AtomicU64::new(0);
const ID: &str = "cloud-player";

fn allowed(url: &tauri::Url) -> bool {
    url.scheme() == "https"
        && url.host_str().is_some()
        && url.username().is_empty()
        && url.password().is_none()
}
#[tauri::command]
pub async fn cloud_view(
    app: AppHandle,
    webview: tauri::Webview,
    action: String,
    url: Option<String>,
    bounds: Option<[f64; 4]>,
) -> Result<String, String> {
    if webview.label() != "main" {
        return Err("仅主窗口可操作".into());
    }
    let current = app.get_webview(ID);
    if action == "close" {
        EPOCH.fetch_add(1, Ordering::SeqCst);
        if let Some(v) = current {
            v.close().map_err(|e| e.to_string())?
        }
        return Ok(String::new());
    }
    if action == "hide" {
        if let Some(v) = current {
            v.set_position(LogicalPosition::new(-16000., 0.))
                .map_err(|e| e.to_string())?
        }
        return Ok(String::new());
    }
    #[cfg(windows)]
    if matches!(action.as_str(), "mute" | "unmute") {
        use cloud_core::Interface;
        use webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2_8;
        let view = current.ok_or("请先打开云游戏")?;
        return tauri::async_runtime::spawn_blocking(move || {
            let (tx, rx) = std::sync::mpsc::channel();
            view.with_webview(move |w| unsafe {
                let result = w
                    .controller()
                    .CoreWebView2()
                    .and_then(|core| core.cast::<ICoreWebView2_8>())
                    .and_then(|core| core.SetIsMuted(action == "mute"));
                let _ = tx.send(result.map(|_| String::new()).map_err(|e| e.to_string()));
            })
            .map_err(|e| e.to_string())?;
            rx.recv_timeout(Duration::from_secs(2))
                .map_err(|_| "音频控制超时".to_string())?
        })
        .await
        .map_err(|e| e.to_string())?;
    }
    if action == "probe" {
        return tauri::async_runtime::spawn_blocking(move || {
            let data = frame(&app)?;
            let parsed: Value = serde_json::from_str(&data).map_err(|e| e.to_string())?;
            let jpg = parsed["data"].as_str().ok_or("未取得云游戏画面")?;
            Ok(format!("data:image/jpeg;base64,{jpg}"))
        })
        .await
        .map_err(|e| e.to_string())?;
    }
    let [x, y, w, h] = bounds.ok_or("缺少显示区域")?;
    if x < 0. || y < 0. || w < 100. || h < 60. {
        return Err("显示区域过小".into());
    }
    let pos = LogicalPosition::new(x, y);
    let size = LogicalSize::new(w, h);
    if let Some(v) = current {
        if action == "open" {
            return Err("请先关闭当前云游戏".into());
        }
        v.set_bounds(tauri::Rect {
            position: pos.into(),
            size: size.into(),
        })
        .map_err(|e| e.to_string())?;
        v.show().map_err(|e| e.to_string())?;
        return Ok("已连接".into());
    }
    if action != "open" {
        return Ok(String::new());
    }
    let u = tauri::Url::parse(&url.unwrap_or_default()).map_err(|_| "网址格式无效")?;
    if !allowed(&u) {
        return Err("仅支持无内嵌账号密码的 HTTPS 网址".into());
    }
    let profile = app
        .path()
        .app_local_data_dir()
        .map_err(|e| e.to_string())?
        .join("cloud-webview");
    let child = WebviewBuilder::new(ID, WebviewUrl::External(u))
        .data_directory(profile)
        .on_navigation(|url| {
            if !allowed(url) {
                return false;
            }
            EPOCH.fetch_add(1, Ordering::SeqCst);
            true
        });
    app.get_window("main")
        .ok_or("主窗口不存在")?
        .add_child(child, pos, size)
        .map_err(|e| e.to_string())?;
    Ok("已打开".into())
}

#[cfg(windows)]
fn cdp(app: &AppHandle, method: &str, params: Value) -> Result<String, String> {
    use cloud_core::HSTRING;
    use webview2_com::CallDevToolsProtocolMethodCompletedHandler as Handler;
    let view = app.get_webview(ID).ok_or("云游戏未打开")?;
    let (tx, rx) = std::sync::mpsc::channel();
    let name = HSTRING::from(method);
    let args = HSTRING::from(params.to_string());
    view.with_webview(move |w| unsafe {
        let reply = tx.clone();
        let cb = Handler::create(Box::new(move |hr, s| {
            let _ = reply.send(hr.map(|_| s).map_err(|e| e.to_string()));
            Ok(())
        }));
        if let Err(e) = w
            .controller()
            .CoreWebView2()
            .and_then(|core| core.CallDevToolsProtocolMethod(&name, &args, &cb))
        {
            let _ = tx.send(Err(e.to_string()));
        }
    })
    .map_err(|e| e.to_string())?;
    rx.recv_timeout(Duration::from_secs(3))
        .map_err(|_| "云游戏页面无响应".to_string())?
}
#[cfg(not(windows))]
fn cdp(_: &AppHandle, _: &str, _: Value) -> Result<String, String> {
    Err("需要 Windows WebView2".into())
}

// Capture the actual stream, not the compositor (which stops on hidden WebViews).
// A fixed expression is used here. The task cannot supply its own script.
fn frame(app: &AppHandle) -> Result<String, String> {
    const SNAP: &str = r#"(() => {
      const media = [...document.querySelectorAll("video,canvas")].filter(el => {
        const r=el.getBoundingClientRect();
        return r.width>=300 && r.height>=180 && r.width*r.height>=innerWidth*innerHeight*.45
          && r.x>=-2 && r.y>=-2 && r.right<=innerWidth+2 && r.bottom<=innerHeight+2
          && (el.tagName!=="VIDEO" || (el.readyState>=2 && !el.paused));
      }).sort((a,b)=>b.clientWidth*b.clientHeight-a.clientWidth*a.clientHeight)[0];
      if(!media || document.querySelector('input[type=password]:focus'))return null;
      const r=media.getBoundingClientRect();
      const width=media.videoWidth||media.width, height=media.videoHeight||media.height;
      if(width<320||height<240)return null;
      const cv=document.createElement("canvas");
      cv.width=Math.min(1920,width);cv.height=Math.round(cv.width*height/width);
      if(cv.height>1440)return null;
      const scale=Math.min(r.width/width,r.height/height);
      const w=width*scale,h=height*scale;
      cv.getContext("2d").drawImage(media,0,0,cv.width,cv.height);
      return {data:cv.toDataURL("image/jpeg",.88).split(",")[1],
              rect:[r.x+(r.width-w)/2,r.y+(r.height-h)/2,w,h]};
    })()"#;
    let raw = cdp(
        app,
        "Runtime.evaluate",
        json!({"expression":SNAP,"returnByValue":true}),
    )?;
    let obj: Value = serde_json::from_str(&raw).map_err(|e| e.to_string())?;
    let v = &obj["result"]["value"];
    if !v["data"].is_string() {
        return Err("未检测到可读取的游戏视频或画布。请进入游戏并切换网页全屏，受保护视频和跨域内嵌页可能不支持。".into());
    }
    Ok(v.to_string())
}

// A single-use, authenticated task connection. The runner cannot execute scripts or read cookies.
pub fn channel(app: &AppHandle) -> Result<String, String> {
    if app.get_webview(ID).is_none() {
        return Err("请先打开云游戏并登录游戏".into());
    }
    let listener = TcpListener::bind("127.0.0.1:0").map_err(|e| e.to_string())?;
    listener.set_nonblocking(true).map_err(|e| e.to_string())?;
    let token = uuid::Uuid::new_v4().to_string();
    let endpoint = format!(
        "{}:{token}",
        listener.local_addr().map_err(|e| e.to_string())?.port()
    );
    let app = app.clone();
    let epoch = EPOCH.load(Ordering::SeqCst);
    std::thread::spawn(move || {
        let until = Instant::now() + Duration::from_secs(120);
        while Instant::now() < until {
            let Ok((stream, _)) = listener.accept() else {
                std::thread::sleep(Duration::from_millis(30));
                continue;
            };
            let _ = stream.set_nonblocking(false);
            let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
            let _ = stream.set_write_timeout(Some(Duration::from_secs(4)));
            let _ = stream.set_nodelay(true);
            let mut r = BufReader::new(stream);
            let mut line = String::new();
            if r.by_ref().take(128).read_line(&mut line).is_err() || line.trim() != token {
                continue;
            }
            drop(listener);
            let _ = r.get_ref().set_read_timeout(Some(Duration::from_secs(120)));
            let mut releases = std::collections::BTreeMap::<String, (&str, Value)>::new();
            loop {
                line.clear();
                if r.by_ref().take(4096).read_line(&mut line).unwrap_or(0) == 0
                    || epoch != EPOCH.load(Ordering::SeqCst)
                {
                    break;
                }
                let Ok(q) = serde_json::from_str::<Value>(&line) else {
                    break;
                };
                let (m, p) = match q[0].as_str() {
                    Some("size") => ("Page.getLayoutMetrics", json!({})),
                    Some("frame") => {
                        let Ok(data) = frame(&app) else { break };
                        if writeln!(r.get_mut(), "{data}").is_err() {
                            break;
                        }
                        continue;
                    }
                    Some("key") => ("Input.dispatchKeyEvent", q[1].clone()),
                    Some("mouse") => ("Input.dispatchMouseEvent", q[1].clone()),
                    _ => break,
                };
                if let Some(kind) = p["type"].as_str() {
                    let (button, down, release) = match kind {
                        "rawKeyDown" | "keyUp" => (
                            p["code"].as_str().unwrap_or(""),
                            kind == "rawKeyDown",
                            "keyUp",
                        ),
                        "mousePressed" | "mouseReleased" => (
                            p["button"].as_str().unwrap_or(""),
                            kind == "mousePressed",
                            "mouseReleased",
                        ),
                        _ => ("", false, ""),
                    };
                    if !button.is_empty() {
                        if down {
                            let mut up = p.clone();
                            up["type"] = json!(release);
                            if release == "mouseReleased" {
                                up["buttons"] = json!(0);
                            }
                            releases.insert(button.to_string(), (m, up));
                        } else {
                            releases.remove(button);
                        }
                    }
                }
                let Ok(data) = cdp(&app, m, p) else { break };
                if writeln!(r.get_mut(), "{data}").is_err() {
                    break;
                }
            }
            for (_, (method, params)) in releases {
                if EPOCH.load(Ordering::SeqCst) != epoch {
                    break;
                }
                let _ = cdp(&app, method, params);
            }
            break;
        }
    });
    Ok(endpoint)
}
