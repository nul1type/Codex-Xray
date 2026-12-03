use std::env;
use std::io;
use std::path::PathBuf;
use std::process::Command;

fn main() -> io::Result<()> {
    println!("cargo:rerun-if-changed=go");
    println!("cargo:rerun-if-env-changed=CC");
    println!("cargo:rerun-if-env-changed=GOPROXY");
    println!("cargo:rerun-if-env-changed=GOTOOLCHAIN");

    let target = env::var("TARGET").map_err(io::Error::other)?;
    let host = env::var("HOST").map_err(io::Error::other)?;
    if target != host || !target.contains("-linux-gnu") {
        return Err(io::Error::other(
            "Xray FFI requires a native Linux GNU build",
        ));
    }

    let out_dir = PathBuf::from(
        env::var_os("OUT_DIR").ok_or_else(|| io::Error::other("Cargo did not supply OUT_DIR"))?,
    );
    // Keep go.sum and dependency resolution output in Cargo's build directory.
    let module = out_dir.join("go");
    std::fs::create_dir_all(&module)?;
    for file in ["go.mod", "main.go"] {
        std::fs::copy(PathBuf::from("go").join(file), module.join(file))?;
    }

    let status = Command::new("go")
        .current_dir(module)
        .env("CGO_ENABLED", "1")
        .env("GOWORK", "off")
        .args([
            "build",
            "-buildvcs=false",
            "-mod=mod",
            "-trimpath",
            "-buildmode=c-archive",
            "-o",
        ])
        .arg(out_dir.join("libcodex_xray.a"))
        .arg(".")
        .status()?;
    if !status.success() {
        return Err(io::Error::other(format!(
            "Xray Go archive build failed: {status}"
        )));
    }

    println!("cargo:rustc-link-search=native={}", out_dir.display());
    println!("cargo:rustc-link-lib=static=codex_xray");
    for lib in ["pthread", "dl", "m", "resolv"] {
        println!("cargo:rustc-link-lib={lib}");
    }
    Ok(())
}
