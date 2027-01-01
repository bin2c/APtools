use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::Path;
use std::sync::{Mutex, OnceLock};

use rusqlite::{params, Connection, OptionalExtension};
use serde::Deserialize;
use thiserror::Error;

const EGG_SNAP_EXACT_RADIUS_M: f64 = 55.0;
const EGG_SNAP_FALLBACK_RADIUS_M: f64 = 95.0;
const EGG_SAME_NEST_CANVAS_EPS: f64 = 24.0;

#[derive(Debug, Clone, Deserialize)]
struct KnownEggNest {
    id: String,
    region: String,
    cx: f64,
    cy: f64,
}

#[derive(Debug, Clone)]
enum EggSnapResult {
    Matched { id: String, cx: f64, cy: f64 },
    Rejected,
    Uncataloged,
}

fn known_egg_nests() -> &'static HashMap<String, Vec<KnownEggNest>> {
    static CATALOG: OnceLock<HashMap<String, Vec<KnownEggNest>>> = OnceLock::new();
    CATALOG.get_or_init(|| {
        let raw = include_str!("../../engine/automation/config/egg_nests_canvas.json");
        let items: Vec<KnownEggNest> = serde_json::from_str(raw).unwrap_or_default();
        let mut by_region: HashMap<String, Vec<KnownEggNest>> = HashMap::new();
        for item in items {
            by_region.entry(item.region.clone()).or_default().push(item);
        }
        by_region
    })
}

fn region_map_meters(region: &str) -> f64 {
    match region {
        "xysg" => 2100.0,
        "fls" => 2500.0,
        "xll" => 1400.0,
        _ => 2500.0,
    }
}

fn snap_egg_to_known_nest(
    region: &str,
    x: f64,
    y: f64,
    max_radius_m: f64,
    excluded_nests: &HashSet<String>,
) -> EggSnapResult {
    let Some(nests) = known_egg_nests().get(region) else {
        return EggSnapResult::Uncataloged;
    };
    let px_per_m = 8192.0 / region_map_meters(region);
    let limit_px = max_radius_m * px_per_m;
    let mut best: Option<(f64, &KnownEggNest)> = None;
    for nest in nests {
        if excluded_nests.contains(&nest.id) {
            continue;
        }
        let dist = ((x - nest.cx).powi(2) + (y - nest.cy).powi(2)).sqrt();
        if dist <= limit_px && best.map_or(true, |(best_d, _)| dist < best_d) {
            best = Some((dist, nest));
        }
    }
    match best {
        Some((_, nest)) => EggSnapResult::Matched {
            id: nest.id.clone(),
            cx: (nest.cx * 10.0).round() / 10.0,
            cy: (nest.cy * 10.0).round() / 10.0,
        },
        None => EggSnapResult::Rejected,
    }
}

use crate::models::{
    AccountProfileSummary, AlarmRule, AppSettings, AutoTaskCheckpoint, CoverageStroke,
    CustomRouteMap, GachaAccountSummary, GachaImportResult, GachaRecord, KiboProgressEntry,
    MapCoverageData, RouteLine, ScheduleTask, StaminaProfile, StarCalendarDayEntry,
    StarCalendarSnapshot, StarMapMarker, WeeklyResourceSnapshot,
};

pub fn normalize_uid(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        "default".to_string()
    } else {
        trimmed.to_string()
    }
}

#[derive(Debug, Error)]
pub enum DbError {
    #[error("SQLite error: {0}")]
    Sql(#[from] rusqlite::Error),
    #[error("Serialization error: {0}")]
    Serde(#[from] serde_json::Error),
    #[error("Database lock poisoned")]
    LockPoisoned,
}

pub struct Database {
    conn: Mutex<Connection>,
    active_uid: Mutex<String>,
}

impl Database {
    pub fn open(path: &Path) -> Result<Self, DbError> {
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let conn = Connection::open(path)?;
        conn.pragma_update(None, "journal_mode", "WAL")?;
        conn.pragma_update(None, "foreign_keys", "ON")?;
        conn.pragma_update(None, "busy_timeout", 5000)?;

        let db = Self {
            conn: Mutex::new(conn),
            active_uid: Mutex::new("default".to_string()),
        };
        db.migrate()?;
        db.seed_defaults()?;
        if let Ok(settings) = db.load_settings() {
            let uid = normalize_uid(&settings.active_uid);
            if let Ok(mut g) = db.active_uid.lock() {
                *g = uid.clone();
            }
            if uid != "default" {
                db.adopt_orphaned_default_star_data(&uid);
            }
        }
        Ok(db)
    }

    #[cfg(test)]
    pub fn open_in_memory() -> Result<Self, DbError> {
        let conn = Connection::open_in_memory()?;
        let db = Self {
            conn: Mutex::new(conn),
            active_uid: Mutex::new("default".to_string()),
        };
        db.migrate()?;
        db.seed_defaults()?;
        if let Ok(settings) = db.load_settings() {
            let uid = normalize_uid(&settings.active_uid);
            if let Ok(mut g) = db.active_uid.lock() {
                *g = uid.clone();
            }
            if uid != "default" {
                db.adopt_orphaned_default_star_data(&uid);
            }
        }
        Ok(db)
    }

    pub fn get_active_uid(&self) -> String {
        self.active_uid
            .lock()
            .map(|g| normalize_uid(&g))
            .unwrap_or_else(|_| "default".to_string())
    }

    fn migrate(&self) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        conn.execute_batch(
            r#"
            CREATE TABLE IF NOT EXISTS schema_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS kv_settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS alarm_rules (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                trigger_value TEXT NOT NULL,
                sound_file TEXT NOT NULL DEFAULT 'builtin:chime',
                repeat_count INTEGER NOT NULL DEFAULT 2,
                volume INTEGER NOT NULL DEFAULT 80
            );

            CREATE TABLE IF NOT EXISTS gacha_records_v2 (
                uid TEXT NOT NULL,
                record_id TEXT NOT NULL,
                reward_index INTEGER NOT NULL,
                gacha_type INTEGER NOT NULL,
                pool_id INTEGER NOT NULL,
                pool_name TEXT NOT NULL,
                item_type INTEGER NOT NULL,
                item_id INTEGER NOT NULL,
                item_name TEXT NOT NULL,
                stars INTEGER NOT NULL,
                pulled_at_unix INTEGER NOT NULL,
                display_time_utc8 TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'import',
                PRIMARY KEY (uid, record_id, reward_index)
            );

            CREATE TABLE IF NOT EXISTS gacha_ocr_order (
                uid TEXT NOT NULL, record_id TEXT NOT NULL, reward_index INTEGER NOT NULL,
                draw_order INTEGER NOT NULL,
                PRIMARY KEY(uid, record_id, reward_index),
                FOREIGN KEY(uid, record_id, reward_index)
                    REFERENCES gacha_records_v2(uid, record_id, reward_index) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_gacha_v2_uid_type_time
                ON gacha_records_v2(uid, gacha_type, pulled_at_unix, record_id, reward_index);

            CREATE TABLE IF NOT EXISTS kibo_progress_v4 (
                uid TEXT NOT NULL DEFAULT 'default',
                kibo_id TEXT NOT NULL,
                skill_casts INTEGER NOT NULL DEFAULT 0,
                target_casts INTEGER NOT NULL DEFAULT 50,
                shiny_owned INTEGER NOT NULL DEFAULT 0,
                pinned INTEGER NOT NULL DEFAULT 0,
                codex_no TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL DEFAULT '',
                rank_label TEXT NOT NULL DEFAULT '',
                unlocked INTEGER NOT NULL DEFAULT 1,
                skill_mission_target INTEGER NOT NULL DEFAULT 50,
                star_bond_count INTEGER NOT NULL DEFAULT 0,
                star_bond_target INTEGER NOT NULL DEFAULT 5,
                level_current INTEGER NOT NULL DEFAULT 0,
                level_target INTEGER NOT NULL DEFAULT 0,
                potential_count INTEGER NOT NULL DEFAULT 0,
                potential_target INTEGER NOT NULL DEFAULT 0,
                potential_rank TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (uid, kibo_id)
            );

            CREATE TABLE IF NOT EXISTS aptools_accounts (
                uid TEXT PRIMARY KEY,
                label TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                last_used_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS star_detections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uid TEXT NOT NULL DEFAULT 'default',
                region TEXT,
                pos_x REAL,
                pos_y REAL,
                confidence REAL NOT NULL,
                game_day TEXT NOT NULL,
                detected_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS star_map_markers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uid TEXT NOT NULL DEFAULT 'default',
                game_day TEXT NOT NULL,
                region TEXT NOT NULL,
                x REAL NOT NULL,
                y REAL NOT NULL,
                score REAL NOT NULL DEFAULT 0,
                route_id TEXT NOT NULL DEFAULT '',
                route_name TEXT NOT NULL DEFAULT '',
                detected_at TEXT NOT NULL,
                evidence_path TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_star_map_markers_uid_day
                ON star_map_markers(uid, game_day);

            CREATE TABLE IF NOT EXISTS star_calendar_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uid TEXT NOT NULL DEFAULT 'default',
                game_day TEXT NOT NULL,
                region TEXT NOT NULL,
                marker_count INTEGER NOT NULL DEFAULT 0,
                file_path TEXT NOT NULL,
                route_name TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_star_snapshots_uid_file
                ON star_calendar_snapshots(uid, file_path);

            CREATE TABLE IF NOT EXISTS custom_route_maps (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                region TEXT NOT NULL,
                routes_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS map_coverage (
                region TEXT PRIMARY KEY,
                game_day TEXT NOT NULL,
                mount_radius REAL NOT NULL DEFAULT 55.0,
                strokes_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS egg_silent_tracks (
                uid TEXT NOT NULL DEFAULT 'default',
                game_day TEXT NOT NULL,
                region TEXT NOT NULL,
                points_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (uid, game_day, region)
            );

            CREATE TABLE IF NOT EXISTS stamina_profile_v2 (
                profile_id TEXT PRIMARY KEY,
                current_value INTEGER NOT NULL DEFAULT 150,
                max_value INTEGER NOT NULL DEFAULT 300,
                regen_seconds INTEGER NOT NULL DEFAULT 360,
                anchor_utc_ms INTEGER NOT NULL,
                alert_threshold INTEGER NOT NULL DEFAULT 280,
                lead_minutes INTEGER NOT NULL DEFAULT 30,
                alert_enabled INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS schedule_tasks_v2 (
                uid TEXT NOT NULL DEFAULT 'default',
                id TEXT NOT NULL,
                title TEXT NOT NULL,
                cadence TEXT NOT NULL,
                completed_period TEXT,
                sort_order INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (uid, id)
            );

            CREATE TABLE IF NOT EXISTS auto_task_checkpoints (
                task_id TEXT PRIMARY KEY,
                task_name TEXT NOT NULL,
                step_index INTEGER NOT NULL DEFAULT 0,
                total_steps INTEGER NOT NULL DEFAULT 0,
                state TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS weekly_resources_v1 (
                profile_id TEXT PRIMARY KEY,
                week_key TEXT NOT NULL,
                remnant_remaining INTEGER NOT NULL DEFAULT 3,
                remnant_total INTEGER NOT NULL DEFAULT 3,
                blue_keystones INTEGER NOT NULL DEFAULT 0,
                gold_keystones INTEGER NOT NULL DEFAULT 0,
                commission_hotkey TEXT NOT NULL DEFAULT 'F1',
                updated_at_ms INTEGER NOT NULL DEFAULT 0,
                last_note TEXT NOT NULL DEFAULT '',
                account_level INTEGER,
                account_exp INTEGER,
                account_exp_max INTEGER,
                home_level INTEGER,
                account_name TEXT
            );
            "#,
        )?;
        for col in ["account_level", "account_exp", "account_exp_max", "home_level"] {
            let _ = conn.execute(
                &format!("ALTER TABLE weekly_resources_v1 ADD COLUMN {col} INTEGER"),
                [],
            );
        }
        let _ = conn.execute(
            "ALTER TABLE weekly_resources_v1 ADD COLUMN account_name TEXT",
            [],
        );
        // Migrate old v5 defaults: stamina 240 -> 300 (10/hr) and monitor label -> 特殊奇波监控
        let _ = conn.execute(
            "UPDATE stamina_profile_v2
             SET max_value = 300,
                 regen_seconds = 360,
                 alert_threshold = CASE WHEN alert_threshold = 220 THEN 280 ELSE alert_threshold END
             WHERE max_value = 240",
            [],
        );
        let _ = conn.execute(
            "UPDATE alarm_rules SET name = '特殊奇波监控警报' WHERE id = 'star-shiny-alert' AND name LIKE '%星彩%'",
            [],
        );
        // Ensure star_detections.uid exists on upgraded DBs before creating UID index
        let mut star_cols = std::collections::HashSet::new();
        {
            let mut col_stmt = conn.prepare("PRAGMA table_info(star_detections)")?;
            let col_rows = col_stmt.query_map([], |row| row.get::<_, String>(1))?;
            for c in col_rows {
                star_cols.insert(c?);
            }
        }
        if !star_cols.contains("uid") {
            conn.execute(
                "ALTER TABLE star_detections ADD COLUMN uid TEXT NOT NULL DEFAULT 'default'",
                [],
            )?;
        }
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_star_detections_uid_day ON star_detections(uid, game_day)",
            [],
        )?;

        let prev_schema_ver: i32 = conn
            .query_row(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'",
                [],
                |row| row.get::<_, String>(0),
            )
            .ok()
            .and_then(|s| s.parse::<i32>().ok())
            .unwrap_or(0);

        if prev_schema_ver < 9 {
            // Migrate legacy kibo_progress_v3 (if present) -> kibo_progress_v4 under 'default' UID
            let has_kibo_v3: i64 = conn.query_row(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='kibo_progress_v3'",
                [],
                |r| r.get(0),
            )?;
            if has_kibo_v3 > 0 {
                let mut v3_cols = std::collections::HashSet::new();
                {
                    let mut stmt = conn.prepare("PRAGMA table_info(kibo_progress_v3)")?;
                    let rows = stmt.query_map([], |row| row.get::<_, String>(1))?;
                    for c in rows {
                        v3_cols.insert(c?);
                    }
                }
                for (col_name, col_def) in [
                    ("codex_no", "TEXT NOT NULL DEFAULT ''"),
                    ("name", "TEXT NOT NULL DEFAULT ''"),
                    ("rank_label", "TEXT NOT NULL DEFAULT ''"),
                    ("unlocked", "INTEGER NOT NULL DEFAULT 1"),
                    ("skill_mission_target", "INTEGER NOT NULL DEFAULT 50"),
                    ("star_bond_count", "INTEGER NOT NULL DEFAULT 0"),
                    ("star_bond_target", "INTEGER NOT NULL DEFAULT 5"),
                    ("level_current", "INTEGER NOT NULL DEFAULT 0"),
                    ("level_target", "INTEGER NOT NULL DEFAULT 0"),
                    ("potential_count", "INTEGER NOT NULL DEFAULT 0"),
                    ("potential_target", "INTEGER NOT NULL DEFAULT 0"),
                    ("potential_rank", "TEXT NOT NULL DEFAULT ''"),
                ] {
                    if !v3_cols.contains(col_name) {
                        let sql = format!("ALTER TABLE kibo_progress_v3 ADD COLUMN {col_name} {col_def}");
                        conn.execute(&sql, [])?;
                    }
                }
                conn.execute(
                    "INSERT OR IGNORE INTO kibo_progress_v4 (
                        uid, kibo_id, skill_casts, target_casts, shiny_owned, pinned,
                        codex_no, name, rank_label, unlocked,
                        skill_mission_target, star_bond_count, star_bond_target,
                        level_current, level_target, potential_count, potential_target, potential_rank,
                        updated_at
                     )
                     SELECT 'default', kibo_id, skill_casts, target_casts, shiny_owned, pinned,
                            codex_no, name, rank_label, unlocked,
                            skill_mission_target, star_bond_count, star_bond_target,
                            level_current, level_target, potential_count, potential_target, potential_rank,
                            updated_at
                     FROM kibo_progress_v3",
                    [],
                )?;
            }

            let has_azpr_accounts: i64 = conn.query_row(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='azpr_accounts'",
                [],
                |r| r.get(0),
            )?;
            if has_azpr_accounts > 0 {
                conn.execute(
                    "INSERT OR IGNORE INTO aptools_accounts (uid, label, created_at, last_used_at)
                     SELECT uid, label, created_at, last_used_at FROM azpr_accounts",
                    [],
                )?;
            }

            let has_sched_v1: i64 = conn.query_row(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='schedule_tasks'",
                [],
                |r| r.get(0),
            )?;
            if has_sched_v1 > 0 {
                conn.execute(
                    "INSERT OR IGNORE INTO schedule_tasks_v2 (uid, id, title, cadence, completed_period, sort_order)
                     SELECT 'default', id, title, cadence, completed_period, sort_order FROM schedule_tasks",
                    [],
                )?;
            }
        }

        conn.execute(
            "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('schema_version', '10')",
            [],
        )?;
        Ok(())
    }

    fn seed_schedule_defaults_conn(conn: &Connection, uid: &str) -> Result<(), DbError> {
        let count: i64 = conn.query_row(
            "SELECT COUNT(*) FROM schedule_tasks_v2 WHERE uid = ?1",
            params![uid],
            |r| r.get(0),
        )?;
        if count == 0 {
            let defaults = [
                ("daily-commission", "每日活跃委托与签到领奖", "daily", 1),
                ("daily-stamina", "清理体力副本 / 养成素材", "daily", 2),
                ("daily-home", "家园采集与奇波孵蛋收取", "daily", 3),
                ("daily-shiny-sweep", "新芽山谷 / 弗利斯星彩扫图", "daily", 4),
                ("weekly-boss", "周本首领与高难挑战次数", "weekly", 10),
                ("weekly-shop", "每周商店星彩卡与育成道具兑换", "weekly", 11),
            ];
            for (id, title, cadence, order) in defaults {
                conn.execute(
                    "INSERT OR IGNORE INTO schedule_tasks_v2 (uid, id, title, cadence, completed_period, sort_order)
                     VALUES (?1, ?2, ?3, ?4, NULL, ?5)",
                    params![uid, id, title, cadence, order],
                )?;
            }
        }
        Ok(())
    }

    fn seed_defaults(&self) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let alarm_count: i64 =
            conn.query_row("SELECT COUNT(*) FROM alarm_rules", [], |r| r.get(0))?;
        if alarm_count == 0 {
            let defaults = vec![
                AlarmRule {
                    id: "stamina-near-full".to_string(),
                    name: "体力将满预警".to_string(),
                    category: "stamina".to_string(),
                    enabled: true,
                    trigger_value: "满体前 30 分钟".to_string(),
                    sound_file: "builtin:chime".to_string(),
                    repeat_count: 2,
                    volume: 80,
                },
                AlarmRule {
                    id: "star-shiny-alert".to_string(),
                    name: "特殊奇波监控警报".to_string(),
                    category: "star_monitor".to_string(),
                    enabled: true,
                    trigger_value: "识别置信度 ≥ 0.90".to_string(),
                    sound_file: "builtin:rare-alert".to_string(),
                    repeat_count: 3,
                    volume: 95,
                },
                AlarmRule {
                    id: "daily-reset-0400".to_string(),
                    name: "每日 04:00 刷新提醒".to_string(),
                    category: "schedule".to_string(),
                    enabled: false,
                    trigger_value: "04:00 (UTC+8)".to_string(),
                    sound_file: "builtin:soft-bell".to_string(),
                    repeat_count: 1,
                    volume: 65,
                },
            ];
            for rule in defaults {
                conn.execute(
                    "INSERT INTO alarm_rules (id, name, category, enabled, trigger_value, sound_file, repeat_count, volume)
                     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
                    params![
                        rule.id,
                        rule.name,
                        rule.category,
                        if rule.enabled { 1 } else { 0 },
                        rule.trigger_value,
                        rule.sound_file,
                        rule.repeat_count,
                        rule.volume
                    ],
                )?;
            }
        }

        let now = chrono::Utc::now().to_rfc3339();
        conn.execute(
            "INSERT OR IGNORE INTO aptools_accounts (uid, label, created_at, last_used_at)
             VALUES ('default', '默认账号', ?1, ?1)",
            params![now],
        )?;
        Self::seed_schedule_defaults_conn(&conn, "default")?;
        let _ = Self::sanitize_egg_markers_conn(&conn);
        Ok(())
    }

    /// Snap existing egg markers in cataloged regions to fixed egg nests,
    /// collapsing duplicates onto one canonical locked marker per (uid, game_day, region, nest)
    /// and removing false positives outside known fixed nests.
    fn sanitize_egg_markers_conn(conn: &Connection) -> Result<usize, DbError> {
        let has_egg_fixes: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='egg_fixes'",
                [],
                |row| row.get(0),
            )
            .unwrap_or(0);
        let sql = if has_egg_fixes > 0 {
            "SELECT m.id, m.uid, m.game_day, m.region, m.x, m.y, m.score, m.route_id, COALESCE(f.samples, 0)
             FROM star_map_markers m
             LEFT JOIN egg_fixes f ON f.marker_id = m.id
             WHERE m.route_id LIKE 'egg:%'"
        } else {
            "SELECT m.id, m.uid, m.game_day, m.region, m.x, m.y, m.score, m.route_id, 0
             FROM star_map_markers m
             WHERE m.route_id LIKE 'egg:%'"
        };
        let rows = {
            let mut stmt = conn.prepare(sql)?;
            let mapped = stmt.query_map([], |row| {
                Ok((
                    row.get::<_, i64>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, String>(2)?,
                    row.get::<_, String>(3)?,
                    row.get::<_, f64>(4)?,
                    row.get::<_, f64>(5)?,
                    row.get::<_, f64>(6)?,
                    row.get::<_, String>(7)?,
                    row.get::<_, i64>(8)?,
                ))
            })?;
            let mut out = Vec::new();
            for item in mapped {
                out.push(item?);
            }
            out
        };
        if rows.is_empty() {
            return Ok(0);
        }

        let empty_excl = HashSet::new();
        let mut to_delete: Vec<i64> = Vec::new();
        // Key: (uid, game_day, region, nest_id) -> Vec<(id, x, y, score, route_id, samples, cx, cy)>
        let mut groups: HashMap<(String, String, String, String), Vec<(i64, f64, f64, f64, String, i64, f64, f64)>> =
            HashMap::new();

        for (id, uid, game_day, region, x, y, score, route_id, samples) in rows {
            let max_r = if samples > 0 || route_id.starts_with("egg:nest:") {
                EGG_SNAP_EXACT_RADIUS_M
            } else {
                EGG_SNAP_FALLBACK_RADIUS_M
            };
            match snap_egg_to_known_nest(&region, x, y, max_r, &empty_excl) {
                EggSnapResult::Uncataloged => continue,
                EggSnapResult::Rejected => to_delete.push(id),
                EggSnapResult::Matched { id: nest_id, cx, cy } => {
                    groups
                        .entry((uid, game_day, region, nest_id))
                        .or_default()
                        .push((id, x, y, score, route_id, samples, cx, cy));
                }
            }
        }

        let mut changed = 0usize;
        for ((_, _, _, nest_id), mut items) in groups {
            // Keep the row with highest samples, then highest score, then lowest id.
            items.sort_by(|a, b| {
                b.5.cmp(&a.5)
                    .then_with(|| b.3.partial_cmp(&a.3).unwrap_or(std::cmp::Ordering::Equal))
                    .then_with(|| a.0.cmp(&b.0))
            });
            let max_score = items.iter().map(|i| i.3).fold(0.0_f64, f64::max);
            let total_samples: i64 = items.iter().map(|i| i.5).sum::<i64>().max(1);
            let (keep_id, old_x, old_y, old_score, old_route_id, _, cx, cy) = &items[0];
            let locked_route_id = format!("egg:nest:{nest_id}");
            let needs_update = (*old_x - *cx).abs() > 0.05
                || (*old_y - *cy).abs() > 0.05
                || (max_score - *old_score).abs() > 1e-6
                || old_route_id != &locked_route_id;
            if needs_update {
                conn.execute(
                    "UPDATE star_map_markers SET x = ?1, y = ?2, score = ?3, route_id = ?4 WHERE id = ?5",
                    params![cx, cy, max_score, locked_route_id, keep_id],
                )?;
                changed += 1;
            }
            if has_egg_fixes > 0 {
                let _ = conn.execute(
                    "INSERT OR REPLACE INTO egg_fixes(marker_id, samples) VALUES(?1, ?2)",
                    params![keep_id, total_samples],
                );
            }
            for dup in items.iter().skip(1) {
                to_delete.push(dup.0);
            }
        }

        for id in to_delete {
            conn.execute("DELETE FROM star_map_markers WHERE id = ?1", params![id])?;
            if has_egg_fixes > 0 {
                let _ = conn.execute("DELETE FROM egg_fixes WHERE marker_id = ?1", params![id]);
            }
            changed += 1;
        }
        Ok(changed)
    }

    pub fn load_settings(&self) -> Result<AppSettings, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt =
            conn.prepare("SELECT value_json FROM kv_settings WHERE key = 'app_settings'")?;
        let mut rows = stmt.query([])?;
        if let Some(row) = rows.next()? {
            let json_str: String = row.get(0)?;
            let mut parsed: AppSettings = serde_json::from_str(&json_str)?;
            parsed.active_uid = normalize_uid(&parsed.active_uid);
            return Ok(parsed);
        }
        Ok(AppSettings::default())
    }

    pub fn save_settings(&self, settings: &AppSettings) -> Result<(), DbError> {
        let mut normalized = settings.clone();
        normalized.active_uid = normalize_uid(&normalized.active_uid);
        {
            let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
            let json_str = serde_json::to_string(&normalized)?;
            let now = chrono::Utc::now().to_rfc3339();
            conn.execute(
                "INSERT OR REPLACE INTO kv_settings (key, value_json, updated_at) VALUES ('app_settings', ?1, ?2)",
                params![json_str, now],
            )?;
            let default_label = if normalized.active_uid == "default" {
                "默认账号".to_string()
            } else {
                format!("UID {}", normalized.active_uid)
            };
            conn.execute(
                "INSERT OR IGNORE INTO aptools_accounts (uid, label, created_at, last_used_at)
                 VALUES (?1, ?2, ?3, ?3)",
                params![normalized.active_uid, default_label, now],
            )?;
            Self::seed_schedule_defaults_conn(&conn, &normalized.active_uid)?;
        }
        if let Ok(mut g) = self.active_uid.lock() {
            *g = normalized.active_uid;
        }
        Ok(())
    }

    pub fn ensure_account_exists(&self, raw_uid: &str, label: Option<&str>) -> Result<String, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let now = chrono::Utc::now().to_rfc3339();
        let existed: i64 = conn.query_row(
            "SELECT COUNT(*) FROM aptools_accounts WHERE uid = ?1",
            params![uid],
            |r| r.get(0),
        )?;
        let default_label = if uid == "default" {
            "默认账号".to_string()
        } else {
            format!("UID {uid}")
        };
        let chosen_label = label
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(|s| s.to_string())
            .unwrap_or(default_label);

        if existed == 0 {
            conn.execute(
                "INSERT INTO aptools_accounts (uid, label, created_at, last_used_at)
                 VALUES (?1, ?2, ?3, ?3)",
                params![uid, chosen_label, now],
            )?;
            Self::seed_schedule_defaults_conn(&conn, &uid)?;
        } else if let Some(lbl) = label.map(str::trim).filter(|s| !s.is_empty()) {
            conn.execute(
                "UPDATE aptools_accounts SET label = ?2, last_used_at = ?3 WHERE uid = ?1",
                params![uid, lbl, now],
            )?;
        } else {
            conn.execute(
                "UPDATE aptools_accounts SET last_used_at = ?2 WHERE uid = ?1",
                params![uid, now],
            )?;
        }
        Ok(uid)
    }

    fn migrate_default_star_records_conn(conn: &Connection, target_uid: &str) {
        if target_uid.is_empty() || target_uid == "default" {
            return;
        }
        let _ = conn.execute(
            "UPDATE star_map_markers SET uid = ?1 WHERE uid = 'default'",
            params![target_uid],
        );
        // star_calendar_snapshots has UNIQUE(uid, file_path): move non-colliding rows first,
        // then drop any already-present duplicate 'default' rows.
        let _ = conn.execute(
            "UPDATE star_calendar_snapshots
             SET uid = ?1
             WHERE uid = 'default'
               AND NOT EXISTS (
                   SELECT 1 FROM star_calendar_snapshots s2
                   WHERE s2.uid = ?1 AND s2.file_path = star_calendar_snapshots.file_path
               )",
            params![target_uid],
        );
        let _ = conn.execute(
            "DELETE FROM star_calendar_snapshots
             WHERE uid = 'default'
               AND EXISTS (
                   SELECT 1 FROM star_calendar_snapshots s2
                   WHERE s2.uid = ?1 AND s2.file_path = star_calendar_snapshots.file_path
               )",
            params![target_uid],
        );
    }

    /// Recover star markers and calendar snapshots left stranded under 'default' by older
    /// versions that migrated `star_detections` on first UID switch but forgot markers/snapshots.
    pub fn adopt_orphaned_default_star_data(&self, target_uid: &str) {
        let uid = normalize_uid(target_uid);
        if uid == "default" {
            return;
        }
        if let Ok(conn) = self.conn.lock() {
            let default_detections: i64 = conn
                .query_row(
                    "SELECT COUNT(*) FROM star_detections WHERE uid = 'default'",
                    [],
                    |r| r.get(0),
                )
                .unwrap_or(0);
            if default_detections == 0 {
                Self::migrate_default_star_records_conn(&conn, &uid);
            }
        }
    }

    pub fn set_active_uid(&self, raw_uid: &str, label: Option<&str>) -> Result<AppSettings, DbError> {
        let uid = self.ensure_account_exists(raw_uid, label)?;
        let mut settings = self.load_settings()?;
        // If moving from 'default' to a real UID for the first time, carry over any legacy 'default'
        // star_detections, star_map_markers and star_calendar_snapshots so pre-sync history is never lost.
        if settings.active_uid == "default" && uid != "default" {
            if let Ok(conn) = self.conn.lock() {
                let target_has_stars: i64 = conn
                    .query_row(
                        "SELECT COUNT(*) FROM star_detections WHERE uid = ?1",
                        params![&uid],
                        |r| r.get(0),
                    )
                    .unwrap_or(0);
                if target_has_stars == 0 {
                    let _ = conn.execute(
                        "UPDATE star_detections SET uid = ?1 WHERE uid = 'default'",
                        params![&uid],
                    );
                }
                Self::migrate_default_star_records_conn(&conn, &uid);
            }
        }
        settings.active_uid = uid;
        self.save_settings(&settings)?;
        Ok(settings)
    }

    pub fn rename_account(&self, raw_uid: &str, label: &str) -> Result<(), DbError> {
        let uid = self.ensure_account_exists(raw_uid, Some(label))?;
        let trimmed = label.trim();
        let final_label = if trimmed.is_empty() {
            if uid == "default" {
                "默认账号".to_string()
            } else {
                format!("UID {uid}")
            }
        } else {
            trimmed.to_string()
        };
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let now = chrono::Utc::now().to_rfc3339();
        conn.execute(
            "UPDATE aptools_accounts SET label = ?2, last_used_at = ?3 WHERE uid = ?1",
            params![uid, final_label, now],
        )?;
        Ok(())
    }

    pub fn list_accounts(&self) -> Result<Vec<AccountProfileSummary>, DbError> {
        let active = self.get_active_uid();
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut uid_set: BTreeSet<String> = BTreeSet::new();
        uid_set.insert("default".to_string());
        uid_set.insert(active.clone());

        for sql in [
            "SELECT uid FROM aptools_accounts",
            "SELECT DISTINCT uid FROM gacha_records_v2",
            "SELECT DISTINCT profile_id FROM stamina_profile_v2",
            "SELECT DISTINCT profile_id FROM weekly_resources_v1",
            "SELECT DISTINCT uid FROM kibo_progress_v4",
            "SELECT DISTINCT uid FROM star_detections",
            "SELECT DISTINCT uid FROM schedule_tasks_v2",
        ] {
            let mut stmt = conn.prepare(sql)?;
            let rows = stmt.query_map([], |row| row.get::<_, String>(0))?;
            for r in rows {
                uid_set.insert(normalize_uid(&r?));
            }
        }

        let mut list = Vec::new();
        for uid in uid_set {
            let meta: Option<(String, String)> = conn
                .query_row(
                    "SELECT label, last_used_at FROM aptools_accounts WHERE uid = ?1",
                    params![uid],
                    |row| Ok((row.get(0)?, row.get(1)?)),
                )
                .optional()?;
            let (raw_label, updated_at) = meta.unwrap_or_else(|| (String::new(), String::new()));
            let label = if raw_label.trim().is_empty() {
                if uid == "default" {
                    "默认账号".to_string()
                } else {
                    format!("UID {uid}")
                }
            } else {
                raw_label
            };
            let kibo_count: i64 = conn.query_row(
                "SELECT COUNT(*) FROM kibo_progress_v4 WHERE uid = ?1 AND unlocked = 1",
                params![uid],
                |r| r.get(0),
            )?;
            let gacha_count: i64 = conn.query_row(
                "SELECT COUNT(*) FROM gacha_records_v2 WHERE uid = ?1",
                params![uid],
                |r| r.get(0),
            )?;
            let star_count: i64 = conn.query_row(
                "SELECT COUNT(*) FROM star_detections WHERE uid = ?1",
                params![uid],
                |r| r.get(0),
            )?;
            let stamina_value: Option<i32> = conn
                .query_row(
                    "SELECT current_value FROM stamina_profile_v2 WHERE profile_id = ?1",
                    params![uid],
                    |row| row.get(0),
                )
                .optional()?;

            list.push(AccountProfileSummary {
                is_active: uid == active,
                uid,
                label,
                kibo_count: kibo_count.max(0) as usize,
                gacha_count: gacha_count.max(0) as usize,
                star_count: star_count.max(0) as u32,
                stamina_value,
                updated_at,
            });
        }

        list.sort_by(|a, b| {
            b.is_active
                .cmp(&a.is_active)
                .then_with(|| (a.uid == "default").cmp(&(b.uid == "default")).reverse())
                .then_with(|| b.updated_at.cmp(&a.updated_at))
                .then_with(|| a.uid.cmp(&b.uid))
        });
        Ok(list)
    }

    pub fn delete_account(&self, raw_uid: &str) -> Result<AppSettings, DbError> {
        let uid = normalize_uid(raw_uid);
        {
            let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
            conn.execute("DELETE FROM stamina_profile_v2 WHERE profile_id = ?1", params![uid])?;
            conn.execute("DELETE FROM weekly_resources_v1 WHERE profile_id = ?1", params![uid])?;
            conn.execute("DELETE FROM kibo_progress_v4 WHERE uid = ?1", params![uid])?;
            conn.execute("DELETE FROM star_detections WHERE uid = ?1", params![uid])?;
            conn.execute("DELETE FROM schedule_tasks_v2 WHERE uid = ?1", params![uid])?;
            conn.execute(
                "DELETE FROM kv_settings WHERE key = ?1",
                params![format!("kibo_ranch_config_v1:{uid}")],
            )?;
            if uid != "default" {
                conn.execute("DELETE FROM aptools_accounts WHERE uid = ?1", params![uid])?;
            }
        }
        let cur = self.get_active_uid();
        if cur == uid && uid != "default" {
            self.set_active_uid("default", None)
        } else {
            self.load_settings()
        }
    }

    pub fn list_alarm_rules(&self) -> Result<Vec<AlarmRule>, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT id, name, category, enabled, trigger_value, sound_file, repeat_count, volume
             FROM alarm_rules ORDER BY rowid ASC",
        )?;
        let mapped = stmt.query_map([], |row| {
            Ok(AlarmRule {
                id: row.get(0)?,
                name: row.get(1)?,
                category: row.get(2)?,
                enabled: row.get::<_, i64>(3)? != 0,
                trigger_value: row.get(4)?,
                sound_file: row.get(5)?,
                repeat_count: row.get(6)?,
                volume: row.get(7)?,
            })
        })?;
        let mut rules = Vec::new();
        for r in mapped {
            rules.push(r?);
        }
        Ok(rules)
    }

    pub fn upsert_alarm_rule(&self, rule: &AlarmRule) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        conn.execute(
            "INSERT INTO alarm_rules
             (id, name, category, enabled, trigger_value, sound_file, repeat_count, volume)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)
             ON CONFLICT(id) DO UPDATE SET
               name = excluded.name,
               category = excluded.category,
               enabled = excluded.enabled,
               trigger_value = excluded.trigger_value,
               sound_file = excluded.sound_file,
               repeat_count = excluded.repeat_count,
               volume = excluded.volume",
            params![
                rule.id,
                rule.name,
                rule.category,
                if rule.enabled { 1 } else { 0 },
                rule.trigger_value,
                rule.sound_file,
                rule.repeat_count,
                rule.volume
            ],
        )?;
        Ok(())
    }

    pub fn delete_alarm_rule(&self, id: &str) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        conn.execute("DELETE FROM alarm_rules WHERE id = ?1", params![id])?;
        Ok(())
    }

    pub fn count_star_detections_for_day(&self, game_day: &str) -> Result<u32, DbError> {
        let uid = self.get_active_uid();
        self.count_star_detections_for_day_for_uid(&uid, game_day)
    }

    pub fn count_star_detections_for_day_for_uid(
        &self,
        raw_uid: &str,
        game_day: &str,
    ) -> Result<u32, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let count: i64 = conn.query_row(
            "SELECT COUNT(*) FROM star_detections WHERE uid = ?1 AND game_day = ?2",
            params![uid, game_day],
            |r| r.get(0),
        )?;
        Ok(count as u32)
    }

    pub fn set_star_detections_for_day(
        &self,
        game_day: &str,
        count: u32,
    ) -> Result<u32, DbError> {
        let uid = self.get_active_uid();
        self.set_star_detections_for_day_for_uid(&uid, game_day, count)
    }

    pub fn set_star_detections_for_day_for_uid(
        &self,
        raw_uid: &str,
        game_day: &str,
        count: u32,
    ) -> Result<u32, DbError> {
        let uid = normalize_uid(raw_uid);
        let clamped = count.min(999);
        let mut conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let tx = conn.transaction()?;
        let existing: u32 = tx
            .query_row(
                "SELECT COUNT(*) FROM star_detections WHERE uid = ?1 AND game_day = ?2",
                params![uid, game_day],
                |r| r.get::<_, i64>(0),
            )?
            .max(0) as u32;

        if clamped == 0 {
            tx.execute(
                "DELETE FROM star_detections WHERE uid = ?1 AND game_day = ?2",
                params![uid, game_day],
            )?;
        } else if clamped > existing {
            let to_add = clamped - existing;
            let now = chrono::Utc::now().to_rfc3339();
            let mut stmt = tx.prepare(
                "INSERT INTO star_detections (uid, region, pos_x, pos_y, confidence, game_day, detected_at)
                 VALUES (?1, ?2, NULL, NULL, 1.0, ?3, ?4)",
            )?;
            for _ in 0..to_add {
                stmt.execute(params![uid, "manual", game_day, now])?;
            }
        } else if clamped < existing {
            // Remove only the excess rows, preferring manual rows first so auto-monitored records stay intact
            let to_remove = (existing - clamped) as i64;
            tx.execute(
                "DELETE FROM star_detections
                 WHERE id IN (
                     SELECT id FROM star_detections
                     WHERE uid = ?1 AND game_day = ?2
                     ORDER BY CASE WHEN region = 'manual' THEN 0 ELSE 1 END, id DESC
                     LIMIT ?3
                 )",
                params![uid, game_day, to_remove],
            )?;
        }
        tx.commit()?;
        Ok(clamped)
    }

    pub fn list_star_calendar_days(&self) -> Result<Vec<StarCalendarDayEntry>, DbError> {
        let uid = self.get_active_uid();
        self.list_star_calendar_days_for_uid(&uid)
    }

    pub fn list_star_calendar_days_for_uid(
        &self,
        raw_uid: &str,
    ) -> Result<Vec<StarCalendarDayEntry>, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT game_day,
                    COUNT(*) as total_cnt,
                    SUM(CASE WHEN region != 'manual' OR region IS NULL THEN 1 ELSE 0 END) as auto_cnt,
                    SUM(CASE WHEN region = 'manual' THEN 1 ELSE 0 END) as manual_cnt,
                    MAX(CASE WHEN region != 'manual' THEN region ELSE NULL END) as last_reg,
                    MAX(detected_at) as last_dt
             FROM star_detections
             WHERE uid = ?1
             GROUP BY game_day
             ORDER BY game_day DESC",
        )?;
        let rows = stmt.query_map(params![uid], |row| {
            Ok(StarCalendarDayEntry {
                game_day: row.get(0)?,
                count: row.get::<_, i64>(1)?.max(0) as u32,
                auto_count: row.get::<_, Option<i64>>(2)?.unwrap_or(0).max(0) as u32,
                manual_count: row.get::<_, Option<i64>>(3)?.unwrap_or(0).max(0) as u32,
                last_region: row.get(4)?,
                last_detected_at: row.get(5)?,
            })
        })?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    // Compare-and-swap prevents a second process from claiming a queue twice.
    pub(crate) fn replace_child_ticket(&self, key: &str, expected: Option<&str>, next: &str) -> Result<bool, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let now = chrono::Utc::now().to_rfc3339();
        let changed = if let Some(old) = expected {
            conn.execute("UPDATE kv_settings SET value_json=?2, updated_at=?3 WHERE key=?1 AND value_json=?4",
                params![key, next, now, old])?
        } else {
            conn.execute("INSERT OR IGNORE INTO kv_settings (key,value_json,updated_at) VALUES (?1,?2,?3)",
                params![key, next, now])?
        };
        Ok(changed == 1)
    }

    pub fn load_kv_json(&self, key: &str) -> Result<Option<String>, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let raw: Option<String> = conn
            .query_row(
                "SELECT value_json FROM kv_settings WHERE key = ?1",
                params![key],
                |row| row.get(0),
            )
            .optional()?;
        Ok(raw)
    }

    pub fn save_kv_json(&self, key: &str, json: &str) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let now = chrono::Utc::now().to_rfc3339();
        conn.execute(
            "INSERT INTO kv_settings (key, value_json, updated_at)
             VALUES (?1, ?2, ?3)
             ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
            params![key, json, now],
        )?;
        Ok(())
    }

    pub fn load_kv_json_for_uid(&self, base_key: &str, raw_uid: &str) -> Result<Option<String>, DbError> {
        let uid = normalize_uid(raw_uid);
        let scoped_key = format!("{base_key}:{uid}");
        if let Some(val) = self.load_kv_json(&scoped_key)? {
            return Ok(Some(val));
        }
        if uid == "default" {
            return self.load_kv_json(base_key);
        }
        Ok(None)
    }

    pub fn save_kv_json_for_uid(
        &self,
        base_key: &str,
        raw_uid: &str,
        json: &str,
    ) -> Result<(), DbError> {
        let uid = normalize_uid(raw_uid);
        let scoped_key = format!("{base_key}:{uid}");
        self.save_kv_json(&scoped_key, json)
    }

    pub fn record_star_detection(
        &self,
        region: Option<&str>,
        pos_x: Option<f64>,
        pos_y: Option<f64>,
        confidence: f64,
        game_day: &str,
    ) -> Result<u32, DbError> {
        let uid = self.get_active_uid();
        self.record_star_detection_for_uid(&uid, region, pos_x, pos_y, confidence, game_day)
    }

    pub fn record_star_detection_for_uid(
        &self,
        raw_uid: &str,
        region: Option<&str>,
        pos_x: Option<f64>,
        pos_y: Option<f64>,
        confidence: f64,
        game_day: &str,
    ) -> Result<u32, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let now = chrono::Utc::now().to_rfc3339();
        conn.execute(
            "INSERT INTO star_detections (uid, region, pos_x, pos_y, confidence, game_day, detected_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
            params![uid, region, pos_x, pos_y, confidence, game_day, now],
        )?;
        let count: i64 = conn.query_row(
            "SELECT COUNT(*) FROM star_detections WHERE uid = ?1 AND game_day = ?2",
            params![uid, game_day],
            |r| r.get(0),
        )?;
        Ok(count as u32)
    }

    /// Check whether a non-egg star-color Kibo was already discovered near `(x, y)` in the same
    /// region & game day (by auto-route scan, shiny farm, or earlier star monitor alert).
    pub fn has_nearby_star_marker_for_day(
        &self,
        region: &str,
        x: f64,
        y: f64,
        game_day: &str,
        max_dist: f64,
    ) -> Result<bool, DbError> {
        let uid = self.get_active_uid();
        self.has_nearby_star_marker_for_uid(&uid, region, x, y, game_day, max_dist)
    }

    pub fn has_nearby_star_marker_for_uid(
        &self,
        raw_uid: &str,
        region: &str,
        x: f64,
        y: f64,
        game_day: &str,
        max_dist: f64,
    ) -> Result<bool, DbError> {
        let region = region.trim();
        if region.is_empty() || !x.is_finite() || !y.is_finite() || max_dist <= 0.0 {
            return Ok(false);
        }
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut marker_stmt = conn.prepare(
            "SELECT x, y FROM star_map_markers
             WHERE uid = ?1 AND region = ?2 AND game_day = ?3
               AND route_id NOT LIKE 'egg:%'",
        )?;
        let marker_rows = marker_stmt.query_map(params![uid, region, game_day], |row| {
            Ok((row.get::<_, f64>(0)?, row.get::<_, f64>(1)?))
        })?;
        for row in marker_rows {
            let (ex, ey) = row?;
            if ((ex - x).powi(2) + (ey - y).powi(2)).sqrt() <= max_dist {
                return Ok(true);
            }
        }

        let mut det_stmt = conn.prepare(
            "SELECT pos_x, pos_y FROM star_detections
             WHERE uid = ?1 AND region = ?2 AND game_day = ?3
               AND pos_x IS NOT NULL AND pos_y IS NOT NULL",
        )?;
        let det_rows = det_stmt.query_map(params![uid, region, game_day], |row| {
            Ok((row.get::<_, f64>(0)?, row.get::<_, f64>(1)?))
        })?;
        for row in det_rows {
            let (ex, ey) = row?;
            if ((ex - x).powi(2) + (ey - y).powi(2)).sqrt() <= max_dist {
                return Ok(true);
            }
        }
        Ok(false)
    }

    pub fn insert_star_map_marker_for_uid(
        &self,
        raw_uid: &str,
        region: &str,
        x: f64,
        y: f64,
        score: f64,
        route_id: &str,
        route_name: &str,
        detected_at: &str,
    ) -> Result<Option<StarMapMarker>, DbError> {
        self.insert_star_map_marker_with_evidence(
            raw_uid, region, x, y, score, route_id, route_name, detected_at, "",
        )
    }

    pub fn insert_star_map_marker_with_evidence(
        &self,
        raw_uid: &str,
        region: &str,
        x: f64,
        y: f64,
        score: f64,
        route_id: &str,
        route_name: &str,
        detected_at: &str,
        evidence_path: &str,
    ) -> Result<Option<StarMapMarker>, DbError> {
        let uid = normalize_uid(raw_uid);
        let region = region.trim();
        if region.is_empty() || !x.is_finite() || !y.is_finite() {
            return Ok(None);
        }
        let (detected_at, when) = normalize_rfc3339_or_now(detected_at);
        let game_day = game_day_for_utc(when);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let _ = conn.execute(
            "ALTER TABLE star_map_markers ADD COLUMN evidence_path TEXT NOT NULL DEFAULT ''",
            [],
        );
        let is_egg = route_id.starts_with("egg:");
        if is_egg {
            let is_secondary_slot = matches!(
                route_id.as_bytes(),
                [b'e', b'g', b'g', b':', b'2'..=b'9', b':', ..]
            );
            let mut excluded_nests = HashSet::new();
            if is_secondary_slot {
                let mut stmt = conn.prepare(
                    "SELECT route_id, detected_at FROM star_map_markers
                     WHERE uid = ?1 AND region = ?2 AND game_day = ?3 AND route_id LIKE 'egg:nest:%'",
                )?;
                let rows = stmt.query_map(params![uid, region, game_day], |row| {
                    Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
                })?;
                for row in rows.flatten() {
                    if let Ok(parsed) = chrono::DateTime::parse_from_rfc3339(&row.1) {
                        let delta_ms = (parsed.with_timezone(&chrono::Utc) - when)
                            .num_milliseconds()
                            .abs();
                        if delta_ms <= 15_000 {
                            if let Some(nid) = row.0.strip_prefix("egg:nest:") {
                                excluded_nests.insert(nid.to_string());
                            }
                        }
                    }
                }
            }
            let snap_radius = if route_id == "egg:minimap" { 18.0 } else if route_id.starts_with("egg:nest:") {
                EGG_SNAP_EXACT_RADIUS_M
            } else {
                EGG_SNAP_FALLBACK_RADIUS_M
            };
            match snap_egg_to_known_nest(region, x, y, snap_radius, &excluded_nests) {
                EggSnapResult::Rejected => return Ok(None),
                EggSnapResult::Matched { id: nest_id, cx, cy } => {
                    let locked_route_id = format!("egg:nest:{nest_id}");
                    let existing_nest = {
                        let mut stmt = conn.prepare(
                            "SELECT id, x, y, route_id FROM star_map_markers
                             WHERE uid = ?1 AND region = ?2 AND game_day = ?3 AND route_id LIKE 'egg:%'",
                        )?;
                        let rows = stmt.query_map(params![uid, region, game_day], |row| {
                            Ok((
                                row.get::<_, i64>(0)?,
                                row.get::<_, f64>(1)?,
                                row.get::<_, f64>(2)?,
                                row.get::<_, String>(3)?,
                            ))
                        })?;
                        let mut found: Option<i64> = None;
                        for row in rows.flatten() {
                            let dist = ((row.1 - cx).powi(2) + (row.2 - cy).powi(2)).sqrt();
                            if row.3 == locked_route_id || dist <= EGG_SAME_NEST_CANVAS_EPS {
                                found = Some(row.0);
                                break;
                            }
                        }
                        found
                    };
                    if let Some(existing_id) = existing_nest {
                        let _ = conn.execute(
                            "UPDATE star_map_markers
                             SET x = ?1, y = ?2, score = MAX(score, ?3), route_id = ?4
                             WHERE id = ?5",
                            params![cx, cy, score, locked_route_id, existing_id],
                        );
                        return Ok(None);
                    }
                    let evidence_clean = evidence_path.trim().to_string();
                    conn.execute(
                        "INSERT INTO star_map_markers
                         (uid, game_day, region, x, y, score, route_id, route_name, detected_at, evidence_path)
                         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
                        params![
                            uid,
                            game_day,
                            region,
                            cx,
                            cy,
                            score,
                            locked_route_id,
                            route_name,
                            detected_at,
                            evidence_clean
                        ],
                    )?;
                    return Ok(Some(StarMapMarker {
                        id: conn.last_insert_rowid(),
                        uid,
                        game_day,
                        region: region.to_string(),
                        x: cx,
                        y: cy,
                        score,
                        route_id: locked_route_id,
                        route_name: route_name.to_string(),
                        detected_at,
                        evidence_path: evidence_clean,
                    }));
                }
                EggSnapResult::Uncataloged => {}
            }
        }
        let existing = {
            let mut stmt = conn.prepare(
                "SELECT x, y, detected_at FROM star_map_markers WHERE uid = ?1 AND region = ?2
                 AND game_day = ?3 AND CASE WHEN route_id GLOB 'egg:[2-9]:*' THEN substr(route_id,1,6) WHEN route_id LIKE 'egg:%' THEN 'egg:' ELSE '' END = ?4",
            )?;
            let group = match route_id.as_bytes() {
                [b'e', b'g', b'g', b':', b'2'..=b'9', b':', ..] => &route_id[..6],
                _ if route_id.starts_with("egg:") => "egg:",
                _ => "",
            };
            let rows = stmt.query_map(params![uid, region, game_day, group], |row| {
                Ok((row.get::<_, f64>(0)?, row.get::<_, f64>(1)?, row.get::<_, String>(2)?))
            })?;
            let mut out = Vec::new();
            for row in rows {
                out.push(row?);
            }
            out
        };
        let flyby_window_ms: i64 = if is_egg { 120_000 } else { 60_000 };
        let flyby_dist: f64 = if is_egg { 650.0 } else { 320.0 };
        let same_day_dist: f64 = if is_egg { 450.0 } else { 0.0 };
        for (ex, ey, at) in existing {
            let dist = ((ex - x).powi(2) + (ey - y).powi(2)).sqrt();
            if same_day_dist > 0.0 && dist <= same_day_dist {
                return Ok(None);
            }
            if let Ok(parsed) = chrono::DateTime::parse_from_rfc3339(&at) {
                let ex_when = parsed.with_timezone(&chrono::Utc);
                let close_in_time = (ex_when - when).num_milliseconds().abs() <= flyby_window_ms;
                if close_in_time && dist <= flyby_dist {
                    return Ok(None);
                }
            }
        }
        let evidence_clean = evidence_path.trim().to_string();
        conn.execute(
            "INSERT INTO star_map_markers
             (uid, game_day, region, x, y, score, route_id, route_name, detected_at, evidence_path)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
            params![uid, game_day, region, x, y, score, route_id, route_name, detected_at, evidence_clean],
        )?;
        Ok(Some(StarMapMarker {
            id: conn.last_insert_rowid(),
            uid,
            game_day,
            region: region.to_string(),
            x,
            y,
            score,
            route_id: route_id.to_string(),
            route_name: route_name.to_string(),
            detected_at,
            evidence_path: evidence_clean,
        }))
    }

    pub fn list_star_map_markers_for_uid(
        &self,
        raw_uid: &str,
        game_day: Option<&str>,
    ) -> Result<Vec<StarMapMarker>, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let _ = conn.execute(
            "ALTER TABLE star_map_markers ADD COLUMN evidence_path TEXT NOT NULL DEFAULT ''",
            [],
        );
        let mut stmt = conn.prepare(
            "SELECT id, uid, game_day, region, x, y, score, route_id, route_name, detected_at, COALESCE(evidence_path, '')
             FROM star_map_markers
             WHERE uid = ?1 AND (?2 IS NULL OR game_day = ?2)
             ORDER BY detected_at DESC, id DESC",
        )?;
        let rows = stmt.query_map(params![uid, game_day], |row| {
            Ok(StarMapMarker {
                id: row.get(0)?,
                uid: row.get(1)?,
                game_day: row.get(2)?,
                region: row.get(3)?,
                x: row.get(4)?,
                y: row.get(5)?,
                score: row.get(6)?,
                route_id: row.get(7)?,
                route_name: row.get(8)?,
                detected_at: row.get(9)?,
                evidence_path: row.get(10)?,
            })
        })?;
        let mut out = Vec::new();
        for row in rows {
            out.push(row?);
        }
        Ok(out)
    }

    pub fn get_star_snapshot_dir(&self) -> Option<String> {
        let conn = self.conn.lock().ok()?;
        let raw: String = conn
            .query_row(
                "SELECT value_json FROM kv_settings WHERE key = 'star_snapshot_dir'",
                [],
                |row| row.get(0),
            )
            .ok()?;
        let val: serde_json::Value = serde_json::from_str(&raw).ok()?;
        let path = val
            .get("path")
            .and_then(|v| v.as_str())
            .or_else(|| val.as_str())
            .unwrap_or("")
            .trim();
        if path.is_empty() { None } else { Some(path.to_string()) }
    }

    pub fn set_star_snapshot_dir(&self, dir_path: Option<&str>) -> Result<Option<String>, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let cleaned = dir_path.map(str::trim).filter(|s| !s.is_empty()).map(str::to_string);
        match &cleaned {
            Some(p) => {
                let json = serde_json::json!({ "path": p }).to_string();
                conn.execute(
                    "INSERT INTO kv_settings (key, value_json, updated_at)
                     VALUES ('star_snapshot_dir', ?1, datetime('now'))
                     ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
                    params![json],
                )?;
            }
            None => {
                conn.execute("DELETE FROM kv_settings WHERE key = 'star_snapshot_dir'", [])?;
            }
        }
        Ok(cleaned)
    }

    pub fn get_star_auto_record(&self) -> bool {
        let Ok(conn) = self.conn.lock() else {
            return true;
        };
        let raw: Result<String, _> = conn.query_row(
            "SELECT value_json FROM kv_settings WHERE key = 'star_auto_record'",
            [],
            |row| row.get(0),
        );
        match raw {
            Ok(text) => serde_json::from_str::<serde_json::Value>(&text)
                .ok()
                .and_then(|v| v.get("enabled").and_then(|b| b.as_bool()).or_else(|| v.as_bool()))
                .unwrap_or(true),
            Err(_) => true,
        }
    }

    pub fn set_star_auto_record(&self, enabled: bool) -> Result<bool, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let json = serde_json::json!({ "enabled": enabled }).to_string();
        conn.execute(
            "INSERT INTO kv_settings (key, value_json, updated_at)
             VALUES ('star_auto_record', ?1, datetime('now'))
             ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
            params![json],
        )?;
        Ok(enabled)
    }

    pub fn purge_expired_star_map_markers(&self, first_active_day: &str) -> Result<usize, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let egg_deleted = conn.execute(
            "DELETE FROM star_map_markers WHERE game_day < ?1 AND route_id LIKE 'egg:%'",
            params![first_active_day],
        )?;
        let star_cutoff = chrono::NaiveDate::parse_from_str(first_active_day, "%Y-%m-%d")
            .map(|d| (d - chrono::Duration::days(7)).format("%Y-%m-%d").to_string())
            .unwrap_or_else(|_| first_active_day.to_string());
        let old_star_deleted = conn.execute(
            "DELETE FROM star_map_markers WHERE game_day < ?1 AND route_id NOT LIKE 'egg:%'",
            params![star_cutoff],
        )?;
        Ok(egg_deleted + old_star_deleted)
    }

    pub fn delete_star_map_marker_for_uid(
        &self,
        raw_uid: &str,
        marker_id: i64,
    ) -> Result<bool, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let changed = conn.execute(
            "DELETE FROM star_map_markers WHERE uid = ?1 AND id = ?2",
            params![uid, marker_id],
        )?;
        Ok(changed > 0)
    }

    pub fn clear_star_map_markers_for_uid(
        &self,
        raw_uid: &str,
        game_day: Option<&str>,
    ) -> Result<usize, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let changed = conn.execute(
            "DELETE FROM star_map_markers WHERE uid = ?1 AND (?2 IS NULL OR game_day = ?2)",
            params![uid, game_day],
        )?;
        Ok(changed)
    }

    pub fn restore_star_map_markers_for_uid(
        &self,
        raw_uid: &str,
        markers: &[StarMapMarker],
    ) -> Result<usize, DbError> {
        if markers.is_empty() {
            return Ok(0);
        }
        let uid = normalize_uid(raw_uid);
        let mut conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let tx = conn.transaction()?;
        let mut inserted = 0usize;
        for m in markers {
            tx.execute(
                "INSERT INTO star_map_markers
                 (uid, game_day, region, x, y, score, route_id, route_name, detected_at, evidence_path)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
                params![
                    uid,
                    m.game_day,
                    m.region,
                    m.x,
                    m.y,
                    m.score,
                    m.route_id,
                    m.route_name,
                    m.detected_at,
                    m.evidence_path,
                ],
            )?;
            inserted += 1;
        }
        tx.commit()?;
        Ok(inserted)
    }

    fn normalize_snapshot_file_path(raw: &str) -> String {
        let trimmed = raw.trim();
        if let Some(rest) = trimmed.strip_prefix(r"\\?\UNC\") {
            return format!(r"\\{rest}");
        }
        if let Some(rest) = trimmed.strip_prefix(r"\\?\") {
            return rest.to_string();
        }
        trimmed.to_string()
    }

    pub fn upsert_star_calendar_snapshot_for_uid(
        &self,
        raw_uid: &str,
        game_day: &str,
        region: &str,
        marker_count: u32,
        file_path: &str,
        route_name: &str,
        created_at: &str,
    ) -> Result<StarCalendarSnapshot, DbError> {
        let uid = normalize_uid(raw_uid);
        let file_path = Self::normalize_snapshot_file_path(file_path);
        let (created_at, created_when) = normalize_rfc3339_or_now(created_at);
        let day = if game_day.trim().is_empty() { game_day_for_utc(created_when) } else { game_day.trim().to_string() };
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        // Remove any legacy \\?\ prefixed duplicate for the exact same file before upserting.
        let verbatim = format!(r"\\?\{}", file_path);
        let _ = conn.execute(
            "DELETE FROM star_calendar_snapshots WHERE uid = ?1 AND file_path = ?2",
            params![uid, verbatim],
        );
        conn.execute(
            "INSERT INTO star_calendar_snapshots
             (uid, game_day, region, marker_count, file_path, route_name, created_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)
             ON CONFLICT(uid, file_path) DO UPDATE SET
               game_day = excluded.game_day,
               region = excluded.region,
               marker_count = excluded.marker_count,
               route_name = excluded.route_name,
               created_at = excluded.created_at",
            params![uid, day, region, marker_count as i64, file_path, route_name, created_at],
        )?;
        let id: i64 = conn.query_row(
            "SELECT id FROM star_calendar_snapshots WHERE uid = ?1 AND file_path = ?2",
            params![uid, file_path],
            |row| row.get(0),
        )?;
        Ok(StarCalendarSnapshot {
            id,
            uid,
            game_day: day,
            region: region.to_string(),
            marker_count,
            file_path,
            route_name: route_name.to_string(),
            created_at,
        })
    }

    pub fn list_star_calendar_snapshots_for_uid(
        &self,
        raw_uid: &str,
        game_day: Option<&str>,
    ) -> Result<Vec<StarCalendarSnapshot>, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT id, uid, game_day, region, marker_count, file_path, route_name, created_at
             FROM star_calendar_snapshots
             WHERE uid = ?1 AND (?2 IS NULL OR game_day = ?2)
             ORDER BY created_at DESC, id DESC",
        )?;
        let rows = stmt.query_map(params![uid, game_day], |row| {
            Ok(StarCalendarSnapshot {
                id: row.get(0)?,
                uid: row.get(1)?,
                game_day: row.get(2)?,
                region: row.get(3)?,
                marker_count: row.get::<_, i64>(4)?.max(0) as u32,
                file_path: Self::normalize_snapshot_file_path(&row.get::<_, String>(5)?),
                route_name: row.get(6)?,
                created_at: row.get(7)?,
            })
        })?;
        let mut out = Vec::new();
        let mut seen = std::collections::HashSet::<String>::new();
        for row in rows {
            let item = row?;
            let key = item.file_path.to_ascii_lowercase();
            if seen.insert(key) {
                out.push(item);
            }
        }
        Ok(out)
    }

    /// Delete a user-reported false-positive snapshot, its linked map marker, and decrement
    /// that game_day's star_detections count by 1 (returns linked map coordinates if available).
    pub fn delete_star_calendar_snapshot_and_linked_for_uid(
        &self,
        raw_uid: &str,
        snapshot_id: i64,
    ) -> Result<Option<(StarCalendarSnapshot, Option<(f64, f64)>, u32)>, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let snap_opt: Option<StarCalendarSnapshot> = conn
            .query_row(
                "SELECT id, uid, game_day, region, marker_count, file_path, route_name, created_at
                 FROM star_calendar_snapshots
                 WHERE uid = ?1 AND id = ?2",
                params![uid, snapshot_id],
                |row| {
                    Ok(StarCalendarSnapshot {
                        id: row.get(0)?,
                        uid: row.get(1)?,
                        game_day: row.get(2)?,
                        region: row.get(3)?,
                        marker_count: row.get::<_, i64>(4)?.max(0) as u32,
                        file_path: Self::normalize_snapshot_file_path(&row.get::<_, String>(5)?),
                        route_name: row.get(6)?,
                        created_at: row.get(7)?,
                    })
                },
            )
            .optional()?;
        let Some(snap) = snap_opt else {
            return Ok(None);
        };

        let verbatim = format!(r"\\?\{}", snap.file_path);
        let map_pos: Option<(f64, f64)> = conn
            .query_row(
                "SELECT x, y FROM star_map_markers
                 WHERE uid = ?1 AND (evidence_path = ?2 OR evidence_path = ?3)
                 ORDER BY id DESC LIMIT 1",
                params![uid, snap.file_path, verbatim],
                |row| Ok((row.get::<_, f64>(0)?, row.get::<_, f64>(1)?)),
            )
            .optional()?;

        let _ = conn.execute(
            "DELETE FROM star_calendar_snapshots WHERE uid = ?1 AND (id = ?2 OR file_path = ?3 OR file_path = ?4)",
            params![uid, snapshot_id, snap.file_path, verbatim],
        );
        let _ = conn.execute(
            "DELETE FROM star_map_markers WHERE uid = ?1 AND (evidence_path = ?2 OR evidence_path = ?3)",
            params![uid, snap.file_path, verbatim],
        );
        // Decrement that game_day's star_detections by 1 (pick the nearest matching record)
        let det_id: Option<i64> = if let Some((mx, my)) = map_pos {
            conn.query_row(
                "SELECT id FROM star_detections
                 WHERE uid = ?1 AND game_day = ?2 AND region = ?3
                 ORDER BY ((pos_x - ?4)*(pos_x - ?4) + (pos_y - ?5)*(pos_y - ?5)) ASC, id DESC
                 LIMIT 1",
                params![uid, snap.game_day, snap.region, mx, my],
                |row| row.get(0),
            )
            .optional()?
        } else {
            None
        }
        .or_else(|| {
            conn.query_row(
                "SELECT id FROM star_detections
                 WHERE uid = ?1 AND game_day = ?2
                 ORDER BY id DESC LIMIT 1",
                params![uid, snap.game_day],
                |row| row.get(0),
            )
            .optional()
            .ok()
            .flatten()
        });
        if let Some(did) = det_id {
            let _ = conn.execute("DELETE FROM star_detections WHERE id = ?1", params![did]);
        }
        let new_day_count: i64 = conn.query_row(
            "SELECT COUNT(*) FROM star_detections WHERE uid = ?1 AND game_day = ?2",
            params![uid, snap.game_day],
            |row| row.get(0),
        )?;
        Ok(Some((snap, map_pos, new_day_count.max(0) as u32)))
    }

    /// Delete star calendar snapshot records (without modifying `star_detections` daily counts).
    /// Returns the removed snapshot records so the caller can safely delete their image files.
    pub fn delete_star_calendar_snapshots_for_uid(
        &self,
        raw_uid: &str,
        snapshot_id: Option<i64>,
        game_day: Option<&str>,
        before_day: Option<&str>,
    ) -> Result<Vec<StarCalendarSnapshot>, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT id, uid, game_day, region, marker_count, file_path, route_name, created_at
             FROM star_calendar_snapshots
             WHERE uid = ?1
               AND (?2 IS NULL OR id = ?2)
               AND (?3 IS NULL OR game_day = ?3)
               AND (?4 IS NULL OR game_day < ?4)
             ORDER BY created_at DESC, id DESC",
        )?;
        let rows = stmt.query_map(params![uid, snapshot_id, game_day, before_day], |row| {
            Ok(StarCalendarSnapshot {
                id: row.get(0)?,
                uid: row.get(1)?,
                game_day: row.get(2)?,
                region: row.get(3)?,
                marker_count: row.get(4)?,
                file_path: row.get(5)?,
                route_name: row.get(6)?,
                created_at: row.get(7)?,
            })
        })?;
        let mut removed = Vec::new();
        for row in rows {
            removed.push(row?);
        }
        drop(stmt);
        conn.execute(
            "DELETE FROM star_calendar_snapshots
             WHERE uid = ?1
               AND (?2 IS NULL OR id = ?2)
               AND (?3 IS NULL OR game_day = ?3)
               AND (?4 IS NULL OR game_day < ?4)",
            params![uid, snapshot_id, game_day, before_day],
        )?;
        Ok(removed)
    }

    pub fn list_custom_route_maps(&self) -> Result<Vec<CustomRouteMap>, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT id, name, region, routes_json, updated_at
             FROM custom_route_maps ORDER BY updated_at DESC",
        )?;
        let rows = stmt.query_map([], |row| {
            let routes_json: String = row.get(3)?;
            let routes: Vec<RouteLine> = serde_json::from_str(&routes_json).unwrap_or_default();
            Ok(CustomRouteMap {
                id: row.get(0)?,
                name: row.get(1)?,
                region: row.get(2)?,
                routes,
                updated_at: row.get(4)?,
            })
        })?;
        let mut out = Vec::new();
        for item in rows {
            out.push(item?);
        }
        Ok(out)
    }

    pub fn save_custom_route_map(&self, item: &CustomRouteMap) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let routes_json = serde_json::to_string(&item.routes)?;
        let now = chrono::Utc::now().to_rfc3339();
        conn.execute(
            "INSERT INTO custom_route_maps (id, name, region, routes_json, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5)
             ON CONFLICT(id) DO UPDATE SET
               name = excluded.name,
               region = excluded.region,
               routes_json = excluded.routes_json,
               updated_at = excluded.updated_at",
            params![item.id, item.name, item.region, routes_json, now],
        )?;
        Ok(())
    }

    pub fn rename_custom_route_map(&self, id: &str, name: &str) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let now = chrono::Utc::now().to_rfc3339();
        conn.execute(
            "UPDATE custom_route_maps SET name = ?2, updated_at = ?3 WHERE id = ?1",
            params![id, name, now],
        )?;
        Ok(())
    }

    pub fn delete_custom_route_map(&self, id: &str) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        conn.execute("DELETE FROM custom_route_maps WHERE id = ?1", params![id])?;
        Ok(())
    }

    pub fn load_map_coverage(&self, region: &str, today: &str) -> Result<MapCoverageData, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT game_day, mount_radius, strokes_json FROM map_coverage WHERE region = ?1",
        )?;
        let mut rows = stmt.query(params![region])?;
        if let Some(row) = rows.next()? {
            let stored_day: String = row.get(0)?;
            let mount_radius: f64 = row.get(1)?;
            let strokes_json: String = row.get(2)?;
            if stored_day == today {
                let strokes: Vec<CoverageStroke> =
                    serde_json::from_str(&strokes_json).unwrap_or_default();
                return Ok(MapCoverageData {
                    region: region.to_string(),
                    game_day: today.to_string(),
                    mount_radius,
                    strokes,
                });
            }
            return Ok(MapCoverageData {
                region: region.to_string(),
                game_day: today.to_string(),
                mount_radius,
                strokes: Vec::new(),
            });
        }
        Ok(MapCoverageData {
            region: region.to_string(),
            game_day: today.to_string(),
            mount_radius: 55.0,
            strokes: Vec::new(),
        })
    }

    pub fn save_map_coverage(
        &self,
        region: &str,
        today: &str,
        mount_radius: f64,
        strokes: &[CoverageStroke],
    ) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let strokes_json = serde_json::to_string(strokes)?;
        let now = chrono::Utc::now().to_rfc3339();
        conn.execute(
            "INSERT INTO map_coverage (region, game_day, mount_radius, strokes_json, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5)
             ON CONFLICT(region) DO UPDATE SET
               game_day = excluded.game_day,
               mount_radius = excluded.mount_radius,
               strokes_json = excluded.strokes_json,
               updated_at = excluded.updated_at
             WHERE excluded.game_day >= map_coverage.game_day",
            params![region, today, mount_radius, strokes_json, now],
        )?;
        Ok(())
    }

    pub fn clear_stale_map_coverage(&self, today: &str) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        conn.execute(
            "UPDATE map_coverage SET game_day = ?1, strokes_json = '[]'
             WHERE game_day < ?1",
            params![today],
        )?;
        Ok(())
    }

    pub fn clear_map_coverage(&self, region: &str) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        conn.execute(
            "UPDATE map_coverage SET strokes_json = '[]' WHERE region = ?1",
            params![region],
        )?;
        Ok(())
    }

    pub fn append_silent_egg_track_points(
        &self,
        region: &str,
        today: &str,
        new_points: &[(f64, f64)],
    ) -> Result<usize, DbError> {
        let reg = region.trim().to_ascii_lowercase();
        if new_points.is_empty() || !matches!(reg.as_str(), "xysg" | "fls" | "xll") {
            return Ok(0);
        }
        let uid = self.get_active_uid();
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut points: Vec<[f64; 2]> = conn
            .query_row(
                "SELECT points_json FROM egg_silent_tracks
                 WHERE uid = ?1 AND game_day = ?2 AND region = ?3",
                params![&uid, today, &reg],
                |row| row.get::<_, String>(0),
            )
            .ok()
            .and_then(|raw| serde_json::from_str::<Vec<[f64; 2]>>(&raw).ok())
            .unwrap_or_default();

        const MIN_DIST_CANVAS: f64 = 32.0;
        const MAX_POINTS_PER_DAY: usize = 12_000;
        let mut added = 0usize;
        for &(raw_x, raw_y) in new_points {
            if !raw_x.is_finite() || !raw_y.is_finite() {
                continue;
            }
            if points.len() >= MAX_POINTS_PER_DAY {
                break;
            }
            let rx = (raw_x * 10.0).round() / 10.0;
            let ry = (raw_y * 10.0).round() / 10.0;
            if let Some(&[lx, ly]) = points.last() {
                if (rx - lx).hypot(ry - ly) < MIN_DIST_CANVAS {
                    continue;
                }
            }
            points.push([rx, ry]);
            added += 1;
        }
        if added == 0 {
            return Ok(0);
        }
        let points_json = serde_json::to_string(&points)?;
        let now = chrono::Utc::now().to_rfc3339();
        conn.execute(
            "INSERT INTO egg_silent_tracks (uid, game_day, region, points_json, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5)
             ON CONFLICT(uid, game_day, region) DO UPDATE SET
               points_json = excluded.points_json,
               updated_at = excluded.updated_at",
            params![&uid, today, &reg, &points_json, &now],
        )?;
        let _ = conn.execute(
            "DELETE FROM egg_silent_tracks WHERE game_day < ?1",
            params![today],
        );
        Ok(added)
    }

    pub fn import_gacha_records(
        &self,
        records: &[GachaRecord],
    ) -> Result<GachaImportResult, DbError> {
        self.store_gacha_records(records, false)
    }

    pub fn merge_gacha_ocr_records(&self, records: &[GachaRecord]) -> Result<GachaImportResult, DbError> {
        self.store_gacha_records(records, true)
    }

    fn store_gacha_records(
        &self,
        records: &[GachaRecord],
        merge_ocr: bool,
    ) -> Result<GachaImportResult, DbError> {
        if records.is_empty() {
            return Ok(GachaImportResult {
                uid: String::new(),
                inserted: 0,
                skipped: 0,
                total_in_account: 0,
            });
        }
        let uid = records[0].uid.clone();
        let mut conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let tx = conn.transaction()?;
        let mut inserted = 0usize;
        let mut skipped = 0usize;
        {
            let mut stmt = tx.prepare(
                "INSERT OR IGNORE INTO gacha_records_v2
                 (uid, record_id, reward_index, gacha_type, pool_id, pool_name, item_type, item_id, item_name, stars, pulled_at_unix, display_time_utc8, source)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13)",
            )?;
            for rec in records {
                if merge_ocr {
                    let minute = rec.pulled_at_unix.div_euclid(60) * 60;
                    let existing: i32 = tx.query_row(
                        "SELECT count(*) FROM gacha_records_v2
                         WHERE uid = ?1 AND gacha_type = ?2
                         AND (CASE WHEN ?7 = 3 AND ?3 = 0 AND ?4 = 0 THEN stars = 3
                                   ELSE item_type = ?3 AND item_id = ?4 END)
                         AND pulled_at_unix >= ?5 AND pulled_at_unix < ?6",
                        params![rec.uid, rec.gacha_type, rec.item_type, rec.item_id, minute, minute + 60, rec.stars],
                        |row| row.get(0),
                    )?;
                    if existing > rec.reward_index {
                        skipped += 1;
                        continue;
                    }
                }
                let changed = stmt.execute(params![
                    rec.uid,
                    rec.record_id,
                    rec.reward_index,
                    rec.gacha_type,
                    rec.pool_id,
                    rec.pool_name,
                    rec.item_type,
                    rec.item_id,
                    rec.item_name,
                    rec.stars,
                    rec.pulled_at_unix,
                    rec.display_time_utc8,
                    rec.source
                ])?;
                if changed > 0 {
                    inserted += 1;
                } else {
                    skipped += 1;
                }
            }
        }
        // The scanner sends each pool oldest first. Update even on deduplicated
        // scans, but only when all keys of a timestamp match the stored rows.
        if merge_ocr {
            let mut groups = std::collections::HashMap::new();
            for rec in records {
                groups.entry((&rec.uid, rec.gacha_type, rec.pulled_at_unix))
                    .or_insert_with(Vec::new).push(rec);
            }
            let mut keys = tx.prepare(
                "SELECT record_id, reward_index FROM gacha_records_v2
                 WHERE uid=?1 AND gacha_type=?2 AND pulled_at_unix=?3 AND source='ocr-scan'")?;
            let mut put = tx.prepare(
                "INSERT OR REPLACE INTO gacha_ocr_order(uid,record_id,reward_index,draw_order)
                 VALUES (?1,?2,?3,?4)")?;
            for ((user, pool, ts), group) in groups {
                if group.len() < 2 { continue; }
                let mut stored = keys.query_map(params![user, pool, ts], |row|
                    Ok((row.get::<_, String>(0)?, row.get::<_, i32>(1)?)))?
                    .collect::<Result<std::collections::HashSet<_>, _>>()?;
                if stored.len() != group.len() || !group.iter().all(|r|
                    stored.remove(&(r.record_id.clone(), r.reward_index))) { continue; }
                for (pos, rec) in group.iter().enumerate() {
                    put.execute(params![user, rec.record_id, rec.reward_index, pos as i64])?;
                }
            }
        }
        let total_in_account: i64 = tx.query_row(
            "SELECT COUNT(*) FROM gacha_records_v2 WHERE uid = ?1",
            params![uid],
            |r| r.get(0),
        )?;
        tx.commit()?;
        Ok(GachaImportResult {
            uid,
            inserted,
            skipped,
            total_in_account: total_in_account as usize,
        })
    }

    pub fn list_gacha_accounts(&self) -> Result<Vec<GachaAccountSummary>, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT uid,
                    COUNT(*) as total_cnt,
                    SUM(CASE WHEN stars = 5 THEN 1 ELSE 0 END) as five_cnt,
                    MAX(display_time_utc8) as latest_ts
             FROM gacha_records_v2
             GROUP BY uid
             ORDER BY latest_ts DESC",
        )?;
        let rows = stmt.query_map([], |row| {
            Ok(GachaAccountSummary {
                uid: row.get(0)?,
                total_count: row.get::<_, i64>(1)? as usize,
                five_star_count: row.get::<_, Option<i64>>(2)?.unwrap_or(0) as usize,
                latest_time_utc8: row.get(3)?,
            })
        })?;
        let mut list = Vec::new();
        for item in rows {
            list.push(item?);
        }
        Ok(list)
    }

    pub fn get_latest_gacha_unix_by_pool(
        &self,
        uid: &str,
    ) -> Result<std::collections::HashMap<i32, i64>, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT gacha_type, MAX(pulled_at_unix)
             FROM gacha_records_v2
             WHERE uid = ?1
             GROUP BY gacha_type",
        )?;
        let rows = stmt.query_map(params![uid], |row| {
            Ok((row.get::<_, i32>(0)?, row.get::<_, Option<i64>>(1)?))
        })?;
        let mut map = std::collections::HashMap::new();
        for item in rows {
            if let Ok((pool, Some(ts))) = item {
                map.insert(pool, ts);
            }
        }
        Ok(map)
    }

    pub fn load_gacha_records(&self, uid: &str) -> Result<Vec<GachaRecord>, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT uid, record_id, reward_index, gacha_type, pool_id, pool_name,
                    item_type, item_id, item_name, stars, pulled_at_unix, display_time_utc8, source
             FROM gacha_records_v2
             WHERE uid = ?1
             ORDER BY pulled_at_unix ASC,
                 CASE WHEN source = 'ocr-scan' THEN 1 ELSE 0 END,
                 CASE WHEN source = 'ocr-scan' THEN COALESCE(
                    (SELECT draw_order FROM gacha_ocr_order AS o
                     WHERE o.uid = gacha_records_v2.uid AND o.record_id = gacha_records_v2.record_id
                       AND o.reward_index = gacha_records_v2.reward_index), rowid)
                 ELSE CAST(record_id AS INTEGER) END, reward_index ASC",
        )?;
        let rows = stmt.query_map(params![uid], |row| {
            Ok(GachaRecord {
                uid: row.get(0)?,
                record_id: row.get(1)?,
                reward_index: row.get(2)?,
                gacha_type: row.get(3)?,
                pool_id: row.get(4)?,
                pool_name: row.get(5)?,
                item_type: row.get(6)?,
                item_id: row.get(7)?,
                item_name: row.get(8)?,
                stars: row.get(9)?,
                pulled_at_unix: row.get(10)?,
                display_time_utc8: row.get(11)?,
                source: row.get(12)?,
            })
        })?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    pub fn delete_gacha_account(&self, uid: &str) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        conn.execute("DELETE FROM gacha_records_v2 WHERE uid = ?1", params![uid])?;
        Ok(())
    }

    pub fn list_kibo_progress(&self) -> Result<Vec<KiboProgressEntry>, DbError> {
        let uid = self.get_active_uid();
        self.list_kibo_progress_for_uid(&uid)
    }

    pub fn list_kibo_progress_for_uid(&self, raw_uid: &str) -> Result<Vec<KiboProgressEntry>, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT kibo_id, skill_casts, target_casts, shiny_owned, pinned,
                    codex_no, name, rank_label, unlocked,
                    skill_mission_target, star_bond_count, star_bond_target,
                    level_current, level_target, potential_count, potential_target, potential_rank,
                    updated_at
             FROM kibo_progress_v4
             WHERE uid = ?1",
        )?;
        let rows = stmt.query_map(params![uid], |row| {
            Ok(KiboProgressEntry {
                kibo_id: row.get(0)?,
                skill_casts: row.get::<_, i64>(1)?.max(0) as u32,
                target_casts: row.get::<_, i64>(2)?.max(1) as u32,
                shiny_owned: row.get::<_, i64>(3)? != 0,
                pinned: row.get::<_, i64>(4)? != 0,
                codex_no: row.get(5)?,
                name: row.get(6)?,
                rank_label: row.get(7)?,
                unlocked: row.get::<_, i64>(8)? != 0,
                skill_mission_target: row.get::<_, i64>(9)?.max(1) as u32,
                star_bond_count: row.get::<_, i64>(10)?.clamp(0, 5) as u32,
                star_bond_target: row.get::<_, i64>(11)?.max(1) as u32,
                level_current: row.get::<_, i64>(12)?.max(0) as u32,
                level_target: row.get::<_, i64>(13)?.max(0) as u32,
                potential_count: row.get::<_, i64>(14)?.max(0) as u32,
                potential_target: row.get::<_, i64>(15)?.max(0) as u32,
                potential_rank: row.get(16)?,
                updated_at: row.get(17)?,
            })
        })?;
        let mut list = Vec::new();
        for item in rows {
            list.push(item?);
        }
        Ok(list)
    }

    pub fn get_kibo_progress_entry_for_uid(
        &self,
        raw_uid: &str,
        kibo_id: &str,
    ) -> Result<Option<KiboProgressEntry>, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let entry = conn
            .query_row(
                "SELECT kibo_id, skill_casts, target_casts, shiny_owned, pinned,
                        codex_no, name, rank_label, unlocked,
                        skill_mission_target, star_bond_count, star_bond_target,
                        level_current, level_target, potential_count, potential_target, potential_rank,
                        updated_at
                 FROM kibo_progress_v4
                 WHERE uid = ?1 AND kibo_id = ?2",
                params![uid, kibo_id],
                |row| {
                    Ok(KiboProgressEntry {
                        kibo_id: row.get(0)?,
                        skill_casts: row.get::<_, i64>(1)?.max(0) as u32,
                        target_casts: row.get::<_, i64>(2)?.max(1) as u32,
                        shiny_owned: row.get::<_, i64>(3)? != 0,
                        pinned: row.get::<_, i64>(4)? != 0,
                        codex_no: row.get(5)?,
                        name: row.get(6)?,
                        rank_label: row.get(7)?,
                        unlocked: row.get::<_, i64>(8)? != 0,
                        skill_mission_target: row.get::<_, i64>(9)?.max(1) as u32,
                        star_bond_count: row.get::<_, i64>(10)?.clamp(0, 5) as u32,
                        star_bond_target: row.get::<_, i64>(11)?.max(1) as u32,
                        level_current: row.get::<_, i64>(12)?.max(0) as u32,
                        level_target: row.get::<_, i64>(13)?.max(0) as u32,
                        potential_count: row.get::<_, i64>(14)?.max(0) as u32,
                        potential_target: row.get::<_, i64>(15)?.max(0) as u32,
                        potential_rank: row.get(16)?,
                        updated_at: row.get(17)?,
                    })
                },
            )
            .optional()?;
        Ok(entry)
    }

    pub fn upsert_kibo_progress(&self, entry: &KiboProgressEntry) -> Result<(), DbError> {
        let uid = self.get_active_uid();
        self.upsert_kibo_progress_for_uid(&uid, entry)
    }

    pub fn upsert_kibo_progress_for_uid(
        &self,
        raw_uid: &str,
        entry: &KiboProgressEntry,
    ) -> Result<(), DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let now = chrono::Utc::now().to_rfc3339();
        let target = entry.target_casts.max(1);
        let mission_target = entry.skill_mission_target.max(1);
        let bond_target = entry.star_bond_target.max(1);
        let bond_count = entry.star_bond_count.min(bond_target);
        conn.execute(
            "INSERT INTO kibo_progress_v4 (
                uid, kibo_id, skill_casts, target_casts, shiny_owned, pinned,
                codex_no, name, rank_label, unlocked,
                skill_mission_target, star_bond_count, star_bond_target,
                level_current, level_target, potential_count, potential_target, potential_rank,
                updated_at
             )
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18, ?19)
             ON CONFLICT(uid, kibo_id) DO UPDATE SET
               skill_casts = excluded.skill_casts,
               target_casts = excluded.target_casts,
               shiny_owned = excluded.shiny_owned,
               pinned = excluded.pinned,
               codex_no = CASE WHEN excluded.codex_no <> '' THEN excluded.codex_no ELSE kibo_progress_v4.codex_no END,
               name = CASE WHEN excluded.name <> '' THEN excluded.name ELSE kibo_progress_v4.name END,
               rank_label = CASE WHEN excluded.rank_label <> '' THEN excluded.rank_label ELSE kibo_progress_v4.rank_label END,
               unlocked = excluded.unlocked,
               skill_mission_target = excluded.skill_mission_target,
               star_bond_count = excluded.star_bond_count,
               star_bond_target = excluded.star_bond_target,
               level_current = CASE WHEN excluded.level_target > 0 OR excluded.level_current > 0 THEN excluded.level_current ELSE kibo_progress_v4.level_current END,
               level_target = CASE WHEN excluded.level_target > 0 THEN excluded.level_target ELSE kibo_progress_v4.level_target END,
               potential_count = CASE WHEN excluded.potential_target > 0 OR excluded.potential_count > 0 THEN excluded.potential_count ELSE kibo_progress_v4.potential_count END,
               potential_target = CASE WHEN excluded.potential_target > 0 THEN excluded.potential_target ELSE kibo_progress_v4.potential_target END,
               potential_rank = CASE WHEN excluded.potential_rank <> '' THEN excluded.potential_rank ELSE kibo_progress_v4.potential_rank END,
               updated_at = excluded.updated_at",
            params![
                uid,
                entry.kibo_id,
                entry.skill_casts as i64,
                target as i64,
                if entry.shiny_owned { 1 } else { 0 },
                if entry.pinned { 1 } else { 0 },
                entry.codex_no,
                entry.name,
                entry.rank_label,
                if entry.unlocked { 1 } else { 0 },
                mission_target as i64,
                bond_count as i64,
                bond_target as i64,
                entry.level_current as i64,
                entry.level_target as i64,
                entry.potential_count as i64,
                entry.potential_target as i64,
                entry.potential_rank,
                now
            ],
        )?;
        Ok(())
    }

    pub fn batch_upsert_kibo_progress(
        &self,
        entries: &[KiboProgressEntry],
    ) -> Result<usize, DbError> {
        let uid = self.get_active_uid();
        self.batch_upsert_kibo_progress_for_uid(&uid, entries)
    }

    pub fn batch_upsert_kibo_progress_for_uid(
        &self,
        raw_uid: &str,
        entries: &[KiboProgressEntry],
    ) -> Result<usize, DbError> {
        let uid = normalize_uid(raw_uid);
        let mut conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let tx = conn.transaction()?;
        let now = chrono::Utc::now().to_rfc3339();
        {
            let mut stmt = tx.prepare(
                "INSERT INTO kibo_progress_v4 (
                    uid, kibo_id, skill_casts, target_casts, shiny_owned, pinned,
                    codex_no, name, rank_label, unlocked,
                    skill_mission_target, star_bond_count, star_bond_target,
                    level_current, level_target, potential_count, potential_target, potential_rank,
                    updated_at
                 )
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18, ?19)
                 ON CONFLICT(uid, kibo_id) DO UPDATE SET
                   skill_casts = excluded.skill_casts,
                   target_casts = excluded.target_casts,
                   shiny_owned = excluded.shiny_owned,
                   pinned = excluded.pinned,
                   codex_no = CASE WHEN excluded.codex_no <> '' THEN excluded.codex_no ELSE kibo_progress_v4.codex_no END,
                   name = CASE WHEN excluded.name <> '' THEN excluded.name ELSE kibo_progress_v4.name END,
                   rank_label = CASE WHEN excluded.rank_label <> '' THEN excluded.rank_label ELSE kibo_progress_v4.rank_label END,
                   unlocked = excluded.unlocked,
                   skill_mission_target = excluded.skill_mission_target,
                   star_bond_count = excluded.star_bond_count,
                   star_bond_target = excluded.star_bond_target,
                   level_current = CASE WHEN excluded.level_target > 0 OR excluded.level_current > 0 THEN excluded.level_current ELSE kibo_progress_v4.level_current END,
                   level_target = CASE WHEN excluded.level_target > 0 THEN excluded.level_target ELSE kibo_progress_v4.level_target END,
                   potential_count = CASE WHEN excluded.potential_target > 0 OR excluded.potential_count > 0 THEN excluded.potential_count ELSE kibo_progress_v4.potential_count END,
                   potential_target = CASE WHEN excluded.potential_target > 0 THEN excluded.potential_target ELSE kibo_progress_v4.potential_target END,
                   potential_rank = CASE WHEN excluded.potential_rank <> '' THEN excluded.potential_rank ELSE kibo_progress_v4.potential_rank END,
                   updated_at = excluded.updated_at",
            )?;
            for entry in entries {
                let target = entry.target_casts.max(1);
                let mission_target = entry.skill_mission_target.max(1);
                let bond_target = entry.star_bond_target.max(1);
                let bond_count = entry.star_bond_count.min(bond_target);
                stmt.execute(params![
                    uid,
                    entry.kibo_id,
                    entry.skill_casts as i64,
                    target as i64,
                    if entry.shiny_owned { 1 } else { 0 },
                    if entry.pinned { 1 } else { 0 },
                    entry.codex_no,
                    entry.name,
                    entry.rank_label,
                    if entry.unlocked { 1 } else { 0 },
                    mission_target as i64,
                    bond_count as i64,
                    bond_target as i64,
                    entry.level_current as i64,
                    entry.level_target as i64,
                    entry.potential_count as i64,
                    entry.potential_target as i64,
                    entry.potential_rank,
                    now
                ])?;
            }
        }
        tx.commit()?;
        Ok(entries.len())
    }

    pub fn load_stamina_profile(&self) -> Result<StaminaProfile, DbError> {
        let uid = self.get_active_uid();
        self.load_stamina_profile_for_uid(&uid)
    }

    pub fn load_stamina_profile_for_uid(&self, raw_uid: &str) -> Result<StaminaProfile, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT current_value, max_value, regen_seconds, anchor_utc_ms, alert_threshold, lead_minutes, alert_enabled
             FROM stamina_profile_v2 WHERE profile_id = ?1",
        )?;
        let mut rows = stmt.query(params![uid])?;
        if let Some(row) = rows.next()? {
            return Ok(StaminaProfile {
                current_value: row.get(0)?,
                max_value: row.get(1)?,
                regen_seconds: row.get(2)?,
                anchor_utc_ms: row.get(3)?,
                alert_threshold: row.get(4)?,
                lead_minutes: row.get(5)?,
                alert_enabled: row.get::<_, i64>(6)? != 0,
            });
        }
        Ok(StaminaProfile::default())
    }

    pub fn save_stamina_profile(&self, profile: &StaminaProfile) -> Result<(), DbError> {
        let uid = self.get_active_uid();
        self.save_stamina_profile_for_uid(&uid, profile)
    }

    pub fn save_stamina_profile_for_uid(
        &self,
        raw_uid: &str,
        profile: &StaminaProfile,
    ) -> Result<(), DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        conn.execute(
            "INSERT INTO stamina_profile_v2
             (profile_id, current_value, max_value, regen_seconds, anchor_utc_ms, alert_threshold, lead_minutes, alert_enabled)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)
             ON CONFLICT(profile_id) DO UPDATE SET
               current_value = excluded.current_value,
               max_value = excluded.max_value,
               regen_seconds = excluded.regen_seconds,
               anchor_utc_ms = excluded.anchor_utc_ms,
               alert_threshold = excluded.alert_threshold,
               lead_minutes = excluded.lead_minutes,
               alert_enabled = excluded.alert_enabled",
            params![
                uid,
                profile.current_value,
                profile.max_value.max(1),
                profile.regen_seconds.max(60),
                profile.anchor_utc_ms,
                profile.alert_threshold.max(1),
                profile.lead_minutes.max(0),
                if profile.alert_enabled { 1 } else { 0 }
            ],
        )?;
        Ok(())
    }

    pub fn load_weekly_resources(&self, current_week_key: &str) -> Result<WeeklyResourceSnapshot, DbError> {
        let uid = self.get_active_uid();
        self.load_weekly_resources_for_uid(&uid, current_week_key)
    }

    pub fn load_weekly_resources_for_uid(
        &self,
        raw_uid: &str,
        current_week_key: &str,
    ) -> Result<WeeklyResourceSnapshot, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT week_key, remnant_remaining, remnant_total, blue_keystones, gold_keystones, commission_hotkey, updated_at_ms, last_note, account_level, account_exp, account_exp_max, home_level, account_name
             FROM weekly_resources_v1 WHERE profile_id = ?1",
        )?;
        let mut rows = stmt.query(params![uid])?;
        if let Some(row) = rows.next()? {
            let stored_week: String = row.get(0)?;
            let remnant_total: i32 = row.get::<_, i32>(2)?.max(1);
            let remnant_remaining: i32 = if stored_week == current_week_key {
                row.get::<_, i32>(1)?.clamp(0, remnant_total)
            } else {
                remnant_total
            };
            return Ok(WeeklyResourceSnapshot {
                week_key: current_week_key.to_string(),
                remnant_remaining,
                remnant_total,
                blue_keystones: row.get::<_, i32>(3)?.max(0),
                gold_keystones: row.get::<_, i32>(4)?.max(0),
                commission_hotkey: row.get(5)?,
                updated_at_ms: row.get(6)?,
                last_note: row.get(7)?,
                account_name: row.get(12).ok().flatten(),
                account_level: row.get(8).ok().flatten(),
                account_exp: row.get(9).ok().flatten(),
                account_exp_max: row.get(10).ok().flatten(),
                home_level: row.get(11).ok().flatten(),
            });
        }
        Ok(WeeklyResourceSnapshot::default_for_week(current_week_key))
    }

    pub fn save_weekly_resources(&self, snap: &WeeklyResourceSnapshot) -> Result<(), DbError> {
        let uid = self.get_active_uid();
        self.save_weekly_resources_for_uid(&uid, snap)
    }

    pub fn save_weekly_resources_for_uid(
        &self,
        raw_uid: &str,
        snap: &WeeklyResourceSnapshot,
    ) -> Result<(), DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        conn.execute(
            "INSERT INTO weekly_resources_v1
             (profile_id, week_key, remnant_remaining, remnant_total, blue_keystones, gold_keystones, commission_hotkey, updated_at_ms, last_note, account_level, account_exp, account_exp_max, home_level, account_name)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14)
             ON CONFLICT(profile_id) DO UPDATE SET
               week_key = excluded.week_key,
               remnant_remaining = excluded.remnant_remaining,
               remnant_total = excluded.remnant_total,
               blue_keystones = excluded.blue_keystones,
               gold_keystones = excluded.gold_keystones,
               commission_hotkey = excluded.commission_hotkey,
               updated_at_ms = excluded.updated_at_ms,
               last_note = excluded.last_note,
               account_level = excluded.account_level,
               account_exp = excluded.account_exp,
               account_exp_max = excluded.account_exp_max,
               home_level = excluded.home_level,
               account_name = excluded.account_name",
            params![
                uid,
                snap.week_key,
                snap.remnant_remaining.clamp(0, snap.remnant_total.max(1)),
                snap.remnant_total.max(1),
                snap.blue_keystones.max(0),
                snap.gold_keystones.max(0),
                snap.commission_hotkey,
                snap.updated_at_ms,
                snap.last_note,
                snap.account_level,
                snap.account_exp,
                snap.account_exp_max,
                snap.home_level,
                snap.account_name
            ],
        )?;
        Ok(())
    }

    pub fn list_schedule_tasks(&self) -> Result<Vec<ScheduleTask>, DbError> {
        let uid = self.get_active_uid();
        self.list_schedule_tasks_for_uid(&uid)
    }

    pub fn list_schedule_tasks_for_uid(&self, raw_uid: &str) -> Result<Vec<ScheduleTask>, DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT id, title, cadence, completed_period, sort_order
             FROM schedule_tasks_v2 WHERE uid = ?1 ORDER BY sort_order ASC, rowid ASC",
        )?;
        let rows = stmt.query_map(params![uid], |row| {
            Ok(ScheduleTask {
                id: row.get(0)?,
                title: row.get(1)?,
                cadence: row.get(2)?,
                completed_period: row.get(3)?,
                sort_order: row.get(4)?,
            })
        })?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    pub fn upsert_schedule_task(&self, task: &ScheduleTask) -> Result<(), DbError> {
        let uid = self.get_active_uid();
        self.upsert_schedule_task_for_uid(&uid, task)
    }

    pub fn upsert_schedule_task_for_uid(
        &self,
        raw_uid: &str,
        task: &ScheduleTask,
    ) -> Result<(), DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        conn.execute(
            "INSERT INTO schedule_tasks_v2 (uid, id, title, cadence, completed_period, sort_order)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6)
             ON CONFLICT(uid, id) DO UPDATE SET
               title = excluded.title,
               cadence = excluded.cadence,
               completed_period = excluded.completed_period,
               sort_order = excluded.sort_order",
            params![
                uid,
                task.id,
                task.title,
                task.cadence,
                task.completed_period,
                task.sort_order
            ],
        )?;
        Ok(())
    }

    pub fn delete_schedule_task(&self, id: &str) -> Result<(), DbError> {
        let uid = self.get_active_uid();
        self.delete_schedule_task_for_uid(&uid, id)
    }

    pub fn delete_schedule_task_for_uid(&self, raw_uid: &str, id: &str) -> Result<(), DbError> {
        let uid = normalize_uid(raw_uid);
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        conn.execute(
            "DELETE FROM schedule_tasks_v2 WHERE uid = ?1 AND id = ?2",
            params![uid, id],
        )?;
        Ok(())
    }

    pub fn save_auto_task_checkpoint(&self, cp: &AutoTaskCheckpoint) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let now = chrono::Utc::now().to_rfc3339();
        conn.execute(
            "INSERT INTO auto_task_checkpoints
             (task_id, task_name, step_index, total_steps, state, detail, updated_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)
             ON CONFLICT(task_id) DO UPDATE SET
               task_name = excluded.task_name,
               step_index = excluded.step_index,
               total_steps = excluded.total_steps,
               state = excluded.state,
               detail = excluded.detail,
               updated_at = excluded.updated_at",
            params![
                cp.task_id,
                cp.task_name,
                cp.step_index as i64,
                cp.total_steps as i64,
                cp.state,
                cp.detail,
                now
            ],
        )?;
        Ok(())
    }

    pub fn list_auto_task_checkpoints(&self) -> Result<Vec<AutoTaskCheckpoint>, DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        let mut stmt = conn.prepare(
            "SELECT task_id, task_name, step_index, total_steps, state, detail, updated_at
             FROM auto_task_checkpoints ORDER BY updated_at DESC",
        )?;
        let rows = stmt.query_map([], |row| {
            Ok(AutoTaskCheckpoint {
                task_id: row.get(0)?,
                task_name: row.get(1)?,
                step_index: row.get::<_, i64>(2)?.max(0) as u32,
                total_steps: row.get::<_, i64>(3)?.max(0) as u32,
                state: row.get(4)?,
                detail: row.get(5)?,
                updated_at: row.get(6)?,
            })
        })?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    pub fn clear_auto_task_checkpoint(&self, task_id: &str) -> Result<(), DbError> {
        let conn = self.conn.lock().map_err(|_| DbError::LockPoisoned)?;
        conn.execute(
            "DELETE FROM auto_task_checkpoints WHERE task_id = ?1",
            params![task_id],
        )?;
        Ok(())
    }
}

fn normalize_rfc3339_or_now(raw: &str) -> (String, chrono::DateTime<chrono::Utc>) {
    let when = chrono::DateTime::parse_from_rfc3339(raw.trim())
        .map(|dt| dt.with_timezone(&chrono::Utc))
        .unwrap_or_else(|_| chrono::Utc::now());
    (when.to_rfc3339(), when)
}

fn game_day_for_utc(when: chrono::DateTime<chrono::Utc>) -> String {
    use chrono::{Duration, FixedOffset};
    let bjt = FixedOffset::east_opt(8 * 3600).expect("valid UTC+8 offset");
    (when.with_timezone(&bjt) - Duration::hours(4)).format("%Y-%m-%d").to_string()
}

/// Returns current Azur Promilia game day in UTC+8 using 04:00 reset boundary.
pub fn current_game_day_bjt() -> String {
    game_day_for_utc(chrono::Utc::now())
}

/// Returns current Azur Promilia ISO game week (YYYY-Www) using Monday 04:00 UTC+8 boundary.
pub fn current_game_week_bjt() -> String {
    use chrono::{Datelike, Duration, FixedOffset, Utc};
    let bjt = FixedOffset::east_opt(8 * 3600).expect("valid UTC+8 offset");
    let shifted = Utc::now().with_timezone(&bjt) - Duration::hours(4);
    let iso = shifted.iso_week();
    format!("{}-W{:02}", iso.year(), iso.week())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn settings_roundtrip_persists_correctly() {
        let db = Database::open_in_memory().expect("open in-memory db");
        let mut settings = db.load_settings().expect("load default settings");
        assert_eq!(settings.theme, "light");
        settings.theme = "dark".to_string();
        settings.window_opacity = 0.85;
        settings.star_monitor_threshold = 0.92;
        db.save_settings(&settings).expect("save settings");

        let reloaded = db.load_settings().expect("reload settings");
        assert_eq!(reloaded.theme, "dark");
        assert!((reloaded.window_opacity - 0.85).abs() < f64::EPSILON);
        assert!((reloaded.star_monitor_threshold - 0.92).abs() < f64::EPSILON);
    }

    #[test]
    fn default_alarm_rules_are_seeded_and_editable() {
        let db = Database::open_in_memory().expect("open in-memory db");
        let rules = db.list_alarm_rules().expect("list alarm rules");
        assert_eq!(rules.len(), 3);

        let mut first = rules[0].clone();
        first.enabled = false;
        first.volume = 55;
        db.upsert_alarm_rule(&first).expect("update alarm rule");

        let updated = db.list_alarm_rules().expect("reload alarm rules");
        assert!(!updated[0].enabled);
        assert_eq!(updated[0].volume, 55);
    }

    #[test]
    fn star_detection_increments_daily_count() {
        let db = Database::open_in_memory().expect("open in-memory db");
        let day = "2026-12-09";
        assert_eq!(db.count_star_detections_for_day(day).unwrap(), 0);
        let c1 = db
            .record_star_detection(Some("xysg"), Some(4096.5), Some(3812.0), 0.94, day)
            .unwrap();
        let c2 = db
            .record_star_detection(Some("fls"), Some(3794.3), Some(6538.2), 0.91, day)
            .unwrap();
        assert_eq!(c1, 1);
        assert_eq!(c2, 2);
        assert_eq!(db.set_star_detections_for_day(day, 5).unwrap(), 5);
        assert_eq!(db.count_star_detections_for_day(day).unwrap(), 5);
        let c3 = db
            .record_star_detection(Some("xysg"), None, None, 0.95, day)
            .unwrap();
        assert_eq!(c3, 6);

        let calendar = db.list_star_calendar_days().unwrap();
        assert_eq!(calendar.len(), 1);
        assert_eq!(calendar[0].count, 6);
        assert_eq!(calendar[0].manual_count, 3);
        assert_eq!(calendar[0].auto_count, 3);

        db.save_kv_json("kibo_ranch_config_v1", "{\"ok\":true}").unwrap();
        assert_eq!(
            db.load_kv_json("kibo_ranch_config_v1").unwrap().as_deref(),
            Some("{\"ok\":true}")
        );
    }

    #[test]
    fn custom_route_map_crud_and_coverage_reset_by_day() {
        let db = Database::open_in_memory().expect("open in-memory db");
        let map = CustomRouteMap {
            id: "route-1".to_string(),
            name: "测试手绘路线".to_string(),
            region: "xysg".to_string(),
            routes: vec![RouteLine {
                id: "line-1".to_string(),
                color: "#FF5A5F".to_string(),
                points: vec![[1000.0, 2000.0], [1500.0, 2500.0]],
                recorded: false,
            }],
            updated_at: String::new(),
        };
        db.save_custom_route_map(&map).expect("save custom map");
        let list = db.list_custom_route_maps().expect("list custom maps");
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].name, "测试手绘路线");

        db.rename_custom_route_map("route-1", "改名路线")
            .expect("rename custom map");
        assert_eq!(db.list_custom_route_maps().unwrap()[0].name, "改名路线");

        let strokes = vec![CoverageStroke {
            x: 3200.0,
            y: 4100.0,
            radius_m: 60.0,
        }];
        db.save_map_coverage("xysg", "2026-12-09", 60.0, &strokes)
            .expect("save coverage");
        let same_day = db.load_map_coverage("xysg", "2026-12-09").unwrap();
        assert_eq!(same_day.strokes.len(), 1);
        assert!((same_day.mount_radius - 60.0).abs() < f64::EPSILON);

        let next_day = db.load_map_coverage("xysg", "2026-12-10").unwrap();
        assert!(next_day.strokes.is_empty());
        assert!((next_day.mount_radius - 60.0).abs() < f64::EPSILON);
    }

    #[test]
    fn game_day_reset_clears_live_map_records_but_preserves_calendar_and_new_records() {
        let db = Database::open_in_memory().unwrap();
        let parse_utc = |time: &str| {
            chrono::DateTime::parse_from_rfc3339(time).unwrap().with_timezone(&chrono::Utc)
        };
        let before = "2026-12-20T03:59:59+08:00";
        let after = "2026-12-20T04:00:00+08:00";
        let previous_day = game_day_for_utc(parse_utc(before));
        let today = game_day_for_utc(parse_utc(after));
        assert_eq!(previous_day, "2026-12-19");
        assert_eq!(today, "2026-12-20");
        db.record_star_detection(Some("xysg"), Some(100.0), Some(200.0), 0.95, &previous_day).unwrap();
        db.insert_star_map_marker_for_uid("default", "xysg", 100.0, 200.0, 0.95, "", "", before).unwrap();
        db.insert_star_map_marker_for_uid("default", "fls", 300.0, 400.0, 0.97, "", "", after).unwrap();
        let strokes = [CoverageStroke { x: 12.0, y: 34.0, radius_m: 55.0 }];
        db.save_map_coverage("xysg", &previous_day, 55.0, &strokes).unwrap();
        db.save_map_coverage("fls", &today, 65.0, &strokes).unwrap();

        db.clear_stale_map_coverage(&today).unwrap();
        db.insert_star_map_marker_for_uid("default", "xysg", 3165.0, 6100.0, 0.95, "egg:test", "", before).unwrap();
        assert_eq!(db.purge_expired_star_map_markers(&today).unwrap(), 1);
        assert_eq!(db.count_star_detections_for_day(&today).unwrap(), 0);
        assert_eq!(db.count_star_detections_for_day(&previous_day).unwrap(), 1);
        let markers = db.list_star_map_markers_for_uid("default", None).unwrap();
        assert_eq!(markers.len(), 2);
        assert_eq!(markers[0].region, "fls");
        assert_eq!(markers[1].game_day, previous_day);
        db.save_map_coverage("xysg", &previous_day, 55.0, &strokes).unwrap();
        assert!(db.load_map_coverage("xysg", &previous_day).unwrap().strokes.is_empty());
        let reset_coverage = db.load_map_coverage("xysg", &today).unwrap();
        assert!(reset_coverage.strokes.is_empty());
        assert_eq!(reset_coverage.mount_radius, 55.0);
        assert_eq!(db.load_map_coverage("fls", &today).unwrap().strokes.len(), 1);
    }

    #[test]
    fn switching_from_default_to_real_uid_migrates_star_markers_and_snapshots() {
        let db = Database::open_in_memory().unwrap();
        db.record_star_detection(Some("xysg"), Some(1000.0), Some(2000.0), 0.95, "2026-12-26")
            .unwrap();
        db.insert_star_map_marker_for_uid(
            "default", "xysg", 1000.0, 2000.0, 0.95, "r1", "路线一", "2026-12-26T08:00:00Z",
        )
        .unwrap();
        db.upsert_star_calendar_snapshot_for_uid(
            "default", "2026-12-26", "xysg", 1, "C:/snaps/a.png", "路线一", "2026-12-26T08:00:00Z",
        )
        .unwrap();

        // First-time UID detection moves detections, markers AND snapshots together
        db.set_active_uid("14156901709", None).unwrap();
        assert_eq!(db.list_star_map_markers_for_uid("14156901709", None).unwrap().len(), 1);
        assert_eq!(db.list_star_calendar_snapshots_for_uid("14156901709", None).unwrap().len(), 1);
        assert!(db.list_star_map_markers_for_uid("default", None).unwrap().is_empty());
        assert!(db.list_star_calendar_snapshots_for_uid("default", None).unwrap().is_empty());

        // Legacy orphan recovery: if an older version left markers/snapshots under 'default'
        // after star_detections were already moved, adopt_orphaned_default_star_data recovers them.
        db.insert_star_map_marker_for_uid(
            "default", "fls", 3000.0, 4000.0, 0.92, "r2", "路线二", "2026-12-25T08:00:00Z",
        )
        .unwrap();
        db.upsert_star_calendar_snapshot_for_uid(
            "default", "2026-12-25", "fls", 1, "C:/snaps/b.png", "路线二", "2026-12-25T08:00:00Z",
        )
        .unwrap();
        db.adopt_orphaned_default_star_data("14156901709");
        assert_eq!(db.list_star_map_markers_for_uid("14156901709", None).unwrap().len(), 2);
        assert_eq!(db.list_star_calendar_snapshots_for_uid("14156901709", None).unwrap().len(), 2);
    }

    #[test]
    fn egg_markers_snap_lock_reject_false_positives_and_sanitize_duplicates() {
        let db = Database::open_in_memory().unwrap();
        // 1) Far from any known fixed nest -> dropped immediately
        let fp = db
            .insert_star_map_marker_for_uid(
                "default", "fls", 500.0, 500.0, 0.91, "egg:monitor", "特殊奇波监控", "2026-12-31T08:00:00Z",
            )
            .unwrap();
        assert!(fp.is_none());

        // 2) Near real fls nest 150209 (3233.4, 2208.1) -> snaps & locks to exact coordinates
        let first = db
            .insert_star_map_marker_for_uid(
                "default", "fls", 3270.0, 2240.0, 0.90, "egg:monitor", "特殊奇波监控", "2026-12-31T08:01:00Z",
            )
            .unwrap()
            .expect("should snap to nest 150209");
        assert_eq!(first.route_id, "egg:nest:150209");
        assert!((first.x - 3233.4).abs() < 0.1 && (first.y - 2208.1).abs() < 0.1);

        // 3) Repeat sighting of same nest -> locked, returns None, updates max score
        let repeat = db
            .insert_star_map_marker_for_uid(
                "default", "fls", 3180.0, 2170.0, 0.96, "egg:monitor", "特殊奇波监控", "2026-12-31T08:10:00Z",
            )
            .unwrap();
        assert!(repeat.is_none());
        let list = db.list_star_map_markers_for_uid("default", Some("2026-12-31")).unwrap();
        assert_eq!(list.len(), 1);
        assert!((list[0].score - 0.96).abs() < 1e-6);

        // 4) Legacy dirty rows inserted directly into SQLite -> sanitize collapses duplicates & drops FPs
        {
            let conn = db.conn.lock().unwrap();
            conn.execute(
                "INSERT INTO star_map_markers (uid, game_day, region, x, y, score, route_id, route_name, detected_at)
                 VALUES ('default', '2026-12-31', 'fls', 3255.0, 2220.0, 0.98, 'egg:old', 'old', '2026-12-31T08:12:00Z')",
                [],
            ).unwrap();
            conn.execute(
                "INSERT INTO star_map_markers (uid, game_day, region, x, y, score, route_id, route_name, detected_at)
                 VALUES ('default', '2026-12-31', 'fls', 600.0, 600.0, 0.88, 'egg:fp', 'fp', '2026-12-31T08:13:00Z')",
                [],
            ).unwrap();
            let changed = Database::sanitize_egg_markers_conn(&conn).unwrap();
            assert!(changed >= 2);
        }
        let cleaned = db.list_star_map_markers_for_uid("default", Some("2026-12-31")).unwrap();
        assert_eq!(cleaned.len(), 1);
        assert_eq!(cleaned[0].route_id, "egg:nest:150209");
        assert!((cleaned[0].score - 0.98).abs() < 1e-6);
    }

    #[test]
    fn gacha_records_deduplicate_by_composite_key_and_preserve_order() {
        let db = Database::open_in_memory().expect("open in-memory db");
        let batch = vec![
            GachaRecord {
                uid: "14156901709".to_string(),
                record_id: "122347564449398796".to_string(),
                reward_index: 0,
                gacha_type: 1,
                pool_id: 1001,
                pool_name: "桃笺为契".to_string(),
                item_type: 9,
                item_id: 10034,
                item_name: "五谷丰登".to_string(),
                stars: 3,
                pulled_at_unix: 1795711862,
                display_time_utc8: "2026-11-27T00:51:02+08:00".to_string(),
                source: "blue-star-import".to_string(),
            },
            GachaRecord {
                uid: "14156901709".to_string(),
                record_id: "122347564449398796".to_string(),
                reward_index: 1,
                gacha_type: 1,
                pool_id: 1001,
                pool_name: "桃笺为契".to_string(),
                item_type: 1,
                item_id: 101008,
                item_name: "佩佩".to_string(),
                stars: 5,
                pulled_at_unix: 1795711862,
                display_time_utc8: "2026-11-27T00:51:02+08:00".to_string(),
                source: "blue-star-import".to_string(),
            },
        ];

        let first = db.import_gacha_records(&batch).expect("first import");
        assert_eq!(first.inserted, 2);
        assert_eq!(first.skipped, 0);

        let second = db.import_gacha_records(&batch).expect("second import");
        assert_eq!(second.inserted, 0);
        assert_eq!(second.skipped, 2);
        assert_eq!(second.total_in_account, 2);

        let accounts = db.list_gacha_accounts().expect("list accounts");
        assert_eq!(accounts.len(), 1);
        assert_eq!(accounts[0].five_star_count, 1);

        let loaded = db.load_gacha_records("14156901709").expect("load records");
        assert_eq!(loaded.len(), 2);
        assert_eq!(loaded[0].reward_index, 0);
        assert_eq!(loaded[1].item_name, "佩佩");
    }

    #[test]
    fn gacha_ocr_merges_json_by_minute_and_preserves_multiple_identical_draws() {
        let db = Database::open_in_memory().expect("open in-memory db");
        let imported = GachaRecord {
            uid: "test".into(),
            record_id: "original-json-id".into(),
            reward_index: 0,
            gacha_type: 9,
            pool_id: 9001,
            pool_name: "恒常观测".into(),
            item_type: 9,
            item_id: 10034,
            item_name: "五谷丰登".into(),
            stars: 3,
            pulled_at_unix: 1795711862,
            display_time_utc8: "2026-11-27T00:51:02+08:00".into(),
            source: "blue-star-import".into(),
        };
        db.import_gacha_records(&[imported.clone()]).unwrap();
        let mut ocr = imported;
        ocr.record_id = "ocr-9-1795711860-10034".into();
        ocr.source = "ocr-scan".into();
        ocr.pulled_at_unix = 1795711860;
        let mut repeated = ocr.clone();
        repeated.reward_index = 1;
        let mut other_pool = ocr.clone();
        other_pool.gacha_type = 1;
        other_pool.record_id = "ocr-1-1795711860-10034".into();
        let batch = [ocr, repeated, other_pool];
        let first = db.merge_gacha_ocr_records(&batch).unwrap();
        assert_eq!((first.inserted, first.skipped), (2, 1));
        let second = db.merge_gacha_ocr_records(&batch).unwrap();
        assert_eq!((second.inserted, second.skipped, second.total_in_account), (0, 3, 3));

        let cutoffs = db.get_latest_gacha_unix_by_pool("test").unwrap();
        assert_eq!(cutoffs.get(&9), Some(&1795711862));
        assert_eq!(cutoffs.get(&1), Some(&1795711860));

        let mut count_only = batch[0].clone();
        count_only.item_type = 0;
        count_only.item_id = 0;
        count_only.record_id = "ocr-9-1795711860-0".into();
        let counts: Vec<_> = (0..3).map(|index| {
            let mut row = count_only.clone();
            row.reward_index = index;
            row
        }).collect();
        let merged = db.merge_gacha_ocr_records(&counts).unwrap();
        assert_eq!((merged.inserted, merged.skipped), (1, 2));
        assert_eq!(db.merge_gacha_ocr_records(&counts).unwrap().inserted, 0);
    }

    #[test]
    fn kibo_progress_skill_casts_persist_and_enforce_min_target() {
        let db = Database::open_in_memory().expect("open in-memory db");
        db.upsert_kibo_progress(&KiboProgressEntry {
            kibo_id: "500024".to_string(),
            skill_casts: 25,
            target_casts: 50,
            shiny_owned: true,
            pinned: false,
            codex_no: "NO.13".to_string(),
            name: "菜鸡".to_string(),
            rank_label: "合星II".to_string(),
            unlocked: true,
            skill_mission_target: 50,
            star_bond_count: 5,
            star_bond_target: 5,
            level_current: 25,
            level_target: 30,
            potential_count: 3,
            potential_target: 4,
            potential_rank: "C级".to_string(),
            updated_at: String::new(),
        })
        .expect("upsert single");

        let count = db
            .batch_upsert_kibo_progress(&[
                KiboProgressEntry {
                    kibo_id: "500023".to_string(),
                    skill_casts: 14,
                    target_casts: 50,
                    shiny_owned: false,
                    pinned: true,
                    codex_no: "NO.12".to_string(),
                    name: "苗鸡".to_string(),
                    rank_label: "伴星I".to_string(),
                    unlocked: true,
                    skill_mission_target: 30,
                    star_bond_count: 4,
                    star_bond_target: 5,
                    level_current: 20,
                    level_target: 30,
                    potential_count: 2,
                    potential_target: 4,
                    potential_rank: "C级".to_string(),
                    updated_at: String::new(),
                },
                KiboProgressEntry {
                    kibo_id: "500220".to_string(),
                    skill_casts: 5,
                    target_casts: 0,
                    shiny_owned: false,
                    pinned: false,
                    codex_no: String::new(),
                    name: String::new(),
                    rank_label: String::new(),
                    unlocked: true,
                    skill_mission_target: 10,
                    star_bond_count: 3,
                    star_bond_target: 5,
                    level_current: 0,
                    level_target: 0,
                    potential_count: 0,
                    potential_target: 0,
                    potential_rank: String::new(),
                    updated_at: String::new(),
                },
            ])
            .expect("batch upsert");
        assert_eq!(count, 2);

        let all = db.list_kibo_progress().expect("list kibo progress");
        assert_eq!(all.len(), 3);
        let k = all.iter().find(|item| item.kibo_id == "500220").unwrap();
        assert_eq!(k.skill_casts, 5);
        assert_eq!(k.target_casts, 1);
        assert_eq!(k.star_bond_count, 3);
    }

    #[test]
    fn stamina_schedule_and_checkpoint_roundtrip() {
        let db = Database::open_in_memory().expect("open in-memory db");
        let tasks = db.list_schedule_tasks().expect("seeded schedule tasks");
        assert!(tasks.len() >= 6);

        let mut profile = db.load_stamina_profile().expect("default stamina");
        profile.current_value = 185;
        profile.alert_threshold = 210;
        db.save_stamina_profile(&profile).expect("save stamina");
        let reloaded = db.load_stamina_profile().expect("reload stamina");
        assert_eq!(reloaded.current_value, 185);
        assert_eq!(reloaded.alert_threshold, 210);

        db.save_auto_task_checkpoint(&AutoTaskCheckpoint {
            task_id: "daily-routine".to_string(),
            task_name: "每日后台签到与领取".to_string(),
            step_index: 2,
            total_steps: 5,
            state: "SUSPENDED_CHECKPOINT".to_string(),
            detail: "用户临时切回窗口操作，已保留第 2/5 步断点".to_string(),
            updated_at: String::new(),
        })
        .expect("save checkpoint");
        let cps = db.list_auto_task_checkpoints().expect("list checkpoints");
        assert_eq!(cps.len(), 1);
        assert_eq!(cps[0].step_index, 2);
    }

    #[test]
    fn multi_uid_data_is_strictly_isolated() {
        let db = Database::open_in_memory().expect("open in-memory db");

        // Account A: 14156901709
        db.set_active_uid("14156901709", Some("主号")).expect("switch to A");
        let mut p1 = StaminaProfile::default();
        p1.current_value = 240;
        db.save_stamina_profile(&p1).expect("save stamina A");
        db.upsert_kibo_progress(&KiboProgressEntry {
            kibo_id: "500024".to_string(),
            skill_casts: 50,
            target_casts: 50,
            shiny_owned: true,
            pinned: false,
            codex_no: "NO.13".to_string(),
            name: "菜鸡".to_string(),
            rank_label: "SSS".to_string(),
            unlocked: true,
            skill_mission_target: 50,
            star_bond_count: 5,
            star_bond_target: 5,
            level_current: 40,
            level_target: 40,
            potential_count: 4,
            potential_target: 4,
            potential_rank: "S级".to_string(),
            updated_at: String::new(),
        })
        .expect("save kibo A");
        db.set_star_detections_for_day("2026-12-10", 3).expect("save star A");

        // Account B: 99887766
        db.set_active_uid("99887766", Some("小号")).expect("switch to B");
        assert_eq!(db.load_stamina_profile().unwrap().current_value, 150);
        assert!(db.list_kibo_progress().unwrap().is_empty());
        assert_eq!(db.count_star_detections_for_day("2026-12-10").unwrap(), 0);
        assert!(db.list_schedule_tasks().unwrap().len() >= 6);

        let mut p2 = StaminaProfile::default();
        p2.current_value = 95;
        db.save_stamina_profile(&p2).expect("save stamina B");

        // Switch back to A -> A's isolated state remains intact
        db.set_active_uid("14156901709", None).expect("switch back to A");
        assert_eq!(db.load_stamina_profile().unwrap().current_value, 240);
        assert_eq!(db.list_kibo_progress().unwrap().len(), 1);
        assert_eq!(db.count_star_detections_for_day("2026-12-10").unwrap(), 3);

        let accounts = db.list_accounts().expect("list accounts");
        assert!(accounts.iter().any(|a| a.uid == "14156901709" && a.is_active && a.kibo_count == 1));
        assert!(accounts.iter().any(|a| a.uid == "99887766" && !a.is_active && a.stamina_value == Some(95)));
    }
}
