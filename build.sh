#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

case "${1:-}" in
  '') prepare_only=false ;;
  --prepare) prepare_only=true ;;
  *) printf 'Usage: %s [--prepare]\n' "$0" >&2; exit 2 ;;
esac

required=(git curl tar sha256sum python3 flock cmp)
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

mkdir -p dist
exec 9>dist/.build.lock
flock -n 9 || { echo "Another Codex build is running" >&2; exit 1; }

codex_version=${CODEX_XRAY_VERSION:-0.172.0}
if [[ ! $codex_version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "Invalid Codex version: $codex_version" >&2
  exit 1
fi
codex_tag="rust-v$codex_version"
upstream="upstream-$codex_tag"
if [[ ! -d "$upstream/.git" ]]; then
  git clone --no-hardlinks --depth=1 --branch "$codex_tag" -- \
    "${CODEX_XRAY_UPSTREAM:-https://github.com/openai/codex.git}" "$upstream"
fi

if [[ $(git -C "$upstream" rev-parse HEAD) != $(git -C "$upstream" rev-parse "$codex_tag^{commit}") ]]; then
  printf 'Expected %s in %s\n' "$codex_tag" "$upstream" >&2
  exit 1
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

python3 prepare.py "$upstream"
if "$prepare_only"; then
  exit
fi

case "$(uname -m)" in
  x86_64 | aarch64) host_target="$(uname -m)-unknown-linux-musl" ;;
  *) printf 'No upstream Code Mode host for %s\n' "$(uname -m)" >&2; exit 1 ;;
esac
host_name=codex-code-mode-host
host_release="$codex_version-$host_target"
installed_package="${CODEX_HOME:-$HOME/.codex}/packages/standalone/releases/$host_release"
host_binary="deps/$host_name-$host_release"
if [[ -x "$installed_package/bin/$host_name" ]]; then
  host_binary="$installed_package/bin/$host_name"
elif [[ ! -x "$host_binary" ]]; then
  # Verify the official package before extracting the unmodified host.
  (
    stage=$(mktemp -d deps/.host.XXXXXXXX)
    trap 'rm -rf -- "$stage"' EXIT
    release_url="https://github.com/openai/codex/releases/download/$codex_tag"
    archive="codex-package-$host_target.tar.gz"
    printf 'Downloading the official Code Mode host for %s\n' "$host_release"
    curl -fLsS --retry 2 -o "$stage/SHA256SUMS" "$release_url/codex-package_SHA256SUMS"
    awk -v archive="$archive" '$2 == archive { print }' "$stage/SHA256SUMS" > "$stage/archive.sha256"
    curl -fLsS --retry 2 -o "$stage/$archive" "$release_url/$archive"
    (
      cd "$stage"
      sha256sum --check --status archive.sha256
      tar -xzf "$archive" --no-anchored "bin/$host_name"
      chmod 755 "bin/$host_name"
    )
    mv -- "$stage/bin/$host_name" "$host_binary"
  )
fi
"$host_binary" --help >/dev/null

# Go's default comma only falls back on HTTP 404/410. An interrupted zip
# download should also get a chance to fetch the same version from its VCS.
if [[ $(go env GOPROXY) == 'https://proxy.golang.org,direct' ]]; then
  export GOPROXY='https://proxy.golang.org|direct'
fi

project_dir=$PWD
(
  cd "$upstream/codex-rs"
  printf 'Building %s with %s\n' "$codex_tag" "$("${RUSTC:-rustc}" --version)"
  ulimit -S -c 0
  export CARGO_TARGET_DIR="$project_dir/dist/target"
  export RUST_MIN_STACK="${RUST_MIN_STACK:-33554432}"
  export GOCACHE="${GOCACHE:-$project_dir/dist/go-cache}"
  build=(cargo build --release --package codex-cli --bin codex)

  # Cargo can reuse completed crates after an intermittent compiler crash.
  mkdir -p "$project_dir/dist"
  last_failed_crate=""
  failures=0
  for attempt in {1..10}; do
    build_log=$(mktemp "$project_dir/dist/build-$codex_version.XXXXXXXX.log")
    printf 'Cargo log: %s\n' "$build_log"
    if "${build[@]}" 2>&1 | tee "$build_log"; then
      rm -f -- "$build_log"
      break
    else
      cargo_status=${PIPESTATUS[0]}
    fi
    crash_pattern='rustc interrupted by SIG(SEGV|ABRT|ILL)|\(signal: (11|6|4), SIG|double free or corruption|ld terminated with signal (11|6|4) '
    crash_pattern+='|bad reloc symbol index|the compiler unexpectedly panicked|free[(][)]: invalid next size'
    if [[ $cargo_status != 139 && $cargo_status != 134 && $cargo_status != 132 ]] &&
       ! grep -Eq "$crash_pattern" "$build_log"; then
      exit 1
    fi
    failed_crate=$(grep -m1 '^error: could not compile ' "$build_log" || true)
    if [[ $failed_crate != "$last_failed_crate" ]]; then
      last_failed_crate=$failed_crate
      failures=0
    fi
    failures=$((failures + 1))
    if (( failures >= 3 || attempt == 10 )); then
      exit 1
    fi
    printf 'Compiler or linker crashed. Retrying with the Cargo cache (attempt %s).\n' "$((attempt + 1))" >&2
  done
)
binary=dist/target/release/codex
"$binary" --version | grep -Fx "codex-cli $codex_version"
"$binary" --help | grep -- '--xray-config' >/dev/null
if cmp -s "$binary" dist/current/codex && cmp -s "$host_binary" "dist/current/$host_name" &&
   [[ -x dist/current/codex && -x dist/current/$host_name ]]; then
  printf 'Already built %s/dist/current/codex (version %s)\n' "$project_dir" "$codex_version"
  exit 0
fi

# Publish a complete pair in a single rename. Running sessions keep their host.
mkdir -p dist/releases
stage=$(mktemp -d dist/releases/"$codex_version".XXXXXXXX)
chmod 755 "$stage"
install -m 755 "$host_binary" "$stage/$host_name"
install -m 755 "$binary" "$stage/codex"
"$stage/$host_name" --help >/dev/null
"$stage/codex" --version | grep -Fx "codex-cli $codex_version"
if [[ $codex_version == 0.172.0 ]]; then
  # Preserve the original paths for callers of the pinned build.
  ln -f "$stage/$host_name" "dist/$host_name.new"
  mv -Tf "dist/$host_name.new" "dist/$host_name"
  ln -f "$stage/codex" "dist/codex-$codex_version.new"
  mv -Tf "dist/codex-$codex_version.new" "dist/codex-$codex_version"
fi
ln -s "releases/${stage##*/}" "$stage/current"
mv -Tf "$stage/current" dist/current
printf 'Built %s/dist/current/codex (version %s)\n' "$project_dir" "$codex_version"
