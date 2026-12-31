//! Read-only summary of the Python runner's actual checkpoint (independent of SQLite notices).
use serde::{Deserialize, Serialize};
use std::io::{Read, Seek, SeekFrom};
use std::path::Path;

#[derive(Default, Deserialize)]
struct Label {
    #[serde(default)]
    name: String,
    #[serde(default)]
    rating: String,
}

#[derive(Deserialize)]
struct Progress {
    version: u32,
    batch: u32,
    counts: [u32; 3],
    target: u32,
    equipped: Vec<(String, String)>,
    #[serde(default)]
    equipped_info: Vec<Label>,
    pending_cast: Option<usize>,
    pending_swap: Option<(String, String)>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct KiboResume {
    batch: u32,
    target: u32,
    slots: Vec<Slot>,
    pending_cast: Option<usize>,
    pending_swap: bool,
    from_log: bool,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Slot {
    name: String,
    rating: String,
    name_mask: String,
    casts: u32,
}

fn log_tail(path: &Path) -> std::io::Result<String> {
    let mut file = std::fs::File::open(path)?;
    let start = file.metadata()?.len().saturating_sub(256 * 1024);
    file.seek(SeekFrom::Start(start))?;
    let mut bytes = Vec::new();
    file.take(256 * 1024).read_to_end(&mut bytes)?;
    Ok(String::from_utf8_lossy(&bytes).into_owned())
}

// Legacy saves contain name masks but no text. A log is a display hint only.
// Require an ordered selection for the same batch AND a matching progress observation.
fn log_labels(text: &str, batch: u32, counts: [u32; 3], size: usize) -> Vec<Label> {
    let prefix = format!("第 {batch} 批 · ");
    let marker = format!("{} / {} / {} · ", counts[0], counts[1], counts[2]);
    let mut names = Vec::new();
    let (mut inside, mut confirmed) = (false, false);
    for line in text.lines() {
        let Some((_, msg)) = line.split_once("  ") else {
            continue;
        };
        if msg.starts_with("原进度已备份")
            || msg.contains("重新选取第")
            || msg.contains("从 F 级重新开始")
            || msg.ends_with("· 本批完成")
            || msg.contains("中断前的换装")
        {
            names.clear();
            inside = false;
            confirmed = false;
        }
        if msg.starts_with("第 ") && msg.contains(" 批 · ") {
            if let Some(rest) = msg.strip_prefix(&prefix) {
                inside = true;
                confirmed = names.len() == size && rest.starts_with(&marker);
            } else {
                inside = false;
                confirmed = false;
                names.clear();
            }
        } else if let Some((n, value)) = msg
            .strip_prefix("第 ")
            .and_then(|s| s.split_once(" 槽已换上 "))
        {
            confirmed = false;
            if n == "1" {
                names.clear();
            }
            if !inside || n.parse::<usize>().ok() != Some(names.len() + 1) {
                names.clear();
                continue;
            }
            let Some((rating, rest)) = value.split_once(" 级「") else {
                continue;
            };
            let Some((name, _)) = rest.split_once('」') else {
                continue;
            };
            names.push(Label {
                name: name.into(),
                rating: rating.into(),
            });
        }
    }
    if confirmed {
        names
    } else {
        vec![]
    }
}

pub(crate) fn read(dir: &Path) -> Result<Option<KiboResume>, String> {
    let bytes = match std::fs::read(dir.join("奇波进度.json")) {
        Ok(data) => data,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(format!("未能读取奇波进度，原文件已保留。{e}")),
    };
    let invalid = "奇波断点格式异常，已保留原进度";
    let mut cp: Progress = serde_json::from_slice(&bytes).map_err(|_| invalid)?;
    let size = cp.equipped.len();
    if !matches!(cp.version, 1 | 2)
        || size > 3
        || cp.target == 0
        || cp.pending_cast.is_some_and(|i| i >= size)
        || cp.counts[size..].iter().any(|n| *n > 0)
        || (cp.pending_swap.is_some() && size == 3)
        || cp
            .equipped
            .iter()
            .any(|(name, _)| name.len() != 768 || !name.bytes().all(|b| b.is_ascii_hexdigit()))
    {
        return Err(invalid.into());
    }
    if size == 0 && cp.pending_swap.is_none() {
        return Ok(None);
    }
    let batch = cp.batch.checked_add(1).ok_or(invalid)?;
    let mut from_log = false;
    if cp.equipped_info.is_empty() && size > 0 {
        if let Ok(log) = log_tail(&dir.join("运行日志.txt")) {
            cp.equipped_info = log_labels(&log, batch, cp.counts, size);
            from_log = !cp.equipped_info.is_empty();
        }
    }
    if cp.equipped_info.len() != size {
        cp.equipped_info.clear();
    }
    let mut labels = cp.equipped_info.into_iter();
    let slots = cp
        .equipped
        .into_iter()
        .enumerate()
        .map(|(i, (name_mask, _))| {
            let label = labels.next().unwrap_or_default();
            Slot {
                name: label.name,
                rating: label.rating,
                name_mask,
                casts: cp.counts[i],
            }
        })
        .collect();
    Ok(Some(KiboResume {
        batch,
        target: cp.target,
        slots,
        pending_cast: cp.pending_cast.map(|n| n + 1),
        pending_swap: cp.pending_swap.is_some(),
        from_log,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    const LOG: &str = "19:16:18  第 11 批 · 0 / 0 / 0 · 按评分和列表顺序挑选奇波\n\
19:16:34  第 1 槽已换上 C 级「林蓬蓬」（图鉴待补 25 次）\n\
19:16:36  第 2 槽已换上 C 级「兔耳鳐」\n\
19:16:47  第 3 槽已换上 B 级「球飞鼠」\n\
19:16:58  第 11 批 · 1 / 1 / 0 · 等待 3 号角色施放\n\
18:00:13  第 11 批 · 1 / 1 / 0 · 按评分和列表顺序挑选奇波\n";

    #[test]
    fn old_log_requires_matching_batch_counts_and_complete_order() {
        let names = log_labels(LOG, 11, [1, 1, 0], 3);
        assert_eq!(names[0].name, "林蓬蓬");
        assert_eq!(names[1].name, "兔耳鳐");
        assert_eq!(names[2].rating, "B");
        assert!(log_labels(LOG, 1, [1, 1, 0], 3).is_empty());
        assert!(log_labels(LOG, 11, [2, 1, 0], 3).is_empty());
        for bad in [
            LOG.replace("第 2 槽", "第 3 槽"),
            format!("{LOG}00:00:00  已备份 x，重新选取第 11 批"),
            format!("{LOG}00:00:00  第 11 批 · 25 / 25 / 25 · 本批完成"),
        ] {
            assert!(log_labels(&bad, 11, [1, 1, 0], 3).is_empty());
        }
    }

    #[test]
    fn snapshot_is_read_only_and_new_names_win() {
        let dir = std::env::temp_dir().join(format!(
            "aptools-resume-test-{}-{}",
            std::process::id(),
            chrono::Utc::now().timestamp_micros()
        ));
        std::fs::create_dir(&dir).unwrap();
        let path = dir.join("奇波进度.json");
        assert!(read(&dir).unwrap().is_none());
        std::fs::write(dir.join("运行日志.txt"), LOG).unwrap();
        let pair = serde_json::json!(["ff".repeat(384), "00".repeat(1296)]);
        let mut save = serde_json::json!({"version":2, "target":25, "batch":10, "counts":[1,1,0],
            "equipped":[pair,pair,pair]});
        std::fs::write(&path, save.to_string()).unwrap();
        let snap = read(&dir).unwrap().unwrap();
        assert!(snap.from_log);
        assert_eq!(snap.batch, 11);
        assert_eq!(snap.slots[2].name, "球飞鼠");
        assert_eq!(std::fs::read_to_string(&path).unwrap(), save.to_string());
        save["equipped_info"] = serde_json::json!([{"name":"小芽狐","rating":"A"},{},{}]);
        std::fs::write(&path, save.to_string()).unwrap();
        let snap = read(&dir).unwrap().unwrap();
        assert!(!snap.from_log);
        assert_eq!(snap.slots[0].name, "小芽狐");
        assert_eq!(snap.slots[1].name, "");
        save["equipped"] = serde_json::json!([]);
        std::fs::write(&path, save.to_string()).unwrap();
        assert!(read(&dir).is_err());
        std::fs::remove_file(path).unwrap();
        std::fs::remove_file(dir.join("运行日志.txt")).unwrap();
        std::fs::remove_dir(dir).unwrap();
    }
}
