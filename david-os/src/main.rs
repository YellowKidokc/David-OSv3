//! David-OS — David's own operating shell (Rust).
//!
//! Part 1 (live): FIS Organizer — point at a folder, pick what you want done
//! (rename / organize / delete / run), a folder.fis.json document always lands
//! in the folder, one SQLite DB per scope powers Search Everything.
//!   Engine: D:\\GitHub\\David-OSv3\\apps\\desktop-organizer (Python, port 8420)
//!   UI: the organizer's River FIS pages, hosted in this window.
//!
//! Parts planned (tray shows the roadmap honestly):
//!   Part 2: Mass Move · Part 3: Mass Delete · Part 4: Mass Understanding

use std::net::{SocketAddr, TcpStream};
use std::path::Path;
use std::process::{Command, Stdio};
use std::time::Duration;
use tao::event::WindowEvent;
use tao::event_loop::{ControlFlow, EventLoopBuilder};
use tao::window::WindowBuilder;
use tracing::{error, info};
use tray_icon::menu::{Menu, MenuEvent, MenuItem, PredefinedMenuItem};
use tray_icon::TrayIconBuilder;
use wry::WebViewBuilder;

const ORGANIZER_URL: &str = "http://127.0.0.1:8420/";

#[derive(Debug, Clone, Copy)]
enum AppEvent {
    Show,
    Search,
    Quit,
}

fn http_answers(address: &SocketAddr, probe_path: &str) -> bool {
    use std::io::{Read, Write};
    let Ok(mut stream) = TcpStream::connect_timeout(address, Duration::from_millis(500)) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(1)));
    if stream
        .write_all(
            format!(
                "GET {} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
                probe_path
            )
            .as_bytes(),
        )
        .is_err()
    {
        return false;
    }
    let mut head = [0u8; 12];
    matches!(stream.read(&mut head), Ok(n) if n >= 5 && head.starts_with(b"HTTP/"))
}

/// Start the FIS Organizer engine (apps/desktop-organizer) unless 8420 already
/// answers. Mirrors nerve's ensure_tpsearch_running. Only python processes
/// whose command line contains src.server are ever killed.
fn ensure_organizer_running() {
    use std::os::windows::process::CommandExt;
    use windows::Win32::System::Threading::CREATE_NO_WINDOW;

    let address = SocketAddr::from(([127, 0, 0, 1], 8420));
    if TcpStream::connect_timeout(&address, Duration::from_millis(200)).is_ok() {
        if http_answers(&address, "/api/search-stats") {
            info!("organizer engine already on 127.0.0.1:8420");
            return;
        }
        error!("8420 occupied but not answering; restarting organizer");
        let _ = Command::new("powershell")
            .args([
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | \
                 Where-Object { $_.CommandLine -like '*src.server*' } | \
                 ForEach-Object { Stop-Process -Id $_.ProcessId -Force }",
            ])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW.0)
            .status();
        std::thread::sleep(Duration::from_millis(500));
    }

    let app_dir = Path::new(r"D:\GitHub\David-OSv3\apps\desktop-organizer");
    let venv_py = Path::new(r"D:\GitHub\David-OSv3\.venv\Scripts\python.exe");
    let exe: std::ffi::OsString = if venv_py.exists() {
        venv_py.as_os_str().to_os_string()
    } else {
        "python".into()
    };
    let mut cmd = Command::new(&exe);
    cmd.args(["-m", "src.server", "--port", "8420", "--no-browser"])
        .current_dir(app_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW.0);
    match cmd.spawn() {
        Ok(_) => {
            info!("organizer engine started");
            for _ in 0..30 {
                if http_answers(&address, "/api/search-stats") {
                    break;
                }
                std::thread::sleep(Duration::from_millis(200));
            }
        }
        Err(e) => error!("could not start organizer engine: {}", e),
    }
}

fn main() -> anyhow::Result<()> {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::from_default_env()
                .add_directive("david_os=info".parse().unwrap()),
        )
        .init();

    ensure_organizer_running();

    let event_loop = EventLoopBuilder::<AppEvent>::with_user_event().build();
    let proxy = event_loop.create_proxy();
    let window = WindowBuilder::new()
        .with_title("David-OS · FIS Organizer")
        .with_inner_size(tao::dpi::LogicalSize::new(1460.0, 960.0))
        .build(&event_loop)?;
    window.set_visible(false); // tray-first: show on demand

    let webview = WebViewBuilder::new()
        .with_url(ORGANIZER_URL)
        .with_devtools(true)
        .build(&window)?;

    // Tray menu. The roadmap parts are disabled until they land.
    let menu = Menu::new();
    let item_show = MenuItem::new("David-OS (FIS Organizer)", true, None);
    let item_search = MenuItem::new("Search Everything", true, None);
    menu.append(&item_show).unwrap();
    menu.append(&item_search).unwrap();
    menu.append(&PredefinedMenuItem::separator()).unwrap();
    for label in [
        "Part 2 · Mass Move (planned)",
        "Part 3 · Mass Delete (planned)",
        "Part 4 · Mass Understanding (planned)",
    ] {
        menu.append(&MenuItem::new(label, false, None)).unwrap();
    }
    menu.append(&PredefinedMenuItem::separator()).unwrap();
    let item_quit = MenuItem::new("Quit", true, None);
    menu.append(&item_quit).unwrap();
    let show_id = item_show.id().0.clone();
    let search_id = item_search.id().0.clone();
    let quit_id = item_quit.id().0.clone();
    let _tray = TrayIconBuilder::new()
        .with_menu(Box::new(menu))
        .with_tooltip("David-OS")
        .build()
        .expect("tray icon");

    // tray-icon delivers menu events on its own channel; forward them into
    // the tao event loop so ControlFlow::Wait does not starve them.
    std::thread::spawn(move || loop {
        if let Ok(event) = MenuEvent::receiver().recv() {
            let msg = if event.id == show_id {
                Some(AppEvent::Show)
            } else if event.id == search_id {
                Some(AppEvent::Search)
            } else if event.id == quit_id {
                Some(AppEvent::Quit)
            } else {
                None
            };
            if let Some(msg) = msg {
                let _ = proxy.send_event(msg);
            }
        }
    });

    event_loop.run(move |event, _, control_flow| {
        *control_flow = ControlFlow::Wait;
        match event {
            tao::event::Event::WindowEvent {
                event: WindowEvent::CloseRequested,
                ..
            } => window.set_visible(false), // close hides; Quit exits
            tao::event::Event::UserEvent(msg) => match msg {
                AppEvent::Show => {
                    window.set_visible(true);
                    window.set_focus();
                }
                AppEvent::Search => {
                    let _ = webview.evaluate_script(
                        "window.location.href='http://127.0.0.1:8420/search';",
                    );
                    window.set_visible(true);
                    window.set_focus();
                }
                AppEvent::Quit => *control_flow = ControlFlow::Exit,
            },
            _ => {}
        }
    });
}
