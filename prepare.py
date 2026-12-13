#!/usr/bin/env python3
"""Apply the Codex and reqwest changes to this project's upstream checkouts."""

import re
import sys
from pathlib import Path


def replace(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"expected one occurrence of {before.splitlines()[0]!r}")
    return source.replace(before, after, 1)


def patch_cli(source):
    source = replace(
        source,
        "struct MultitoolCli {\n",
        '''struct MultitoolCli {
    /// Route supported Codex requests through an embedded Xray client.
    #[arg(long, value_name = "FILE")]
    xray_config: Option<PathBuf>,
''',
    )
    source = replace(
        source,
        "    let MultitoolCli {\n        config_overrides: mut root_config_overrides,\n",
        "    let MultitoolCli {\n        xray_config,\n        config_overrides: mut root_config_overrides,\n",
    )
    source = replace(
        source,
        "    // Retain the launch target through TUI exit",
        '''    if let Some(path) = xray_config {
        let exec_remote = matches!(
            &subcommand,
            Some(Subcommand::Exec(args))
                if args.remote.is_some() || args.remote_auth_token_env.is_some()
        );
        anyhow::ensure!(
            remote.remote.is_none() && remote.remote_auth_token_env.is_none() && !exec_remote,
            "--xray-config requires a local Codex session"
        );
        anyhow::ensure!(
            matches!(
                &subcommand,
                None | Some(Subcommand::Exec(_) | Subcommand::Review(_) | Subcommand::Login(_))
            ),
            "--xray-config currently supports interactive Codex, exec, review, and login"
        );
        interactive.no_daemon = true;
        codex_xray_bridge::start(&path)?;
    }
    // Retain the launch target through TUI exit''',
    )

    # Ignore the new field in the existing CLI argument tests.
    def complete_pattern(match):
        fields = match["fields"]
        if "xray_config," in fields or re.search(r"^\s*\.\.\s*$", fields, re.M):
            return match[0]
        return f'{match["opening"]}{fields}{match["indent"]}    ..\n{match["closing"]}'

    return re.sub(
        r"(?P<opening>let MultitoolCli \{\n)(?P<fields>[^{}]*?)"
        r"(?P<closing>^(?P<indent>[ \t]*)\} =)",
        complete_pattern,
        source,
        flags=re.M,
    )


def patch_core_mcp_future(source):
    # Keep rustc's coroutine drop glue in the crate that defines the coroutine.
    method = source.index("    pub async fn read_mcp_resource_for_call(\n")
    end = source.index("\n    pub async fn start_mcp_event_stream(", method)
    original = source[method:end]
    signature, body = original.split(" {\n", 1)
    if not body.endswith("    }\n"):
        raise ValueError("unexpected read_mcp_resource_for_call body")
    signature = (
        signature.replace("pub async fn", "pub fn")
        .replace("read_mcp_resource_for_call(", "read_mcp_resource_for_call<'a>(")
        .replace("&self", "&'a self")
        .replace("call_id: &str", "call_id: &'a str")
        .replace("-> anyhow::Result<serde_json::Value>", "-> futures::future::BoxFuture<'a, anyhow::Result<serde_json::Value>>")
    )
    indented = "".join("    " + line if line.strip() else line for line in body[:-6].splitlines(keepends=True))
    patched = signature + " {\n        Box::pin(async move {\n" + indented + "        })\n    }\n"
    return source[:method] + patched + source[end:]


def patch_tui_alternate_screen(source):
    source = replace(source, "use super::DisableAlternateScroll;\n", "")
    return source.replace("writer, DisableAlternateScroll", "writer, super::DisableAlternateScroll")


def patch_websocket(source):
    return replace(
        source,
        "    let disable_nagle = tcp_nodelay == TcpNodelay::Enabled;\n",
        '''    if codex_xray_bridge::active() && !loopback_direct {
        let host = websocket_host(&request)?;
        let port = websocket_port(&request)?;
        let stream: Box<dyn AsyncIo> = if codex_xray_bridge::loopback_ip(host) {
            Box::new(connect_loopback_tcp(host_port(host, port), tcp_nodelay)
                .await.map_err(WebSocketError::Io)?)
        } else {
            Box::new(codex_xray_bridge::connect(host, port).await.map_err(WebSocketError::Io)?)
        };
        let (stream, response) = client_async_tls_with_config(
            request, stream, Some(config), tls_config.map(Connector::Rustls),
        ).await?;
        return Ok((ConnectionInner::Right(stream), response));
    }
    let disable_nagle = tcp_nodelay == TcpNodelay::Enabled;
''',
    )


def patch_reqwest_client(source):
    source = replace(
        source,
        "        let config = self.config;\n",
        '''        let config = self.config;
        #[cfg(target_os = "linux")]
        let config = {
            let mut config = config;
            if codex_xray_bridge::active() && config.unix_socket.is_none() {
                config.proxies.clear();
                config.auto_sys_proxy = false;
            }
            config
        };
''',
    )
    return replace(
        source,
        "                 http_version_pref: &HttpVersionPref| {\n",
        '''                 http_version_pref: &HttpVersionPref| {
                    #[cfg(target_os = "linux")]
                    if codex_xray_bridge::active() {
                        if let HttpVersionPref::Http3 = http_version_pref {
                            return Err(error::builder("HTTP/3 is unavailable through Xray FFI"));
                        }
                        return Ok(None);
                    }
''',
    )


def patch_reqwest_connector(source):
    local_service = re.compile(
        r"(        #\[cfg\(unix\)\]\n        let svc = \{\n)"
        r"            let path = self\n.*?        \};\n",
        re.S,
    )
    if len(local_service.findall(source)) != 1:
        raise ValueError("reqwest Unix transport has changed")
    prefix = local_service.search(source)[1]
    source = local_service.sub(
        lambda _: prefix
        + '''            let path = self.unix_socket.clone();
            tower::service_fn(move |uri: Uri| {
                let path = path.clone();
                async move {
                    if let Some(path) = path {
                        return tokio::net::UnixStream::connect(path).await.map(TokioIo::new);
                    }

                    #[cfg(target_os = "linux")]
                    {
                        let host = uri.host().ok_or_else(|| {
                            io::Error::new(io::ErrorKind::InvalidInput, "Xray requires a host")
                        })?;
                        let port = uri.port_u16().unwrap_or_else(|| {
                            if uri.scheme() == Some(&Scheme::HTTPS) { 443 } else { 80 }
                        });
                        codex_xray_bridge::connect(host, port).await.map(TokioIo::new)
                    }
                    #[cfg(not(target_os = "linux"))]
                    {
                        let _ = uri;
                        Err(io::Error::new(io::ErrorKind::Unsupported, "missing Unix socket"))
                    }
                }
            })
        };
''',
        source,
        count=1,
    )
    return replace(
        source,
        "        for prox in self.proxies.iter() {\n",
        '''        #[cfg(target_os = "linux")]
        if codex_xray_bridge::active()
            && !dst.host().is_some_and(codex_xray_bridge::loopback_ip)
        {
            return Box::pin(with_timeout(self.clone().connect_local_transport(dst), timeout));
        }
        for prox in self.proxies.iter() {
''',
    )


def apply(project, upstream="upstream"):
    codex = project / upstream / "codex-rs"
    reqwest = project / "deps" / "reqwest-0.12.28"

    def workspace(source):
        source = replace(
            source,
            "[workspace.dependencies]\n",
            '[workspace.dependencies]\ncodex-xray-bridge = { path = "../../bridge" }\n',
        )
        source = replace(source, 'reqwest = { version = "0.12",', 'reqwest = { version = "=0.12.28",')
        return replace(
            source,
            "[patch.crates-io]\n",
            '[patch.crates-io]\nreqwest_xray = { package = "reqwest", path = "../../deps/reqwest-0.12.28" }\n',
        )

    def workspace_dependency(source):
        return replace(
            source, "[dependencies]\n", "[dependencies]\ncodex-xray-bridge = { workspace = true }\n"
        )

    def reqwest_dependency(source):
        return source.rstrip() + '''
[target.'cfg(target_os = "linux")'.dependencies.codex-xray-bridge]
path = "../../bridge"
'''

    changes = {
        codex / "Cargo.toml": (workspace, "reqwest_xray = "),
        codex / "cli/Cargo.toml": (workspace_dependency, "codex-xray-bridge = "),
        codex / "cli/src/main.rs": (patch_cli, "codex_xray_bridge::start("),
        codex / "core/src/codex_thread.rs": (patch_core_mcp_future, "fn read_mcp_resource_for_call<'a>("),
        codex / "tui/src/tui/alternate_screen.rs": (patch_tui_alternate_screen, "writer, super::DisableAlternateScroll"),
        codex / "websocket-client/Cargo.toml": (workspace_dependency, "codex-xray-bridge = "),
        codex / "websocket-client/src/dialer.rs": (patch_websocket, "codex_xray_bridge::connect("),
        reqwest / "Cargo.toml": (reqwest_dependency, "dependencies.codex-xray-bridge]"),
        reqwest / "src/async_impl/client.rs": (patch_reqwest_client, "codex_xray_bridge::active()"),
        reqwest / "src/connect.rs": (patch_reqwest_connector, "codex_xray_bridge::loopback_ip"),
    }
    outputs = {}
    for path, (transform, marker) in changes.items():
        try:
            source = path.read_text()
            result = source if marker in source else transform(source)
            # Also migrate checkouts prepared before the update override existed.
            if transform is patch_cli and "check_for_update_on_startup=false" not in result:
                anchor = "    // Retain the launch target through TUI exit"
                result = replace(
                    result, anchor,
                    '    root_config_overrides.raw_overrides.push("check_for_update_on_startup=false".to_string());\n'
                    + anchor,
                )
            if result != source:
                outputs[path] = result
        except (OSError, ValueError) as error:
            raise ValueError(f"{path}: {error}") from error
    for path, result in outputs.items():
        path.write_text(result)


if __name__ == "__main__":
    try:
        apply(Path(__file__).resolve().parent, *sys.argv[1:])
    except ValueError as error:
        sys.exit(str(error))
