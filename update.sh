#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

case "${1:-}" in
  '' | --prepare | --check) ;;
  *) printf 'Usage: %s [--check | --prepare]\n' "$0" >&2; exit 2 ;;
esac

upstream=${CODEX_XRAY_UPSTREAM:-https://github.com/openai/codex.git}
# Only exact stable Rust CLI tags qualify. Ignore alpha/beta/rc and SDK tags.
version=$(
  git ls-remote --tags --refs -- "$upstream" 'rust-v*' |
    sed -nE 's|^.*[[:space:]]refs/tags/rust-v([0-9]+\.[0-9]+\.[0-9]+)$|\1|p' |
    LC_ALL=C sort -V | tail -n 1
)
if [[ -z "$version" ]]; then
  echo 'No stable Codex CLI tag found' >&2
  exit 1
fi
printf 'Latest stable Codex CLI tag: rust-v%s\n' "$version"
if [[ ${1:-} == --check ]]; then
  exit 0
fi
export CODEX_XRAY_VERSION="$version"
exec ./build.sh "$@"
