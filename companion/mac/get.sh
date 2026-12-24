#!/usr/bin/env bash
# Install or update Afterimage on a Mac:
#   curl -fsSL https://raw.githubusercontent.com/abhi-manyu-k/afterimage-semantic/main/companion/mac/get.sh | bash
# It downloads this repository, runs companion/mac/install_mac.command from it, and clears up after itself.
# Your writing lives elsewhere (~/Library/Application Support/Afterimage Companion) and is never touched.
set -euo pipefail

# Everything is inside a function, so a download that stops half-way runs nothing.
main() {
  local source="${AFTERIMAGE_SOURCE:-https://codeload.github.com/abhi-manyu-k/afterimage-semantic/tar.gz/refs/heads/main}"
  if [[ "$(uname -s)" != "Darwin" && -z "${AFTERIMAGE_SOURCE:-}" ]]; then
    echo "Afterimage is a Mac app, and this isn't a Mac." >&2
    exit 1
  fi
  work="$(mktemp -d)"
  trap 'rm -rf "$work"' EXIT
  echo "Downloading Afterimage..."
  curl -fsSL "$source" | tar -xz -C "$work" --strip-components 1
  bash "$work/companion/mac/install_mac.command" --non-interactive "$@"
}
main "$@"
