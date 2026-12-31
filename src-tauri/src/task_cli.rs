use super::*;
use crate::session_types::SessionState;
use std::time::Duration;

fn parse(args: &[String]) -> Result<serde_json::Value, String> {
    let mut v = serde_json::json!({"level":"L0","maxRounds":1,"inputBackend":"foreground","freshStart":true});
    for pair in args.chunks(2) {
        if pair.len() != 2 || pair[1].trim().is_empty() || pair[1].starts_with("--") {
            return Err("参数缺少值".into());
        }
        let key = match pair[0].as_str() {
            "--task" => "task",
            "--route" => "routeId",
            "--queue" => "queue",
            "--rounds" if v.get("rounds").is_none() => "rounds",
            _ => return Err(format!("未知或重复参数 {}", pair[0])),
        };
        if v.get(key).is_some() {
            return Err(format!("重复参数 {}", pair[0]));
        }
        v[key] = pair[1].trim().into();
    }
    if let Some(n) = v["rounds"].as_str() {
        let n = n
            .parse::<u32>()
            .ok()
            .filter(|n| *n > 0)
            .ok_or("轮次必须为正整数")?;
        v["maxRounds"] = n.into();
    }
    match v["task"].as_str(){
        Some("shiny"|"route") if v["routeId"].is_string() && v["queue"].is_null()=>{},
        Some("boss") if v["queue"].is_string() && v["routeId"].is_null() && v["rounds"].is_null()=>{},
        Some("homestead") if args.len()==2=>{},
        _=>return Err("用法 --task shiny|route --route ID [--rounds N] 或 --task boss --queue 名称×1 或 --task homestead（家园派驻）".into())
    }
    if v["task"] == "shiny" { v["freshStart"] = false.into(); }
    Ok(v)
}

fn run(app: AppHandle, args: Vec<String>) -> Result<(), String> {
    let mut v = parse(&args)?;
    let windows: Vec<_> = list_game_windows(None)
        .into_iter()
        .filter(|w| {
            w.process_name
                .trim_end_matches(".exe")
                .eq_ignore_ascii_case("AzurPromilia")
        })
        .collect();
    if windows.len() != 1 {
        return Err(format!(
            "需要一个已启动的蓝色星原窗口，找到 {}",
            windows.len()
        ));
    }
    let hwnd = windows[0].hwnd;
    tauri::async_runtime::block_on(bind_game_window(app.clone(), Some(hwnd)))?;
    let wait = || std::thread::sleep(Duration::from_millis(500));
    if v["task"] == "homestead" {
        let mut s = tauri::async_runtime::block_on(start_auto_task(
            app.clone(),
            "homestead_dispatch".into(),
            0,
            false,
        ))?;
        while s.running {
            wait();
            s = get_auto_task_status(app.state());
        }
        return if s.fsm_state == "DONE" {
            Ok(())
        } else {
            Err(s.message)
        };
    }
    v["hwnd"] = hwnd.into();
    let request = serde_json::from_value(v).map_err(|e| e.to_string())?;
    let id = session_commands::automation_start(app, request)?.id;
    loop {
        wait();
        let s = session_commands::automation_list_sessions()
            .into_iter()
            .find(|s| s.id == id)
            .ok_or("任务会话丢失")?;
        match s.state {
            SessionState::Finished => return Ok(()),
            SessionState::Error | SessionState::Stopped => return Err(format!("任务未完成 {id}")),
            _ => {}
        }
    }
}
pub fn launch(app: AppHandle) {
    let args: Vec<_> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) != Some("--task") {
        return;
    }
    std::thread::spawn(move || {
        let result = run(app.clone(), args);
        if let Err(ref e) = result {
            eprintln!("APTools: {e}");
        }
        app.exit(if result.is_ok() { 0 } else { 1 });
    });
}
#[test]
fn queue_arguments() {
    let check = |s: &str| parse(&s.split_whitespace().map(String::from).collect::<Vec<_>>());
    for cmd in [
        "--task shiny --route test --rounds 2",
        "--task boss --queue 火岩卫×1",
        "--task homestead",
        "--task route --route test",
    ] {
        serde_json::from_value::<session_commands::StartRequest>(check(cmd).unwrap()).unwrap();
    }
    for cmd in [
        "--task shiny",
        "--task boss",
        "--task route --route x --rounds 0",
        "--task homestead --queue x",
        "--task invalid",
    ] {
        assert!(check(cmd).is_err())
    }
}
