#!/usr/bin/env bash
# Chạy bằng Docker. WG_MODE trong .env: gateway (mặc định) hoặc client.
#   Gateway:  sudo bash docker.sh punch.example.com
#   Portainer: sudo bash docker.sh --portainer punch.example.com   (chỉ chuẩn bị, rồi dán compose được in ra)
#   Client:   dùng gói hoặc lệnh do trang quản trị của gateway xuất ra
set -euo pipefail
umask 077
die() { echo "LỖI: $*" >&2; exit 1; }
say() { echo "==> $*"; }
[ "$(id -u)" = 0 ] || die "hãy chạy bằng sudo"
command -v docker >/dev/null || die "máy này chưa có Docker"
PORTAINER=${LHT_PORTAINER:-}
if [ "${1:-}" = --portainer ]; then PORTAINER=1; shift; fi
if [ -n "$PORTAINER" ]; then COMPOSE=; elif docker compose version >/dev/null 2>&1; then COMPOSE="docker compose"; elif command -v docker-compose >/dev/null; then COMPOSE=docker-compose; else die "máy này chưa có Docker Compose"; fi

HERE=$(cd "$(dirname "$0")" && pwd)
HOME_DIR=${LHT_HOME:-/opt/lht}
HOME_DIR=${HOME_DIR%/}

# Thư mục hoặc container cùng tên nhưng của chương trình khác: không ghi đè, xin thêm ký tự.
taken() {
    local owner
    if [ -e "$1" ] && [ -n "$(ls -A "$1" 2>/dev/null)" ] && ! { [ -f "$1/docker.sh" ] && [ -d "$1/wgpunch" ]; }; then echo "thư mục $1"; return; fi
    if owner=$(docker container inspect -f '{{ .Config.Image }} {{ index .Config.Labels "org.opencontainers.image.title" }}' "$(basename "$1")" 2>/dev/null) \
        && [[ $owner != "$(basename "$1"):latest "* && $owner != *" LHTunnel" ]]; then
        echo "container $(basename "$1")"
    fi
}
while WHAT=$(taken "$HOME_DIR"); [ -n "$WHAT" ]; do
    echo "TRÙNG TÊN: $WHAT đã có và không phải của LHTunnel." >&2
    [ -t 0 ] || die "hãy chạy lại với tên khác, ví dụ: sudo LHT_HOME=${HOME_DIR}2 bash ..."
    read -rp "Thêm ký tự vào sau tên (ví dụ 2): " MORE
    [[ $MORE =~ ^[a-z0-9_-]{1,20}$ ]] && HOME_DIR=$HOME_DIR$MORE || echo "Chỉ dùng chữ thường, số, - và _" >&2
done
NAME=$(basename "$HOME_DIR")
[[ $HOME_DIR =~ ^/ && $NAME =~ ^[a-z0-9][a-z0-9_-]*$ ]] || die "tên thư mục chỉ gồm chữ thường, số, - và _: $HOME_DIR"
DOMAIN=${1:-}; DOMAIN=${DOMAIN#https://}; DOMAIN=${DOMAIN%/}
if [ -n "$DOMAIN" ]; then
    [[ $DOMAIN =~ ^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$ ]] || die "tên miền không hợp lệ: $DOMAIN"
    ENV=$(printf 'WG_MODE=gateway\nDOMAIN=%s' "$DOMAIN")
elif [ -f "$HERE/.env" ]; then ENV=$(cat "$HERE/.env")
elif [ -f "$HOME_DIR/.env" ]; then ENV=$(cat "$HOME_DIR/.env")
else die "cách dùng: sudo bash docker.sh punch.example.com"; fi
MODE=$(sed -n 's/^WG_MODE=//p' <<< "$ENV"); MODE=${MODE:-gateway}
[ "$MODE" = client ] && OTHER=server.json || OTHER=client.json
[ ! -f "$HOME_DIR/state/$OTHER" ] || die "máy này đã chạy chế độ kia trong $HOME_DIR"

mkdir -p "$HOME_DIR/state"
chmod 755 "$HOME_DIR"; chmod 700 "$HOME_DIR/state"
if [ "$HERE" != "$HOME_DIR" ]; then
    for part in wgpunch deploy windows; do rm -rf "${HOME_DIR:?}/$part"; done
    tar -C "$HERE" --exclude=__pycache__ --exclude=./state --exclude=./.env --exclude=./.git -cf - . | tar -C "$HOME_DIR" --no-same-owner -xf -
fi
cd "$HOME_DIR"
# Đã cài rồi thì chỉ cập nhật chương trình, giữ cấu hình.
[ -f .env ] && [ -n "$(ls state)" ] || printf '%s\n' "$ENV" > .env

sed -i '/^LHT_NAME=/d' .env; echo "LHT_NAME=$NAME" >> .env

say "Dựng image (bản đang chạy vẫn hoạt động)"
docker build --network host -t "$NAME:latest" .

# Container không được sửa kernel của máy chủ, nên đặt ở đây.
if [ "$MODE" = gateway ]; then KEY=net.ipv4.ip_forward; else KEY=net.ipv4.conf.all.src_valid_mark; fi
mkdir -p /etc/sysctl.d  # NAS có thể chưa có thư mục này.
echo "$KEY = 1" > /etc/sysctl.d/99-wgpunch.conf
chmod 644 /etc/sysctl.d/99-wgpunch.conf
sysctl -qw "$KEY=1"

if [ -n "$PORTAINER" ]; then
    value() { sed -n "s/^$1=//p" .env | head -n1; }
    if [ "$MODE" = client ]; then
        SETTINGS="      PUNCH_URL: \"$(value PUNCH_URL)\"
      PUNCH_CODE: \"$(value PUNCH_CODE)\""
    else
        SETTINGS="      DOMAIN: \"$(value DOMAIN)\""
        for key in UDP_PORT HTTP_PORT NETWORK ENDPOINT RESET_PASSWORD RESET_OTP; do
            [ -z "$(value $key)" ] || SETTINGS="$SETTINGS
      $key: \"$(value $key)\""
        done
    fi
    [ -z "$(value WG_NAME)" ] || SETTINGS="$SETTINGS
      WG_NAME: \"$(value WG_NAME)\""
    cat > portainer.yml <<END
services:
  $NAME:
    image: $NAME:latest
    pull_policy: never
    container_name: $NAME
    network_mode: host
    restart: unless-stopped
    read_only: true
    cap_drop: [ALL]
    cap_add: [NET_ADMIN, NET_RAW]
    security_opt:
      - no-new-privileges:true
    stop_grace_period: 15s
    logging:
      driver: json-file
      options: {max-size: "10m", max-file: "3"}
    tmpfs:
      - /tmp
      - /run
    environment:
      WG_MODE: "$MODE"
$SETTINGS
    volumes:
      - $HOME_DIR/state:/state
END
    echo; echo "ĐÃ CHUẨN BỊ XONG. Portainer → Stacks → Add stack → tên $NAME → Web editor, dán đoạn này rồi Deploy:"
    echo "----------------------------------------"; cat portainer.yml; echo "----------------------------------------"
    echo "Đoạn này cũng nằm trong $HOME_DIR/portainer.yml."
    if docker container inspect "$NAME" >/dev/null 2>&1; then echo "Đã có container $NAME: vào container đó, bấm Recreate, tắt Re-pull image."; fi
    exit 0
fi

say "Chạy container ở chế độ $MODE"
$COMPOSE up -d
OK=
for _ in $(seq 40); do
    if docker exec "$NAME" python /app/healthcheck.py >/dev/null 2>&1; then OK=1; break; fi
    sleep 1
done
if [ -z "$OK" ]; then
    docker logs --tail 30 "$NAME" || true
    die "container chưa chạy được, xem log ở trên"
fi
docker logs --since 2m "$NAME" 2>&1 | grep -E 'Mã cài đặt|Tạo mật khẩu' | tail -2 || true
if [ "$MODE" = client ]; then
    cat <<END

XONG. Máy này là client. Đang nối, xem bằng: sudo docker logs -f $NAME
Dừng container thì mạng trở lại như cũ: sudo docker stop $NAME
END
    exit 0
fi
PORT=$(sed -n 's/^  "port": \([0-9]*\).*/\1/p' state/server.json)
URL=$(sed -n 's/^  "url": "\(.*\)".*/\1/p' state/server.json)
cat <<END

XONG. Gateway chạy trong container $NAME.
  Cloudflare Tunnel : $URL  →  HTTP  127.0.0.1:$PORT
  Dữ liệu           : $HOME_DIR/state (có khóa bí mật)
  Xem log           : sudo docker logs -f $NAME
END
