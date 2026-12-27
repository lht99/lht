#!/usr/bin/env bash
# Cài client chạy trực tiếp trên Linux, không cần Docker.
main() {
    set -euo pipefail
    umask 077
    local APP=${LHT_HOME:-/opt/lht-client} NAME UNIT
    APP=${APP%/}; NAME=$(basename "$APP"); UNIT=/etc/systemd/system/$NAME.service
    die() { echo "LỖI: $*" >&2; exit 1; }
    [ "$(id -u)" = 0 ] || die "hãy chạy bằng sudo"
    command -v systemctl >/dev/null || die "máy này không có systemd"
    [[ $APP =~ ^/[A-Za-z0-9/_-]+$ ]] || die "tên thư mục không hợp lệ: $APP"
    [ ! -d "$APP/wgpunch" ] || die "đã cài trong $APP"
    [ ! -e "$APP" ] && [ ! -e "$UNIT" ] || die "TRÙNG TÊN: $APP hoặc $UNIT đã có và không phải của LHTunnel. Chạy lại lệnh, thay 'sudo bash' bằng: sudo LHT_HOME=${APP}2 bash"
    [ ! -e /sys/class/net/lht ] || die "máy này đang có interface lht"
    if ! command -v wg >/dev/null || ! command -v python3 >/dev/null; then
        command -v apt-get >/dev/null || die "hãy cài wireguard-tools và python3 rồi chạy lại"
        apt-get update -q </dev/null && apt-get install -y -q wireguard-tools python3 </dev/null
    fi
    TEMP=$(mktemp -d); trap 'rm -rf "$TEMP"' EXIT
    curl -4fsSL "@URL@/punch/-/i/@CODE@/lht-docker-client.tar.gz" | tar -xzf - -C "$TEMP"
    mv "$TEMP/lht" "$APP"
    mkdir -p "$APP/state"
    sed "s#/opt/lht-client#$APP#g" "$APP/deploy/lht-client.service" > "$UNIT"; chmod 644 "$UNIT"
    systemctl daemon-reload
    systemctl enable --now "$NAME"
    echo "Đã cài xong. Đang chờ kết nối..."
    for _ in $(seq 40); do
        if wg show lht latest-handshakes 2>/dev/null | grep -qE '[[:space:]][1-9][0-9]*$'; then echo "ĐÃ KẾT NỐI."; return; fi
        sleep 1
    done
    echo "Chưa kết nối được; chương trình vẫn tự thử lại. Xem log: journalctl -u $NAME"
}
main
