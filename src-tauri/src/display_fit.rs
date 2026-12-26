use tauri::{PhysicalPosition, PhysicalSize, WebviewWindow, WindowEvent};

fn layout(width: u32, height: u32, dpi: f64) -> (PhysicalSize<u32>, f64) {
    // Keep at least the original logical layout, even on a small work area.
    let scale = dpi.min(width as f64 / 1000.0).min(height as f64 / 680.0);
    let min = PhysicalSize::new(
        ((1000.0 * scale).ceil() as u32).min(width),
        ((680.0 * scale).ceil() as u32).min(height),
    );
    (min, scale / dpi)
}

pub fn install(win: &WebviewWindow) {
    let window = win.clone();
    let previous = std::sync::Mutex::new(None);
    let fit = move || {
        let Ok(Some(monitor)) = window.current_monitor() else {
            return;
        };
        let work = monitor.work_area();
        let size = work.size;
        let dpi = monitor.scale_factor();
        if size.width == 0 || size.height == 0 {
            return;
        }
        let key = (work.position, size, dpi);
        // Geometry updates can themselves emit resize/move events.
        if previous.lock().unwrap().replace(key) == Some(key) {
            return;
        }
        let (min, zoom) = layout(size.width, size.height, dpi);
        let _ = window.set_min_size(Some(min));
        let _ = window.set_zoom(zoom);
        if window.is_maximized().unwrap_or(false) || window.is_minimized().unwrap_or(false) {
            return;
        }
        let (Ok(current), Ok(pos)) = (window.outer_size(), window.outer_position()) else {
            return;
        };
        let w = current.width.clamp(min.width, size.width);
        let h = current.height.clamp(min.height, size.height);
        if current.width != w || current.height != h {
            let _ = window.set_size(PhysicalSize::new(w, h));
        }
        let x = pos
            .x
            .clamp(work.position.x, work.position.x + (size.width - w) as i32);
        let y = pos
            .y
            .clamp(work.position.y, work.position.y + (size.height - h) as i32);
        if (x, y) != (pos.x, pos.y) {
            let _ = window.set_position(PhysicalPosition::new(x, y));
        }
    };
    fit();
    win.on_window_event(move |event| {
        if matches!(
            event,
            WindowEvent::ScaleFactorChanged { .. }
                | WindowEvent::Moved(_)
                | WindowEvent::Resized(_)
        ) {
            fit();
        }
    });
}

#[test]
fn desktop_matrix() {
    for (width, height) in [
        (960, 540),
        (1280, 720),
        (1366, 768),
        (1600, 900),
        (1920, 1080),
        (1920, 1200),
        (2560, 1440),
        (2560, 1600),
        (3440, 1440),
        (3840, 2160),
        (5120, 1440),
    ] {
        for dpi in [1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0] {
            let available = height - (48.0 * dpi) as u32;
            let (min, zoom) = layout(width, available, dpi);
            assert!(min.width <= width && min.height <= available);
            assert!(zoom > 0.0 && zoom <= 1.0);
            assert!(min.width as f64 / (dpi * zoom) >= 999.99);
            assert!(min.height as f64 / (dpi * zoom) >= 679.99);
            if width as f64 >= 1000.0 * dpi && available as f64 >= 680.0 * dpi {
                assert_eq!(zoom, 1.0);
            }
        }
    }
}
