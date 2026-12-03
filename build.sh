#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

case "${1:-}" in
  '') prepare_only=false ;;
  --prepare) prepare_only=true ;;
  *) printf 'Usage: %s [--prepare]\n' "$0" >&2; exit 2 ;;
esac

required=(git curl tar sha256sum python3)
if ! "$prepare_only"; then
  required+=(cargo rustc go cc)
fi
missing=()
for tool in "${required[@]}"; do
  command -v "$tool" >/dev/null || missing+=("$tool")
done
if ((${#missing[@]})); then
  printf 'Missing build tools: %s\n' "${missing[*]}" >&2
  exit 1
fi

if [[ ! -d upstream/.git ]]; then
  git clone --no-hardlinks --depth=1 -- \
    "${CODEX_XRAY_UPSTREAM:-https://github.com/openai/codex.git}" upstream
fi

reqwest_version=0.12.28
reqwest_dir="deps/reqwest-$reqwest_version"
if [[ ! -d "$reqwest_dir" ]]; then
  mkdir -p deps
  download=$(mktemp -d deps/.download.XXXXXXXX)
  trap 'rm -r -- "$download"' EXIT
  curl -fLsS --retry 2 -o "$download/reqwest.crate" \
    "https://static.crates.io/crates/reqwest/reqwest-$reqwest_version.crate"
  printf '%s  %s\n' \
    eddd3ca559203180a307f12d114c268abf583f59b03cb906fd0b3ff8646c1147 \
    "$download/reqwest.crate" | sha256sum --check --status
  tar -xzf "$download/reqwest.crate" -C "$download"
  mv -- "$download/reqwest-$reqwest_version" "$reqwest_dir"
fi

python3 prepare.py
if "$prepare_only"; then
  exit
fi

# Go's default comma only falls back on HTTP 404/410. An interrupted zip
# download should also get a chance to fetch the same version from its VCS.
if [[ $(go env GOPROXY) == 'https://proxy.golang.org,direct' ]]; then
  export GOPROXY='https://proxy.golang.org|direct'
fi

project_dir=$PWD
(
  cd upstream/codex-rs
  export CARGO_TARGET_DIR="$project_dir/dist/target"
  export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-1}"
  export GOMAXPROCS="${GOMAXPROCS:-2}"
  # LLVM 23.1.5 also crashed while generating native code from ThinLTO bitcode.
  export CARGO_PROFILE_RELEASE_LTO="${CARGO_PROFILE_RELEASE_LTO:-off}"
  export CARGO_PROFILE_RELEASE_OPT_LEVEL="${CARGO_PROFILE_RELEASE_OPT_LEVEL:-0}"
  export CARGO_PROFILE_RELEASE_DEBUG="${CARGO_PROFILE_RELEASE_DEBUG:-0}"
  # Keep the compiler workarounds scoped to the crates that triggered LLVM crashes.
  cargo --config 'profile.release.package.codex-app-server-protocol.codegen-units=1' \
    --config 'profile.release.package.codex-core.opt-level=0' \
    --config 'profile.release.package.codex-core.debug=0' \
    --config 'profile.release.package.codex-core.codegen-units=1' \
    --config 'profile.release.package.codex-app-server.opt-level=0' \
    --config 'profile.release.package.codex-app-server.debug=0' \
    --config 'profile.release.package.codex-app-server.codegen-units=1' \
    --config 'profile.release.package.codex-tui.opt-level=0' \
    --config 'profile.release.package.codex-tui.debug=0' \
    --config 'profile.release.package.codex-tui.codegen-units=1' \
    build --release --package codex-cli --bin codex
)
install -m 755 dist/target/release/codex dist/codex
dist/codex --help | grep -- '--xray-config' >/dev/null
printf 'Built %s/dist/codex\n' "$project_dir"
