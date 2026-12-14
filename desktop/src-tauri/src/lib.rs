use std::io::{Read, Write};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::{Manager, RunEvent};

/// 本地核心的默认监听地址（与 core/shiyuan/__main__.py 保持一致）。
const CORE_ADDR: &str = "127.0.0.1:8737";

/// 由桌面端拉起的核心进程句柄；退出时需要一并结束，避免残留后台服务。
struct CoreProcess(Mutex<Option<Child>>);

fn core_is_running() -> bool {
    let addr = match CORE_ADDR.parse() {
        Ok(addr) => addr,
        Err(_) => return false,
    };
    std::net::TcpStream::connect_timeout(&addr, std::time::Duration::from_millis(300)).is_ok()
}

/// 核心以 onedir 形式随安装包分发，启动时不再解压 180MB 到临时目录。
fn core_executable(app: &tauri::AppHandle) -> Option<PathBuf> {
    let root = app.path().resource_dir().ok()?;
    let candidate = root
        .join("binaries")
        .join("shiyuan-core")
        .join("shiyuan-core.exe");
    candidate.exists().then_some(candidate)
}

/// 读取设置页保存的数据目录指针；固定放在 %LOCALAPPDATA%\ShiyuanData\data-location.txt。
/// 目录不存在（例如外接盘未接回）时视为未设置，回退到默认位置。
fn custom_data_dir() -> Option<PathBuf> {
    let local = std::env::var("LOCALAPPDATA").ok()?;
    let raw = std::fs::read_to_string(
        PathBuf::from(local).join("ShiyuanData").join("data-location.txt"),
    )
    .ok()?;
    let path = PathBuf::from(raw.trim_start_matches('\u{feff}').trim());
    path.is_dir().then_some(path)
}

fn read_local_api_token(app: &tauri::AppHandle) -> Option<String> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(home) = std::env::var("SHIYUAN_HOME") {
        candidates.push(PathBuf::from(home));
    }
    if let Some(custom) = custom_data_dir() {
        candidates.push(custom);
    }
    if !cfg!(debug_assertions) {
        if let Ok(root) = app.path().resource_dir() {
            candidates.push(root.join("data"));
        }
    }
    if let Ok(local) = std::env::var("LOCALAPPDATA") {
        candidates.push(PathBuf::from(local).join("ShiyuanData"));
    }
    for base in candidates {
        if let Ok(value) = std::fs::read_to_string(base.join("api-token")) {
            let trimmed = value.trim().to_string();
            if !trimmed.is_empty() {
                return Some(trimmed);
            }
        }
    }
    None
}

/// 通知本机核心执行优雅退出（让 FastAPI lifespan 与内嵌 PostgreSQL 干净停机）。
fn send_graceful_shutdown(app: &tauri::AppHandle) {
    let addr = match CORE_ADDR.parse() {
        Ok(addr) => addr,
        Err(_) => return,
    };
    let mut stream = match std::net::TcpStream::connect_timeout(&addr, Duration::from_millis(400)) {
        Ok(stream) => stream,
        Err(_) => return,
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(800)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(800)));
    let auth_header = match read_local_api_token(app) {
        Some(token) => format!("Authorization: Bearer {token}\r\n"),
        None => String::new(),
    };
    let request = format!(
        "POST /api/system/shutdown HTTP/1.1\r\nHost: {CORE_ADDR}\r\n{auth_header}Content-Length: 0\r\nConnection: close\r\n\r\n"
    );
    let _ = stream.write_all(request.as_bytes());
    let mut buf = [0u8; 256];
    let _ = stream.read(&mut buf);
}

/// 先请求核心优雅关闭并等待子进程自然退出，超时再强杀，避免 PostgreSQL 残留脏 WAL。
fn shutdown_core_gracefully(app: &tauri::AppHandle, max_wait_ms: u64) {
    send_graceful_shutdown(app);
    let deadline = Instant::now() + Duration::from_millis(max_wait_ms);
    if let Some(state) = app.try_state::<CoreProcess>() {
        if let Ok(mut guard) = state.0.lock() {
            if let Some(mut child) = guard.take() {
                while Instant::now() < deadline {
                    match child.try_wait() {
                        Ok(Some(_)) => return,
                        Ok(None) => std::thread::sleep(Duration::from_millis(120)),
                        Err(_) => break,
                    }
                }
                let _ = child.kill();
                let _ = child.wait();
                return;
            }
        }
    }
    // 即使核心由外部进程启动，也稍等端口释放再启动安装程序。
    while Instant::now() < deadline && core_is_running() {
        std::thread::sleep(Duration::from_millis(120));
    }
}

/// 读取核心启动时写入的进程级访问令牌，交给前端放进 Authorization 头。
/// 数据目录规则与核心 config.app_home() 保持一致：
/// SHIYUAN_HOME > 设置页指针 > 安装目录 data\（release）> %LOCALAPPDATA%\ShiyuanData（源码调试）。
#[tauri::command]
fn api_token(app: tauri::AppHandle) -> Result<String, String> {
    read_local_api_token(&app).ok_or_else(|| "读取本地访问令牌失败：未找到 api-token".to_string())
}

/// 启动已下载校验的安装程序并优雅退出当前版本（由 ShellExecuteW 自动触发 UAC 提权）。
#[tauri::command]
fn install_downloaded_update(app: tauri::AppHandle, installer_path: String) -> Result<(), String> {
    let target = PathBuf::from(&installer_path);
    if !target.is_file() {
        return Err("安装包不存在，请重新下载".to_string());
    }
    let ext_ok = target
        .extension()
        .and_then(|value| value.to_str())
        .map(|value| value.eq_ignore_ascii_case("exe"))
        .unwrap_or(false);
    let name_ok = target
        .file_name()
        .and_then(|value| value.to_str())
        .map(|value| value.to_ascii_lowercase().starts_with("sourceloom"))
        .unwrap_or(false);
    let parent_ok = target
        .parent()
        .and_then(|value| value.file_name())
        .and_then(|value| value.to_str())
        .map(|value| value.eq_ignore_ascii_case("updates"))
        .unwrap_or(false);
    if !ext_ok || !name_ok || !parent_ok {
        return Err("安全校验未通过：仅允许启动 updates 目录下的 SourceLoom 安装程序".to_string());
    }

    // 优雅停止本地核心与内嵌 PostgreSQL，避免覆盖安装时文件被占用或数据库异常中断。
    shutdown_core_gracefully(&app, 6000);

    tauri_plugin_opener::open_path(&target, None::<&str>)
        .map_err(|err| format!("启动安装程序失败：{err}"))?;
    app.exit(0);
    Ok(())
}

/// 用系统默认关联打开原件；关联缺失（例如 .md 指向已卸载的应用）时
/// 交给 Windows「打开方式」，而不是静默失败。
#[tauri::command]
fn open_original(path: String) -> Result<(), String> {
    let target = PathBuf::from(&path);
    if !target.exists() {
        return Err("文件不存在或已被移动".to_string());
    }
    match tauri_plugin_opener::open_path(&target, None::<&str>) {
        Ok(()) => Ok(()),
        Err(err) => std::process::Command::new("rundll32.exe")
            .args(["shell32.dll,OpenAs_RunDLL", &path])
            .spawn()
            .map(|_| ())
            .map_err(|_| format!("无法打开原件：{err}")),
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![
            api_token,
            open_original,
            install_downloaded_update
        ])
        .setup(|app| {
            // 调试模式下由开发者自行启动核心（npm run core），安装包运行时才托管核心进程；
            // 若已有核心在监听（例如上一进程残留），则直接复用，不重复拉起。
            let mut child = None;
            if !cfg!(debug_assertions) && !core_is_running() {
                match core_executable(app.handle()) {
                    Some(exe) => match Command::new(&exe)
                        .stdin(Stdio::null())
                        .stdout(Stdio::null())
                        .stderr(Stdio::null())
                        .spawn()
                    {
                        Ok(spawned) => child = Some(spawned),
                        Err(err) => eprintln!("启动本地核心失败：{err}"),
                    },
                    None => eprintln!("未找到内置核心可执行文件"),
                }
            }
            app.manage(CoreProcess(Mutex::new(child)));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("启动拾源桌面端失败");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            shutdown_core_gracefully(app_handle, 2500);
        }
    });
}
