import tempfile
import tomllib
import unittest
from pathlib import Path

from prepare import apply


FIXTURES = {
    "upstream/codex-rs/Cargo.toml": '''
[workspace.dependencies]
reqwest = { version = "0.12", features = ["cookies"] }
[patch.crates-io]
''',
    "upstream/codex-rs/cli/Cargo.toml": "[dependencies]\n",
    "upstream/codex-rs/cli/src/main.rs": '''struct MultitoolCli {
    subcommand: Option<Subcommand>,
}

fn run() {
    let MultitoolCli {
        config_overrides: mut root_config_overrides,
        feature_toggles: _,
        subcommand,
    } = cli;
    // Retain the launch target through TUI exit
}

fn test() {
    let MultitoolCli {
        subcommand,
    } = cli;
}
''',
    "upstream/codex-rs/websocket-client/Cargo.toml": "[dependencies]\n",
    "upstream/codex-rs/tui/src/tui/alternate_screen.rs": (
        "use super::DisableAlternateScroll;\nexecute!(writer, DisableAlternateScroll);\n"
    ),
    "upstream/codex-rs/core/src/codex_thread.rs": """impl Thread {
    pub async fn read_mcp_resource_for_call(
        &self,
        call_id: &str,
        params: ReadResourceRequestParams,
    ) -> anyhow::Result<serde_json::Value> {
        self.read(call_id, params).await
    }

    pub async fn start_mcp_event_stream() {}
}
""",
    "upstream/codex-rs/websocket-client/src/dialer.rs": '''
    let disable_nagle = tcp_nodelay == TcpNodelay::Enabled;
''',
    "deps/reqwest-0.12.28/Cargo.toml": '[package]\nname = "reqwest"\nversion = "0.12.28"\n',
    "deps/reqwest-0.12.28/src/async_impl/client.rs": '''
        let config = self.config;
                 http_version_pref: &HttpVersionPref| {
''',
    "deps/reqwest-0.12.28/src/connect.rs": '''
        #[cfg(unix)]
        let svc = {
            let path = self
                .unix_socket.clone();
        };
        for prox in self.proxies.iter() {
''',
}


class PrepareTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.project = Path(temp)
        for relative_path, content in FIXTURES.items():
            path = self.project / relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)

    def test_applies_changes_once(self):
        apply(self.project)
        patched = {path: (self.project / path).read_text() for path in FIXTURES}
        apply(self.project)
        for source, content in patched.items():
            self.assertEqual((self.project / source).read_text(), content)
            if source.endswith(".toml"):
                tomllib.loads(content)

        cli = patched["upstream/codex-rs/cli/src/main.rs"]
        self.assertEqual(cli.count("check_for_update_on_startup=false"), 1)
        self.assertIn("xray_config: Option<PathBuf>", cli)
        self.assertIn("config_overrides: mut root_config_overrides", cli)
        self.assertIn("subcommand,\n        ..\n", cli)
        connector = patched["deps/reqwest-0.12.28/src/connect.rs"]
        self.assertLess(connector.index("codex_xray_bridge::active"), connector.index("for prox"))

    def test_source_mismatch_is_detected_before_writing(self):
        connector = "deps/reqwest-0.12.28/src/connect.rs"
        (self.project / connector).write_text("")
        with self.assertRaisesRegex(ValueError, "reqwest Unix transport has changed"):
            apply(self.project)
        for source, content in FIXTURES.items():
            if source != connector:
                self.assertEqual((self.project / source).read_text(), content)


if __name__ == "__main__":
    unittest.main()
