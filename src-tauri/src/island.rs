use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::Manager;
use tauri::{LogicalSize, PhysicalPosition, Position, Size};

// Layout defaults; UI uses the same numbers.
pub const COLLAPSED: (f64, f64) = (220.0, 64.0);
pub const EXPANDED: (f64, f64) = (600.0, 420.0);
pub const TOP_MARGIN: f64 = 12.0;

pub const BLUR_GRACE: std::time::Duration = Duration::from_millis(400); // starting default, not tuned

#[derive(Default)]
pub struct IslandState {
    pub expanded: bool,
    pub expanded_at: Option<std::time::Instant>,
    pub prev_foreground: Option<isize>,
}

pub fn restore_target(island_focused: bool, prev: Option<isize>) -> Option<isize> {
    if island_focused {
        prev
    } else {
        None
    }
}

#[cfg(windows)]
pub fn capture_foreground() -> Option<isize> {
    use windows_sys::Win32::UI::WindowsAndMessaging::GetForegroundWindow;
    // SAFETY: GetForegroundWindow has no preconditions and queries the system for the active window.
    let hwnd = unsafe { GetForegroundWindow() };
    let val = hwnd as isize;
    if val == 0 {
        None
    } else {
        Some(val)
    }
}

#[cfg(windows)]
pub fn restore_foreground(h: isize) {
    use windows_sys::Win32::UI::WindowsAndMessaging::{IsWindow, SetForegroundWindow};
    let hwnd = h as _;
    // SAFETY: IsWindow checks the window handle validity before SetForegroundWindow restores focus.
    unsafe {
        if IsWindow(hwnd) == 0 {
            return;
        }
        if SetForegroundWindow(hwnd) == 0 {
            log::warn!("SetForegroundWindow returned 0 for handle {}", h);
        }
    }
}

#[cfg(not(windows))]
pub fn capture_foreground() -> Option<isize> {
    None
}

#[cfg(not(windows))]
pub fn restore_foreground(_h: isize) {}

pub fn click_through_for_mode(expanded: bool) -> bool {
    !expanded
}

pub fn should_collapse_on_blur(
    expanded: bool,
    since_expand: Option<std::time::Duration>,
    grace: std::time::Duration,
) -> bool {
    expanded && since_expand.is_some_and(|d| d >= grace)
}

/// Calculates the physical top-left position for the island window on a monitor.
/// Returns (x, y) physical coordinates:
/// x = mon_x + (mon_w - round(win_w * scale)) / 2 (never left of mon_x)
/// y = mon_y + round(top_margin * scale)
pub fn island_position(
    monitor_pos: (i32, i32),
    monitor_size: (u32, u32),
    scale: f64,
    win_logical: (f64, f64),
    top_margin_logical: f64,
) -> (i32, i32) {
    let (mon_x, mon_y) = monitor_pos;
    let (mon_w, _) = monitor_size;
    let mon_w = mon_w as i32;

    let physical_w = (win_logical.0 * scale).round() as i32;
    let offset_x = (mon_w - physical_w) / 2;
    let x = mon_x + offset_x.max(0);

    let physical_margin = (top_margin_logical * scale).round() as i32;
    let y = mon_y + physical_margin;

    (x, y)
}

/// Helper to position and resize the window for collapsed or expanded mode on primary monitor (fallback: current).
pub fn position_island(window: &tauri::WebviewWindow, expanded: bool) -> Result<(), String> {
    let (w, h) = if expanded { EXPANDED } else { COLLAPSED };

    let monitor = window
        .primary_monitor()
        .map_err(|e| e.to_string())?
        .or_else(|| window.current_monitor().ok().flatten())
        .ok_or_else(|| "No monitor found".to_string())?;

    let mon_pos = monitor.position();
    let mon_size = monitor.size();
    let scale = monitor.scale_factor();

    let (phys_x, phys_y) = island_position(
        (mon_pos.x, mon_pos.y),
        (mon_size.width, mon_size.height),
        scale,
        (w, h),
        TOP_MARGIN,
    );

    window
        .set_size(Size::Logical(LogicalSize::new(w, h)))
        .map_err(|e| e.to_string())?;

    window
        .set_position(Position::Physical(PhysicalPosition::new(phys_x, phys_y)))
        .map_err(|e| e.to_string())?;

    Ok(())
}

/// Applies island position, click-through, and on expand shows and focuses the window.
pub fn apply_island_mode(window: &tauri::WebviewWindow, expanded: bool) -> Result<(), String> {
    position_island(window, expanded)?;

    let island_focused = if !expanded {
        window.is_focused().unwrap_or(false)
    } else {
        false
    };

    if let Err(e) = window.set_ignore_cursor_events(click_through_for_mode(expanded)) {
        log::warn!("Failed to set ignore cursor events: {}", e);
    }

    if expanded {
        window.show().map_err(|e| e.to_string())?;
        window.set_focus().map_err(|e| {
            log::warn!("Failed to set focus: {}", e);
            e.to_string()
        })?;
    } else {
        let state_mutex = window.app_handle().state::<Mutex<IslandState>>();
        match state_mutex.lock() {
            Ok(mut state) => {
                let prev = state.prev_foreground;
                if let Some(h) = restore_target(island_focused, prev) {
                    restore_foreground(h);
                    log::debug!("restored focus to previous window");
                }
                state.prev_foreground = None;
            }
            Err(e) => {
                log::warn!("Failed to lock IslandState on collapse: {}", e);
            }
        };
    }

    Ok(())
}

/// Sizes the main window to COLLAPSED or EXPANDED, positions it on the primary monitor
/// (fallback: current monitor), and on expand also shows and focuses the window.
#[tauri::command]
pub fn set_island_mode(app: tauri::AppHandle, expanded: bool) -> Result<(), String> {
    log::debug!("set_island_mode expanded={}", expanded);
    let window = app
        .get_webview_window("main")
        .ok_or_else(|| "Main window not found".to_string())?;

    apply_island_mode(&window, expanded)?;

    if let Some(state_mutex) = app.try_state::<std::sync::Mutex<IslandState>>() {
        match state_mutex.lock() {
            Ok(mut state) => {
                state.expanded = expanded;
                state.expanded_at = if expanded {
                    Some(Instant::now())
                } else {
                    None
                };
            }
            Err(e) => {
                log::warn!("Failed to lock IslandState in set_island_mode: {}", e);
            }
        }
    }

    Ok(())
}

/// Shared quit helper: shuts down the supervisor thread then exits the app.
#[tauri::command]
pub fn quit_app(app: tauri::AppHandle) {
    if let Some(sup) = app.try_state::<crate::supervisor::SupervisorHandle>() {
        sup.shutdown();
    }
    app.exit(0);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_island_position_scale_1_0() {
        let pos = island_position((0, 0), (1920, 1080), 1.0, COLLAPSED, TOP_MARGIN);
        // (1920 - 220) / 2 = 850
        assert_eq!(pos, (850, 12));
    }

    #[test]
    fn test_island_position_scale_1_5() {
        let pos = island_position((0, 0), (1920, 1080), 1.5, COLLAPSED, TOP_MARGIN);
        // (220 * 1.5) = 330; (1920 - 330) / 2 = 795
        // 12 * 1.5 = 18
        assert_eq!(pos, (795, 18));
    }

    #[test]
    fn test_island_position_scale_1_25() {
        let pos = island_position((0, 0), (1920, 1080), 1.25, EXPANDED, TOP_MARGIN);
        // (600 * 1.25) = 750; (1920 - 750) / 2 = 585
        // 12 * 1.25 = 15
        assert_eq!(pos, (585, 15));
    }

    #[test]
    fn test_island_position_negative_x() {
        let pos = island_position((-1920, 0), (1920, 1080), 1.0, COLLAPSED, TOP_MARGIN);
        // -1920 + 850 = -1070
        assert_eq!(pos, (-1070, 12));
    }

    #[test]
    fn test_island_position_window_wider_than_monitor() {
        // Monitor width 500, window width 600 -> offset negative, clamped to mon_x
        let pos = island_position((100, 50), (500, 900), 1.0, EXPANDED, TOP_MARGIN);
        assert_eq!(pos, (100, 62));
    }

    #[test]
    fn test_click_through_when_collapsed() {
        assert!(click_through_for_mode(false));
    }

    #[test]
    fn test_no_click_through_when_expanded() {
        assert!(!click_through_for_mode(true));
    }

    #[test]
    fn test_blur_ignored_when_collapsed() {
        assert!(!should_collapse_on_blur(
            false,
            Some(Duration::from_millis(500)),
            BLUR_GRACE
        ));
    }

    #[test]
    fn test_blur_ignored_within_grace() {
        assert!(!should_collapse_on_blur(
            true,
            Some(Duration::from_millis(200)),
            BLUR_GRACE
        ));
    }

    #[test]
    fn test_blur_collapses_after_grace() {
        assert!(should_collapse_on_blur(
            true,
            Some(Duration::from_millis(400)),
            BLUR_GRACE
        ));
        assert!(should_collapse_on_blur(
            true,
            Some(Duration::from_millis(500)),
            BLUR_GRACE
        ));
    }

    #[test]
    fn test_blur_ignored_without_expand_time() {
        assert!(!should_collapse_on_blur(true, None, BLUR_GRACE));
    }

    #[test]
    fn test_restore_when_focused_with_prev() {
        assert_eq!(restore_target(true, Some(12345)), Some(12345));
    }

    #[test]
    fn test_no_restore_when_not_focused() {
        assert_eq!(restore_target(false, Some(12345)), None);
    }

    #[test]
    fn test_no_restore_without_prev() {
        assert_eq!(restore_target(true, None), None);
    }
}
