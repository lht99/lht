#!/usr/bin/env bash
# Tải gói Docker (@MODE@) rồi cài.
main() {
    set -euo pipefail
    [ "$(id -u)" = 0 ] || { echo "LỖI: hãy chạy bằng sudo" >&2; exit 1; }
    TEMP=$(mktemp -d); trap 'rm -rf "$TEMP"' EXIT
    curl -4fsSL "@URL@/punch/-/i/@CODE@/lht-docker-@MODE@.tar.gz" | tar -xzf - -C "$TEMP"
    bash "$TEMP/lht/docker.sh" </dev/null
}
main
