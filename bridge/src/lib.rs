use std::ffi::{CStr, CString, c_char, c_int, c_ushort, c_void};
use std::io;
use std::net::IpAddr;
use std::os::fd::IntoRawFd;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};

use tokio::io::AsyncReadExt;
use tokio::net::UnixStream;

static ACTIVE: AtomicBool = AtomicBool::new(false);

unsafe extern "C" {
    fn codex_xray_start(path: *mut c_char) -> *mut c_char;
    fn codex_xray_connect(fd: c_int, host: *mut c_char, port: c_ushort) -> *mut c_char;
    fn free(ptr: *mut c_void);
}

pub fn start(path: &Path) -> io::Result<()> {
    let path = CString::new(path.as_os_str().as_bytes())?;
    // Go copies the null-terminated path and returns an owned diagnostic, if any.
    check(unsafe { codex_xray_start(path.as_ptr().cast_mut()) })?;
    ACTIVE.store(true, Ordering::Release);
    Ok(())
}

pub fn active() -> bool {
    ACTIVE.load(Ordering::Acquire)
}

pub fn loopback_ip(host: &str) -> bool {
    bare_host(host)
        .parse::<IpAddr>()
        .is_ok_and(|ip| ip.is_loopback())
}

pub async fn connect(host: &str, port: u16) -> io::Result<UnixStream> {
    let host = CString::new(bare_host(host))?;
    let (mut stream, peer) = UnixStream::pair()?;
    let fd = peer.into_std()?.into_raw_fd();
    // The socket pair is close-on-exec. Go takes ownership of the peer descriptor.
    check(unsafe { codex_xray_connect(fd, host.as_ptr().cast_mut(), port) })?;
    match stream.read_u8().await {
        Ok(0) => Ok(stream),
        Ok(_) => Err(io::Error::other("Xray rejected the destination")),
        Err(error) => Err(io::Error::new(
            error.kind(),
            format!("Xray connection failed: {error}"),
        )),
    }
}

fn bare_host(host: &str) -> &str {
    host.strip_prefix('[')
        .and_then(|host| host.strip_suffix(']'))
        .unwrap_or(host)
}

fn check(error: *mut c_char) -> io::Result<()> {
    if error.is_null() {
        return Ok(());
    }
    // Go allocated the string with C.CString. Copy it before freeing with C free.
    let message = unsafe { CStr::from_ptr(error) }
        .to_string_lossy()
        .into_owned();
    unsafe { free(error.cast()) };
    Err(io::Error::other(message))
}
