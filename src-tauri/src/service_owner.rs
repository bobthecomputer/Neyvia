//! Whose program answers on Neyvia's port. The port is the same for every account on a computer, so it can belong to
//! somebody else's Neyvia, or to any program that took it first. This window must not run code from there or send it chats.
use std::time::{Duration, Instant};
use tokio::{net::TcpStream, sync::Mutex, time::timeout};

#[derive(Clone, Copy, Debug, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Holder {
    Nobody,
    Own,
    Other,
    /// The system gave no answer; the person's own window keeps working as before.
    Unknown,
}

static LAST: Mutex<Option<(Instant, Holder)>> = Mutex::const_new(None);

/// The page's loader asks this before it uses the service (`DESKTOP_LOADER` in vite.config.mjs).
#[tauri::command]
pub async fn pc_service_holder() -> Holder {
    // One look at a time: the window and the page ask together when the app opens, and one answer serves both.
    let mut last = LAST.lock().await;
    if let Some((at, found @ (Holder::Own | Holder::Unknown))) = *last {
        if at.elapsed() < Duration::from_secs(5) {
            return found;
        }
    }
    let port = super::pc_service_port();
    let answers = timeout(Duration::from_millis(800), TcpStream::connect(("127.0.0.1", port))).await;
    let found = if matches!(answers, Ok(Ok(_))) { listener(port).await } else { Holder::Nobody };
    *last = Some((Instant::now(), found));
    found
}

#[cfg(windows)]
async fn output(program: &str, args: &[&str]) -> Option<std::process::Output> {
    let mut command = tokio::process::Command::new(program);
    super::hide_child_console(&mut command);
    command.args(args).kill_on_drop(true);
    timeout(Duration::from_secs(5), command.output()).await.ok()?.ok()
}

/// Asked of macOS itself. lsof first asks every mounted disk, and a network drive that sleeps can keep it there for a
/// minute; netstat stays silent when some programs start it.
#[cfg(target_os = "macos")]
async fn listener(port: u16) -> Holder {
    tokio::task::spawn_blocking(move || mac_listener(port)).await.unwrap_or(Holder::Unknown)
}

/// macOS shows a normal account only its own programs, so a port that answers and is not listed is somebody else's.
#[cfg(target_os = "macos")]
fn mac_listener(port: u16) -> Holder {
    use std::{ffi::c_void, mem::size_of};
    const ONE_ACCOUNT: u32 = 4; // PROC_UID_ONLY
    const SOCKET: i32 = 3; // PROC_PIDFDSOCKETINFO
    // SAFETY: each call writes at most the number of bytes it is told about into a buffer of that size.
    unsafe {
        let mut programs = vec![0i32; 1 << 16];
        let size = (programs.len() * size_of::<i32>()) as i32;
        let filled = libc::proc_listpids(ONE_ACCOUNT, libc::getuid(), programs.as_mut_ptr().cast::<c_void>(), size);
        if filled <= 0 {
            return Holder::Unknown;
        }
        for &program in programs[..filled as usize / size_of::<i32>()].iter().filter(|program| **program > 0) {
            let needed = libc::proc_pidinfo(program, libc::PROC_PIDLISTFDS, 0, std::ptr::null_mut(), 0);
            if needed <= 0 {
                continue;
            }
            let mut open: Vec<libc::proc_fdinfo> = Vec::with_capacity(needed as usize / size_of::<libc::proc_fdinfo>() + 32);
            let room = (open.capacity() * size_of::<libc::proc_fdinfo>()) as i32;
            let filled = libc::proc_pidinfo(program, libc::PROC_PIDLISTFDS, 0, open.as_mut_ptr().cast::<c_void>(), room);
            open.set_len(filled.max(0) as usize / size_of::<libc::proc_fdinfo>());
            for file in open.iter().filter(|file| file.proc_fdtype == libc::PROX_FDTYPE_SOCKET as u32) {
                let mut socket = [0u8; SOCKET_INFO];
                let filled = libc::proc_pidfdinfo(program, file.proc_fd, SOCKET, socket.as_mut_ptr().cast::<c_void>(), SOCKET_INFO as i32);
                if filled as usize == SOCKET_INFO && listens(&socket, port) {
                    return Holder::Own;
                }
            }
        }
    }
    Holder::Other
}

/// The size of `struct socket_fdinfo` in macOS's <sys/proc_info.h>, and below where it keeps what is asked here.
#[cfg(target_os = "macos")]
const SOCKET_INFO: usize = 792;

/// Whether this socket waits for connections on the port, at 127.0.0.1 or at every address.
#[cfg(target_os = "macos")]
fn listens(socket: &[u8; SOCKET_INFO], port: u16) -> bool {
    let number = |at: usize| i32::from_ne_bytes([socket[at], socket[at + 1], socket[at + 2], socket[at + 3]]);
    let (kind, local_port, version, address, state) = (number(256), number(268), socket[288], &socket[312..328], number(344));
    let reachable = address[..12].iter().all(|byte| *byte == 0)
        && (address[12..] == [0; 4] || (version & 1 != 0 && address[12..] == [127, 0, 0, 1]));
    kind == 2 && state == 1 && u16::from_be(local_port as u16) == port && reachable
}

#[cfg(target_os = "linux")]
async fn listener(port: u16) -> Holder {
    use std::os::unix::fs::MetadataExt;
    match (std::fs::read_to_string("/proc/net/tcp"), std::fs::metadata("/proc/self")) {
        (Ok(table), Ok(own)) => from_proc_net(&table, port, own.uid()),
        _ => Holder::Unknown,
    }
}

/// `/proc/net/tcp`: local address, remote address, state (0A listens), ..., account number.
#[cfg(any(target_os = "linux", test))]
fn from_proc_net(table: &str, port: u16, own: u32) -> Holder {
    let port = format!(":{port:04X}");
    let account = table.lines().skip(1)
        .map(|line| line.split_whitespace().collect::<Vec<_>>())
        .find(|cols| cols.len() > 7 && cols[1].ends_with(&port) && cols[3] == "0A")
        .and_then(|cols| cols[7].parse::<u32>().ok());
    match account {
        Some(account) if account == own => Holder::Own,
        // The system itself (0) may hold a port for a program the person started, as Docker does.
        Some(account) if account != 0 => Holder::Other,
        _ => Holder::Unknown,
    }
}

#[cfg(windows)]
async fn listener(port: u16) -> Holder {
    let (connections, programs) = tokio::join!(
        output("netstat.exe", &["-ano", "-p", "TCP"]),
        output("tasklist.exe", &["/FO", "CSV", "/NH"]),
    );
    let (Some(connections), Some(programs)) = (connections, programs) else { return Holder::Unknown };
    from_windows(&String::from_utf8_lossy(&connections.stdout), &String::from_utf8_lossy(&programs.stdout), port, std::process::id())
}

/// Every signed-in Windows account has its own session number; 0 is Windows itself and its services.
#[cfg(any(windows, test))]
fn from_windows(connections: &str, programs: &str, port: u16, own_pid: u32) -> Holder {
    let exact = format!("127.0.0.1:{port}");
    let any = format!("0.0.0.0:{port}");
    // The word for "listening" is translated; a listener is the row whose other end is 0.0.0.0:0.
    let rows: Vec<Vec<&str>> = connections.lines().map(|line| line.split_whitespace().collect()).collect();
    let pid = [exact, any].iter().find_map(|address| {
        rows.iter().find(|cols| cols.len() >= 5 && cols[1] == address.as_str() && cols[2] == "0.0.0.0:0")
            .and_then(|cols| cols[cols.len() - 1].parse::<u32>().ok())
    });
    let session = |pid: u32| {
        programs.lines().map(|line| line.trim().trim_matches('"').split("\",\"").collect::<Vec<_>>())
            .find(|cols| cols.len() >= 4 && cols[1] == pid.to_string())
            .and_then(|cols| cols[3].parse::<u32>().ok())
    };
    match (pid.and_then(session), session(own_pid)) {
        (Some(theirs), Some(own)) if theirs == own => Holder::Own,
        (Some(theirs), Some(_)) if theirs != 0 => Holder::Other,
        _ => Holder::Unknown,
    }
}

#[cfg(not(any(target_os = "macos", target_os = "linux", windows)))]
async fn listener(_port: u16) -> Holder {
    Holder::Unknown
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn linux_names_the_account_behind_the_port() {
        let table = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n\
            0: 0100007F:BB09 0100007F:C001 01 00000000:00000000 00:00000000 00000000  1002        0 1 1\n\
            1: 0100007F:BB09 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1001        0 2 1\n\
            2: 0100007F:0277 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 3 1\n";
        assert_eq!(from_proc_net(table, 47881, 1001), Holder::Own);
        assert_eq!(from_proc_net(table, 47881, 1002), Holder::Other);
        assert_eq!(from_proc_net(table, 631, 1001), Holder::Unknown);
        assert_eq!(from_proc_net(table, 5000, 1001), Holder::Unknown);
    }

    #[test]
    fn windows_tells_two_signed_in_people_apart() {
        let connections = "\r\nAktive Verbindungen\r\n\r\n  Proto  Lokale Adresse         Remoteadresse          Status           PID\r\n\
            \x20 TCP    127.0.0.1:52000        127.0.0.1:47881        HERGESTELLT     77\r\n\
            \x20 TCP    127.0.0.1:47881        127.0.0.1:52000        HERGESTELLT     812\r\n\
            \x20 TCP    127.0.0.1:47881        0.0.0.0:0              ABHÖREN         812\r\n";
        let programs = |session: u32| format!("\"System Idle Process\",\"0\",\"Services\",\"0\",\"8 K\"\r\n\
            \"python.exe\",\"812\",\"Console\",\"{session}\",\"145,112 K\"\r\n\"neyvia.exe\",\"77\",\"Console\",\"2\",\"90,000 K\"\r\n");
        assert_eq!(from_windows(connections, &programs(2), 47881, 77), Holder::Own);
        assert_eq!(from_windows(connections, &programs(1), 47881, 77), Holder::Other);
        // A Windows service, a port nobody lists or an unreadable answer never locks the person out.
        assert_eq!(from_windows(connections, &programs(0), 47881, 77), Holder::Unknown);
        assert_eq!(from_windows(connections, &programs(1), 47882, 77), Holder::Unknown);
        assert_eq!(from_windows("", "", 47881, 77), Holder::Unknown);
    }

    #[cfg(target_os = "macos")]
    #[tokio::test]
    async fn this_programs_own_listener_is_recognised() {
        for address in ["127.0.0.1:0", "0.0.0.0:0"] {
            let held = std::net::TcpListener::bind(address).unwrap();
            let port = held.local_addr().unwrap().port();
            // On a very busy computer the look can take longer than the wait allows; that answer is Unknown.
            let mut seen = Holder::Unknown;
            for _ in 0..4 {
                seen = listener(port).await;
                if seen != Holder::Unknown { break; }
            }
            assert_eq!(seen, Holder::Own);
        }
    }

    #[cfg(target_os = "macos")]
    #[tokio::test]
    async fn a_mac_port_this_account_does_not_hold_is_somebody_elses() {
        let held = std::net::TcpListener::bind("[::1]:0").unwrap();
        let elsewhere = held.local_addr().unwrap().port();
        let connected = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let client = std::net::TcpStream::connect(connected.local_addr().unwrap()).unwrap();
        // Neither a listener on another address nor a connection counts as answering on the port.
        assert_eq!(listener(elsewhere).await, Holder::Other);
        assert_eq!(listener(client.local_addr().unwrap().port()).await, Holder::Other);
    }
}
