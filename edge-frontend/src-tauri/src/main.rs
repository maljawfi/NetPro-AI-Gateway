// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
//! Tauri desktop shell for NetPro AI Gateway.
//! غلاف سطح المكتب: يدير تشغيل البوابة المصاحبة (sidecar) كعملية فرعية،
//! يعيد تشغيلها تلقائياً عند السقوط (بحد أقصى)، ويوفّر أوامر IPC للواجهة
//! للتحكم بالمنفذ والحالة والإيقاف دون الحاجة لفتح نافذة طرفية.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::{Deserialize, Serialize};
use std::{
    fs::OpenOptions,
    net::{Ipv4Addr, SocketAddrV4, TcpListener},
    path::PathBuf,
    process::{Child, Command, Stdio},
    sync::Mutex,
    time::{Duration, Instant},
};
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, TrayIconBuilder, TrayIconEvent},
    Manager, WindowEvent,
};

const DEFAULT_PORT: u16 = 8787;
const MAX_RESTARTS: u8 = 3;

#[derive(Clone, Serialize)]
struct Status {
    state: String,
    message: String,
    base_url: String,
    port: u16,
    pid: Option<u32>,
    data_dir: String,
    log_path: String,
    desired_running: bool,
    restart_attempts: u8,
    uptime_seconds: Option<u64>,
}

#[derive(Serialize, Deserialize)]
struct DesktopSettings {
    port: u16,
}

struct Supervisor {
    child: Option<Child>,
    token: String,
    port: u16,
    desired_running: bool,
    restart_attempts: u8,
    next_restart_at: Option<Instant>,
    ready_since: Option<Instant>,
    status: Status,
}

impl Default for Supervisor {
    fn default() -> Self {
        Self::new(DEFAULT_PORT)
    }
}

impl Supervisor {
    fn new(port: u16) -> Self {
        Self {
            child: None,
            token: uuid::Uuid::new_v4().to_string(),
            port,
            desired_running: false,
            restart_attempts: 0,
            next_restart_at: None,
            ready_since: None,
            status: Status {
                state: "stopped".into(),
                message: String::new(),
                base_url: format!("http://127.0.0.1:{port}"),
                port,
                pid: None,
                data_dir: String::new(),
                log_path: String::new(),
                desired_running: false,
                restart_attempts: 0,
                uptime_seconds: None,
            },
        }
    }

    fn endpoint(&self, path: &str) -> String {
        format!("http://127.0.0.1:{}{path}", self.port)
    }

    fn publish_status(&mut self) {
        self.status.port = self.port;
        self.status.base_url = format!("http://127.0.0.1:{}", self.port);
        self.status.desired_running = self.desired_running;
        self.status.restart_attempts = self.restart_attempts;
        self.status.pid = self.child.as_ref().map(Child::id);
        self.status.uptime_seconds = self.ready_since.map(|start| start.elapsed().as_secs());
    }

    fn stop_owned_process(&mut self) -> Result<(), String> {
        let shutdown_url = self.endpoint("/api/desktop/shutdown");
        if let Some(child) = self.child.as_mut() {
            let _ = reqwest::blocking::Client::new()
                .post(shutdown_url)
                .header("X-Netpro-Supervisor", &self.token)
                .timeout(Duration::from_secs(2))
                .send();
            let deadline = Instant::now() + Duration::from_secs(5);
            while Instant::now() < deadline {
                if child.try_wait().map_err(|e| e.to_string())?.is_some() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(100));
            }
            if child.try_wait().map_err(|e| e.to_string())?.is_none() {
                child.kill().map_err(|e| e.to_string())?;
            }
            child.wait().map_err(|e| e.to_string())?;
        }
        self.child = None;
        self.ready_since = None;
        self.status.pid = None;
        self.status.uptime_seconds = None;
        Ok(())
    }

    fn request_stop(&mut self) -> Result<(), String> {
        self.desired_running = false;
        self.next_restart_at = None;
        self.restart_attempts = 0;
        self.stop_owned_process()?;
        self.status.state = "stopped".into();
        self.status.message = "Gateway stopped".into();
        self.publish_status();
        Ok(())
    }

    fn spawn(&mut self, app: &tauri::AppHandle) -> Result<(), String> {
        if let Some(child) = self.child.as_mut() {
            if child.try_wait().map_err(|e| e.to_string())?.is_none() {
                return Ok(());
            }
        }
        self.child = None;
        let probe = TcpListener::bind(SocketAddrV4::new(Ipv4Addr::LOCALHOST, self.port))
            .map_err(|_| format!("Port {} is occupied. Stop the existing process or choose another port.", self.port))?;
        drop(probe);

        let data = app.path().app_data_dir().map_err(|e| e.to_string())?;
        std::fs::create_dir_all(&data).map_err(|e| e.to_string())?;
        let target_cfg = data.join("gateway-config.json");
        if !target_cfg.exists() {
            let candidates = [
                PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../gateway-config.json"),
                std::env::current_dir().unwrap_or_default().join("gateway-config.json"),
                std::env::current_exe().ok().and_then(|p| p.parent().map(|d| d.join("gateway-config.json"))).unwrap_or_default(),
            ];
            for src in &candidates {
                if src.exists() && src != &target_cfg {
                    let _ = std::fs::copy(src, &target_cfg);
                    break;
                }
            }
        }
        let log_path = data.join("supervisor.log");
        let log = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&log_path)
            .map_err(|e| e.to_string())?;
        let mut command = if cfg!(debug_assertions) {
            let mut cmd = Command::new("python");
            cmd.arg(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../ai-gateway.py"));
            cmd
        } else {
            let exe = std::env::current_exe().map_err(|e| e.to_string())?;
            Command::new(
                exe.parent()
                    .ok_or("Missing application directory")?
                    .join("netpro-gateway.exe"),
            )
        };
        let port = self.port.to_string();
        command
            .args(["--host", "127.0.0.1", "--port", &port])
            .env("NETPRO_DATA_DIR", &data)
            .env("NETPRO_SUPERVISOR_TOKEN", &self.token)
            .current_dir(&data)
            .stdin(Stdio::null())
            .stdout(Stdio::from(log.try_clone().map_err(|e| e.to_string())?))
            .stderr(Stdio::from(log));
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        self.child = Some(command.spawn().map_err(|e| format!("Cannot start gateway: {e}"))?);
        self.status.state = "starting".into();
        self.status.message = "Waiting for gateway readiness".into();
        self.status.data_dir = data.display().to_string();
        self.status.log_path = log_path.display().to_string();
        self.publish_status();

        let deadline = Instant::now() + Duration::from_secs(20);
        let client = reqwest::blocking::Client::new();
        while Instant::now() < deadline {
            if let Some(exit) = self
                .child
                .as_mut()
                .expect("child exists during readiness")
                .try_wait()
                .map_err(|e| e.to_string())?
            {
                self.child = None;
                self.publish_status();
                return Err(format!("Gateway exited: {exit}. See {}", log_path.display()));
            }
            if let Ok(response) = client
                .get(self.endpoint("/api/desktop/status"))
                .header("X-Netpro-Supervisor", &self.token)
                .timeout(Duration::from_millis(500))
                .send()
            {
                if response.status().is_success() {
                    if let Ok(body) = response.json::<serde_json::Value>() {
                        if body["service"] == "netpro-desktop-gateway" {
                            self.status.state = "ready".into();
                            self.status.message = "Gateway is ready".into();
                            self.ready_since = Some(Instant::now());
                            self.next_restart_at = None;
                            self.publish_status();
                            return Ok(());
                        }
                    }
                }
            }
            std::thread::sleep(Duration::from_millis(200));
        }
        let _ = self.stop_owned_process();
        Err(format!("Gateway readiness timed out; see {}", log_path.display()))
    }

    fn request_start(&mut self, app: &tauri::AppHandle) -> Result<(), String> {
        self.desired_running = true;
        self.restart_attempts = 0;
        self.next_restart_at = None;
        match self.spawn(app) {
            Ok(()) => Ok(()),
            Err(error) => {
                self.desired_running = false;
                self.status.state = "error".into();
                self.status.message = error.clone();
                self.publish_status();
                Err(error)
            }
        }
    }

    fn schedule_restart(&mut self, reason: String) {
        if !self.desired_running || self.restart_attempts >= MAX_RESTARTS {
            self.desired_running = false;
            self.status.state = "error".into();
            self.status.message = if self.restart_attempts >= MAX_RESTARTS {
                format!("{reason}. Automatic restart limit reached")
            } else {
                reason
            };
            self.publish_status();
            return;
        }
        self.restart_attempts += 1;
        let delay = 1u64 << (self.restart_attempts - 1);
        self.next_restart_at = Some(Instant::now() + Duration::from_secs(delay));
        self.status.state = "restarting".into();
        self.status.message = format!("{reason}. Restart {}/{} in {}s", self.restart_attempts, MAX_RESTARTS, delay);
        self.publish_status();
    }

    fn observe(&mut self, app: &tauri::AppHandle) {
        if let Some(child) = self.child.as_mut() {
            match child.try_wait() {
                Ok(Some(exit)) => {
                    self.child = None;
                    self.ready_since = None;
                    self.schedule_restart(format!("Gateway exited: {exit}"));
                }
                Ok(None) => {
                    if self.ready_since.is_some_and(|start| start.elapsed() >= Duration::from_secs(30)) {
                        self.restart_attempts = 0;
                    }
                    self.publish_status();
                    return;
                }
                Err(error) => {
                    self.child = None;
                    self.ready_since = None;
                    self.schedule_restart(format!("Cannot inspect gateway: {error}"));
                }
            }
        }
        if self.desired_running && self.next_restart_at.is_some_and(|at| Instant::now() >= at) {
            self.next_restart_at = None;
            if let Err(error) = self.spawn(app) {
                self.schedule_restart(error);
            }
        }
        self.publish_status();
    }
}

fn settings_path(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    Ok(app.path().app_data_dir().map_err(|e| e.to_string())?.join("desktop-settings.json"))
}

fn load_port(app: &tauri::AppHandle) -> u16 {
    settings_path(app)
        .ok()
        .and_then(|path| std::fs::read(path).ok())
        .and_then(|bytes| serde_json::from_slice::<DesktopSettings>(&bytes).ok())
        .map(|settings| settings.port)
        .filter(|port| *port >= 1024)
        .unwrap_or(DEFAULT_PORT)
}

fn save_port(app: &tauri::AppHandle, port: u16) -> Result<(), String> {
    let path = settings_path(app)?;
    let parent = path.parent().ok_or("Missing settings directory")?;
    std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    let temp = path.with_extension("json.tmp");
    let bytes = serde_json::to_vec_pretty(&DesktopSettings { port }).map_err(|e| e.to_string())?;
    std::fs::write(&temp, bytes).map_err(|e| e.to_string())?;
    std::fs::rename(temp, path).map_err(|e| e.to_string())
}

fn show_main(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

#[tauri::command]
async fn gateway_start(app: tauri::AppHandle) -> Result<Status, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<Mutex<Supervisor>>();
        let mut supervisor = state.lock().map_err(|e| e.to_string())?;
        supervisor.request_start(&app)?;
        Ok(supervisor.status.clone())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn gateway_stop(app: tauri::AppHandle) -> Result<Status, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<Mutex<Supervisor>>();
        let mut supervisor = state.lock().map_err(|e| e.to_string())?;
        supervisor.request_stop()?;
        Ok(supervisor.status.clone())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn gateway_status(app: tauri::AppHandle) -> Result<Status, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<Mutex<Supervisor>>();
        let mut supervisor = state.lock().map_err(|e| e.to_string())?;
        supervisor.observe(&app);
        Ok(supervisor.status.clone())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn gateway_configure_port(app: tauri::AppHandle, port: u16) -> Result<Status, String> {
    tauri::async_runtime::spawn_blocking(move || {
        if port < 1024 {
            return Err("Use a port between 1024 and 65535".into());
        }
        let state = app.state::<Mutex<Supervisor>>();
        let mut supervisor = state.lock().map_err(|e| e.to_string())?;
        supervisor.observe(&app);
        if supervisor.child.is_some() || supervisor.desired_running {
            return Err("Stop the gateway before changing its port".into());
        }
        let probe = TcpListener::bind(SocketAddrV4::new(Ipv4Addr::LOCALHOST, port))
            .map_err(|_| format!("Port {port} is occupied"))?;
        drop(probe);
        save_port(&app, port)?;
        supervisor.port = port;
        supervisor.status.state = "stopped".into();
        supervisor.status.message = format!("Port changed to {port}");
        supervisor.publish_status();
        Ok(supervisor.status.clone())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn supervisor_starts_without_child_and_has_private_token() {
        let supervisor = Supervisor::default();
        assert!(supervisor.child.is_none());
        assert_eq!(supervisor.status.state, "stopped");
        assert_ne!(supervisor.token, Supervisor::default().token);
    }

    #[test]
    fn stopping_idle_supervisor_is_idempotent() {
        let mut supervisor = Supervisor::default();
        assert!(supervisor.request_stop().is_ok());
        assert!(supervisor.request_stop().is_ok());
        assert!(supervisor.child.is_none());
        assert!(!supervisor.desired_running);
    }

    #[test]
    fn restart_policy_is_bounded_and_exponential() {
        let mut supervisor = Supervisor::default();
        supervisor.desired_running = true;
        supervisor.schedule_restart("failure one".into());
        assert_eq!(supervisor.restart_attempts, 1);
        assert_eq!(supervisor.status.state, "restarting");
        supervisor.schedule_restart("failure two".into());
        supervisor.schedule_restart("failure three".into());
        supervisor.schedule_restart("failure four".into());
        assert_eq!(supervisor.restart_attempts, MAX_RESTARTS);
        assert!(!supervisor.desired_running);
        assert!(supervisor.status.message.contains("limit"));
    }
}

fn main() {
    tauri::Builder::default()
        .manage(Mutex::new(Supervisor::default()))
        .setup(|app| {
            {
                let state = app.state::<Mutex<Supervisor>>();
                let mut supervisor = state.lock().map_err(|e| e.to_string())?;
                supervisor.port = load_port(&app.handle());
                supervisor.publish_status();
            }
            let open = MenuItem::with_id(app, "open", "Open NetPro", true, None::<&str>)?;
            let start = MenuItem::with_id(app, "start", "Start gateway", true, None::<&str>)?;
            let stop = MenuItem::with_id(app, "stop", "Stop gateway", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Exit completely", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &start, &stop, &quit])?;
            let mut tray = TrayIconBuilder::new()
                .menu(&menu)
                .show_menu_on_left_click(false)
                .tooltip("NetPro AI Gateway")
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "open" => show_main(app),
                    "start" => {
                        let handle = app.clone();
                        tauri::async_runtime::spawn(async move {
                            let _ = gateway_start(handle).await;
                        });
                    }
                    "stop" => {
                        let handle = app.clone();
                        tauri::async_runtime::spawn(async move {
                            let _ = gateway_stop(handle).await;
                        });
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if matches!(event, TrayIconEvent::DoubleClick { button: MouseButton::Left, .. }) {
                        show_main(tray.app_handle());
                    }
                });
            if let Some(icon) = app.default_window_icon() {
                tray = tray.icon(icon.clone());
            }
            tray.build(app)?;
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .invoke_handler(tauri::generate_handler![
            gateway_start,
            gateway_stop,
            gateway_status,
            gateway_configure_port
        ])
        .build(tauri::generate_context!())
        .expect("Cannot initialize desktop application")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                if let Ok(mut supervisor) = app.state::<Mutex<Supervisor>>().lock() {
                    let _ = supervisor.request_stop();
                }
            }
        });
}
