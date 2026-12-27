#!/usr/bin/env bash
# Chạy LHTunnel (@MODE@) bằng image có sẵn trên Docker Hub, tag latest.
main() {
    set -euo pipefail
    umask 077
    local DIR=${LHT_HOME:-/opt/lht} MODE=@MODE@ NAME COMPOSE KEY OK=
    die() { echo "LỖI: $*" >&2; exit 1; }
    DIR=${DIR%/}; NAME=$(basename "$DIR")
    [ "$(id -u)" = 0 ] || die "hãy chạy bằng sudo"
    [[ $DIR =~ ^/[A-Za-z0-9/_-]+$ && $NAME =~ ^[a-z0-9][a-z0-9_-]{0,14}$ ]] || die "tên thư mục không hợp lệ: $DIR"
    command -v docker >/dev/null || die "máy này chưa có Docker"
    if docker compose version >/dev/null 2>&1; then COMPOSE="docker compose"; elif command -v docker-compose >/dev/null; then COMPOSE=docker-compose; else die "máy này chưa có Docker Compose"; fi
    # Không ghi đè thứ đã có, kể cả một bản LHTunnel khác.
    local WHAT=
    if [ -d "$DIR" ] && [ -n "$(ls -A "$DIR")" ]; then WHAT="thư mục $DIR"
    elif docker container inspect "$NAME" >/dev/null 2>&1; then WHAT="container $NAME"
    elif [ -e "/sys/class/net/$NAME" ]; then WHAT="interface $NAME"; fi
    [ -z "$WHAT" ] || die "$WHAT đã có trên máy này. Muốn cài thêm bản nữa thì chạy lại lệnh, thay 'sudo bash' bằng: sudo LHT_HOME=${DIR}2 bash"

    mkdir -p "$DIR/state"
    chmod 755 "$DIR"; chmod 700 "$DIR/state"
    cat > "$DIR/compose.yml" <<'END'
@COMPOSE@
END
    if [ "$NAME" != lht ] || [ "$DIR" != /opt/lht ]; then
        sed -i -e "s#/opt/lht/state#$DIR/state#" -e "s#^  lht:#  $NAME:#" -e "s#container_name: lht#container_name: $NAME#" \
            -e "s#^\( *\)WG_MODE:.*#&\n\1WG_NAME: \"$NAME\"#" "$DIR/compose.yml"
    fi

    # Container không được sửa kernel của máy chủ, nên đặt ở đây.
    if [ "$MODE" = gateway ]; then KEY=net.ipv4.ip_forward; else KEY=net.ipv4.conf.all.src_valid_mark; fi
    mkdir -p /etc/sysctl.d
    echo "$KEY = 1" > "/etc/sysctl.d/99-$NAME.conf"; chmod 644 "/etc/sysctl.d/99-$NAME.conf"
    sysctl -qw "$KEY=1"

    cd "$DIR"
    echo "==> Tải image mới nhất"
    $COMPOSE -f compose.yml pull </dev/null
    echo "==> Chạy container $NAME"
    $COMPOSE -f compose.yml up -d </dev/null
    for _ in $(seq 60); do
        if [ "$MODE" = gateway ]; then
            docker exec "$NAME" python /app/healthcheck.py >/dev/null 2>&1 </dev/null && OK=1 && break
        else
            docker exec "$NAME" wg show "$NAME" latest-handshakes 2>/dev/null </dev/null | grep -qE '[[:space:]][1-9][0-9]*$' && OK=1 && break
        fi
        sleep 1
    done
    echo
    if [ -z "$OK" ]; then
        docker logs --tail 30 "$NAME" || true
        [ "$MODE" = gateway ] && die "container chưa chạy được, xem log ở trên"
        echo "Chưa kết nối được; chương trình vẫn tự thử lại. Xem log: sudo docker logs -f $NAME"
        return
    fi
    if [ "$MODE" = gateway ]; then
        echo "GATEWAY ĐÃ CHẠY. Làm tiếp bước Cloudflare trên trang hướng dẫn, rồi mở link dưới đây:"
        docker logs "$NAME" 2>&1 | grep -E 'Mã cài đặt|Tạo mật khẩu' | tail -2 || true
    else
        echo "ĐÃ KẾT NỐI. Dừng container thì mạng trở lại như cũ: sudo docker stop $NAME"
    fi
    echo "Nâng cấp sau này: cd $DIR && sudo $COMPOSE pull && sudo $COMPOSE up -d"
}
main
