use std::collections::VecDeque;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::Duration;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

use tauri::{AppHandle, Manager};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

// ── 全局状态 ──

static BACKEND_PROCESS: Mutex<Option<ProcessHandle>> = Mutex::new(None);
static BACKEND_PORT: Mutex<u16> = Mutex::new(0);
static BACKEND_READY: Mutex<bool> = Mutex::new(false);
static HEALTH_FAILURES: Mutex<u8> = Mutex::new(0);
static BACKEND_SPAWN_ERROR: Mutex<Option<String>> = Mutex::new(None);

// ── 进程句柄 ──

enum ProcessHandle {
    Sidecar {
        child: CommandChild,
        exit_error: Arc<Mutex<Option<String>>>,
    },
    Direct(Child),
}

impl ProcessHandle {
    fn kill(self) -> std::io::Result<()> {
        match self {
            ProcessHandle::Sidecar { child, .. } => child.kill().map_err(std::io::Error::other),
            ProcessHandle::Direct(mut c) => {
                kill_process_tree(c.id());
                let _ = c.kill();
                let _ = c.wait();
                Ok(())
            }
        }
    }

    fn is_alive(&mut self) -> bool {
        match self {
            ProcessHandle::Sidecar { child, .. } => pid_exists(child.pid()),
            ProcessHandle::Direct(child) => matches!(child.try_wait(), Ok(None)),
        }
    }
}

// ── 工具函数 ──

fn new_detached_cmd(program: &str) -> Command {
    let mut cmd = Command::new(program);
    #[cfg(target_os = "windows")]
    cmd.creation_flags(0x08000000 | 0x00000008); // CREATE_NO_WINDOW | DETACHED_PROCESS
    cmd
}

#[cfg(target_os = "windows")]
fn pid_exists(pid: u32) -> bool {
    use windows_sys::Win32::Foundation::{CloseHandle, STILL_ACTIVE};
    use windows_sys::Win32::System::Threading::{
        GetExitCodeProcess, OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION,
    };

    unsafe {
        let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if handle.is_null() {
            return false;
        }
        let mut exit_code = 0;
        let ok = GetExitCodeProcess(handle, &mut exit_code) != 0;
        CloseHandle(handle);
        ok && exit_code == STILL_ACTIVE as u32
    }
}

#[cfg(unix)]
fn pid_exists(pid: u32) -> bool {
    let result = unsafe { libc::kill(pid as libc::pid_t, 0) };
    result == 0 || std::io::Error::last_os_error().raw_os_error() == Some(libc::EPERM)
}

fn is_process_alive() -> bool {
    BACKEND_PROCESS
        .lock()
        .map(|mut process| process.as_mut().is_some_and(ProcessHandle::is_alive))
        .unwrap_or(false)
}

fn kill_process_tree(pid: u32) {
    if pid == 0 {
        return;
    }
    #[cfg(target_os = "windows")]
    {
        let _ = new_detached_cmd("taskkill")
            .args(["/F", "/T", "/PID", &pid.to_string()])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = new_detached_cmd("kill")
            .args(["-TERM", &format!("-{pid}")])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
}

fn health_url(port: u16) -> String {
    format!("http://127.0.0.1:{port}/api/health")
}

fn backend_base_url(port: u16) -> String {
    format!("http://127.0.0.1:{port}")
}

pub(super) fn startup_error() -> Option<String> {
    if let Some(error) = BACKEND_SPAWN_ERROR.lock().unwrap().clone() {
        return Some(error);
    }
    match BACKEND_PROCESS.lock().unwrap().as_mut()? {
        ProcessHandle::Sidecar { exit_error, .. } => exit_error.lock().unwrap().clone(),
        ProcessHandle::Direct(child) => child
            .try_wait()
            .ok()
            .flatten()
            .map(|status| format!("后端进程已退出 ({status})")),
    }
}

fn runtime_paths(app: &AppHandle) -> Result<(PathBuf, PathBuf), String> {
    let mut legacy_dir = PathBuf::new();
    if cfg!(target_os = "windows") {
        legacy_dir =
            std::env::current_exe().map_err(|error| format!("无法解析程序目录: {error}"))?;
        legacy_dir.pop();
        if tauri::is_dev() {
            return Ok((legacy_dir, PathBuf::new()));
        }
    }

    let mut data_dir = app
        .path()
        .app_local_data_dir()
        .map_err(|error| format!("无法解析应用数据目录: {error}"))?;
    if cfg!(target_os = "windows") {
        // MSI 与 MSIX 使用独立的用户数据。安装目录只用于读取旧版数据。
        data_dir.push("msi");
    }
    Ok((data_dir, legacy_dir))
}

fn find_project_root() -> Option<std::path::PathBuf> {
    if let Ok(manifest_dir) = std::env::var("CARGO_MANIFEST_DIR") {
        let root = std::path::PathBuf::from(&manifest_dir);
        if let Some(parent) = root.parent() {
            let parent = parent.to_path_buf();
            if parent.join("start_back_end.py").exists() {
                return Some(parent);
            }
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        if cwd.join("start_back_end.py").exists() {
            return Some(cwd);
        }
        if let Some(parent) = cwd.parent() {
            let parent = parent.to_path_buf();
            if parent.join("start_back_end.py").exists() {
                return Some(parent);
            }
        }
    }
    None
}

fn try_spawn_sidecar(app: &AppHandle, port: u16) -> Result<ProcessHandle, String> {
    let sidecar_cmd = app
        .shell()
        .sidecar("ems_simulate_backend")
        .map_err(|e| format!("无法定位后端 sidecar: {e}"))?;
    let (data_dir, legacy_dir) = runtime_paths(app)?;

    let (mut events, child) = sidecar_cmd
        .args(["--port", &port.to_string()])
        .env("EMS_ROOT_DIR", data_dir.as_os_str())
        .env("EMS_MSI_LEGACY_ROOT", legacy_dir.as_os_str())
        .spawn()
        .map_err(|e| format!("后端 sidecar 启动失败: {e}"))?;

    let exit_error = Arc::new(Mutex::new(None));
    let process_error = exit_error.clone();
    tauri::async_runtime::spawn(async move {
        let mut recent_errors = VecDeque::with_capacity(5);
        while let Some(event) = events.recv().await {
            match event {
                CommandEvent::Stdout(line) => {
                    eprintln!("[EMS backend] {}", String::from_utf8_lossy(&line));
                }
                CommandEvent::Stderr(line) => {
                    let line = String::from_utf8_lossy(&line);
                    eprintln!("[EMS backend error] {line}");
                    if !line.trim().is_empty() {
                        if recent_errors.len() == 5 {
                            recent_errors.pop_front();
                        }
                        recent_errors.push_back(line.trim().chars().take(512).collect::<String>());
                    }
                }
                CommandEvent::Error(error) => {
                    eprintln!("[EMS backend error] {error}");
                    *process_error.lock().unwrap() = Some(format!("后端进程错误: {error}"));
                }
                CommandEvent::Terminated(status) => {
                    let status = match (status.code, status.signal) {
                        (Some(code), _) => format!("退出代码 {code}"),
                        (_, Some(signal)) => format!("信号 {signal}"),
                        _ => "退出状态未知".to_string(),
                    };
                    let mut error = format!("后端进程已退出 ({status})");
                    for line in recent_errors {
                        error.push('\n');
                        error.push_str(&line);
                    }
                    *process_error.lock().unwrap() = Some(error);
                    break;
                }
                _ => {}
            }
        }
    });

    eprintln!(
        "[EMS] sidecar started, port={port}, data={}",
        data_dir.display()
    );
    Ok(ProcessHandle::Sidecar { child, exit_error })
}

fn try_spawn_python_direct(port: u16) -> Result<Child, String> {
    let project_root = find_project_root().ok_or_else(|| "未找到 start_back_end.py".to_string())?;
    let data_dir = project_root.to_string_lossy().to_string();

    for sub in &["data", "log", "config", "upload", "plan"] {
        let _ = std::fs::create_dir_all(format!("{data_dir}/{sub}"));
    }

    let python_cmds = if cfg!(target_os = "windows") {
        vec!["python", "python3", "py"]
    } else {
        vec!["python3", "python"]
    };

    let mut errors = Vec::new();
    for py in &python_cmds {
        let mut cmd = new_detached_cmd(py);
        match cmd
            .args(["start_back_end.py", "--port", &port.to_string()])
            .env("EMS_ROOT_DIR", &data_dir)
            .current_dir(&project_root)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
        {
            Ok(child) => {
                eprintln!(
                    "[EMS] direct python '{}' started, port={port}, root={data_dir}, pid={:?}",
                    py,
                    child.id()
                );
                return Ok(child);
            }
            Err(e) => errors.push(format!("{py}: {e}")),
        }
    }

    Err(format!("没有可用的 Python 解释器 ({})", errors.join("; ")))
}

// ── 公开 API ──

fn spawn_backend_checked(app: &AppHandle, port: u16) -> Result<String, String> {
    *BACKEND_SPAWN_ERROR.lock().unwrap() = None;
    *BACKEND_PORT.lock().unwrap() = port;
    *BACKEND_READY.lock().unwrap() = false;
    *HEALTH_FAILURES.lock().unwrap() = 0;

    let url = health_url(port);
    let process = match try_spawn_sidecar(app, port) {
        Ok(process) => process,
        Err(sidecar_error) if tauri::is_dev() || !cfg!(target_os = "windows") => {
            eprintln!("[EMS] {sidecar_error}; trying direct Python");
            try_spawn_python_direct(port)
                .map(ProcessHandle::Direct)
                .map_err(|python_error| format!("{sidecar_error}; {python_error}"))?
        }
        Err(error) => return Err(error),
    };

    *BACKEND_PROCESS.lock().unwrap() = Some(process);
    eprintln!("[EMS] backend process spawned on port {port}");
    Ok(url)
}

pub fn spawn_backend(app: &AppHandle) -> String {
    let port = match super::get_available_port() {
        Ok(port) => port,
        Err(error) => {
            eprintln!("[EMS] cannot allocate backend port: {error}");
            *BACKEND_SPAWN_ERROR.lock().unwrap() = Some(error);
            return health_url(0);
        }
    };
    match spawn_backend_checked(app, port) {
        Ok(url) => url,
        Err(error) => {
            eprintln!("[EMS] cannot start backend: {error}");
            *BACKEND_SPAWN_ERROR.lock().unwrap() = Some(error);
            health_url(port)
        }
    }
}

pub async fn wait_backend_ready(url: &str) -> bool {
    let client = reqwest::Client::builder()
        .no_proxy()
        .connect_timeout(Duration::from_secs(1))
        .timeout(Duration::from_secs(2))
        .build()
        .unwrap_or_else(|_| reqwest::Client::new());
    let start = std::time::Instant::now();
    let timeout = Duration::from_secs(15);

    loop {
        if startup_error().is_some() {
            return false;
        }
        if start.elapsed() > timeout {
            eprintln!("[EMS] backend startup timeout ({url})");
            *BACKEND_READY.lock().unwrap() = false;
            return false;
        }
        match client.get(url).send().await {
            Ok(resp) if resp.status().is_success() => {
                *BACKEND_READY.lock().unwrap() = true;
                *HEALTH_FAILURES.lock().unwrap() = 0;
                eprintln!("[EMS] backend ready -> {url}");
                return true;
            }
            _ => tokio::time::sleep(Duration::from_millis(500)).await,
        }
    }
}

pub async fn is_backend_ready() -> Result<bool, String> {
    if let Some(error) = startup_error() {
        return Err(error);
    }
    let process_alive = is_process_alive();
    let port = *BACKEND_PORT.lock().map_err(|e| e.to_string())?;
    let client = reqwest::Client::builder()
        .no_proxy()
        .connect_timeout(Duration::from_secs(1))
        .timeout(Duration::from_secs(2))
        .build()
        .map_err(|e| e.to_string())?;
    let health_ok = matches!(
        client.get(health_url(port)).send().await,
        Ok(resp) if resp.status().is_success()
    );
    let was_ready = *BACKEND_READY.lock().map_err(|e| e.to_string())?;
    let failures = *HEALTH_FAILURES.lock().map_err(|e| e.to_string())?;
    let (ready, next_failures) =
        super::evaluate_backend_status(process_alive, health_ok, was_ready, failures);

    *BACKEND_READY.lock().map_err(|e| e.to_string())? = ready;
    *HEALTH_FAILURES.lock().map_err(|e| e.to_string())? = next_failures;
    Ok(ready)
}

pub fn refresh_process_status() {
    if !is_process_alive() {
        if let Ok(mut ready) = BACKEND_READY.lock() {
            *ready = false;
        }
        if let Ok(mut failures) = HEALTH_FAILURES.lock() {
            *failures = 0;
        }
    }
}

pub fn get_backend_url() -> Result<String, String> {
    if let Some(error) = startup_error() {
        return Err(error);
    }
    let port = BACKEND_PORT.lock().map_err(|e| e.to_string())?;
    if *port == 0 {
        return Err("后端端口尚未分配".to_string());
    }
    Ok(backend_base_url(*port))
}

pub fn cleanup() {
    let handle = { BACKEND_PROCESS.lock().unwrap().take() };
    if let Some(h) = handle {
        eprintln!("[EMS] killing managed process handle");
        let _ = h.kill();
    }
}

pub fn stop() {
    cleanup();

    *BACKEND_READY.lock().unwrap() = false;
    *HEALTH_FAILURES.lock().unwrap() = 0;
}

pub fn restart(app: &AppHandle) -> Result<String, String> {
    let port = *BACKEND_PORT.lock().map_err(|e| e.to_string())?;
    stop();
    std::thread::sleep(Duration::from_millis(800));
    // 重启尽量复用原端口：WebView 当前页面来自这个 origin，切换端口会让
    // 页面仍指向已经失效的旧服务。
    for _ in 0..20 {
        if std::net::TcpListener::bind(("127.0.0.1", port)).is_ok() {
            return spawn_backend_checked(app, port);
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    Err(format!("后端端口 {port} 未能释放，无法重启"))
}
