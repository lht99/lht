#!/usr/bin/env bash
# The docker.sh that the page gives to a client, run on this machine against a gateway in a network namespace.
# Needs root, Docker and the image lht:test. For a machine that is thrown away afterwards.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
W=$(mktemp -d); HOST=punch.example.com URL=https://punch.example.com STEP=
step() { STEP="$*"; echo "== $(date +%T) $*"; }
gw() { ip netns exec gw "$@"; }
finish() {
    code=$?
    if [ $code != 0 ]; then tail -n 15 "$W"/*.log || true; docker logs --tail 20 lht 2>&1 || true; echo "FAILED at: $STEP"; fi
    kill $(jobs -p) 2>/dev/null || true
    exit $code
}
trap finish EXIT
until_ok() { local n=$1; shift; for _ in $(seq "$n"); do if "$@" >/dev/null 2>&1; then return 0; fi; sleep 1; done; echo "gave up: $*"; return 1; }

step "Gateway"
ip netns add gw; gw ip link set lo up
ip link add togw type veth peer name eth0 netns gw
ip addr add 1.1.1.2/24 dev togw; ip link set togw up
gw ip addr add 1.1.1.1/24 dev eth0; gw ip addr add 1.1.1.3/24 dev eth0; gw ip link set eth0 up
gw ip route add default via 1.1.1.2
echo "1.1.1.3 $HOST" >> /etc/hosts
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=$HOST" -addext "subjectAltName=DNS:$HOST" -keyout "$W/key" -out "$W/cert" 2>/dev/null
chmod 755 "$W"; chmod 644 "$W/cert"
mkdir "$W/state"
gw env STATE_DIR="$W/state" DOMAIN=$HOST ENDPOINT=1.1.1.1:51888 python3 -m wgpunch.start > "$W/gw.log" 2>&1 &
gw python3 tests/cloud.py back "$W/tunnel" 3344 > "$W/back.log" 2>&1 &
gw python3 tests/cloud.py front 1.1.1.3 "$W/cert" "$W/key" "$W/tunnel" > "$W/front.log" 2>&1 &
ask() { curl -4sS --fail-with-body -m 15 --cacert "$W/cert" -b "$W/jar" -c "$W/jar" -H "Origin: $URL" -d "$2" "$URL$1"; }
get() { python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"; }
until_ok 30 curl -4sf -m 3 --cacert "$W/cert" $URL/healthz
CODE=$(sed -n 's/^Mã cài đặt: //p' "$W/gw.log" | tail -1)
ask /api/create-password "{\"username\":\"admin\",\"code\":\"$CODE\",\"password\":\"only for this test\"}"; echo
ask /api/settings '{"endpoint":"1.1.1.1:51888","internet":false,"dns":""}'; echo  # This machine keeps its own way to the Internet.
ask /api/phone '{"name":"ci"}' >/dev/null
script() {  # Downloaded as the user does it; only the image and the certificate are those of this test.
    local url; url=$(ask /api/link '{"name":"ci","mode":"client","existing":true}' | get docker | sed 's/^curl -4fsSL \(.*\) | sudo bash$/\1/')
    curl -4fsSL --cacert "$W/cert" "$url" | sed -e 's#lht99/lhtpunch:latest#lht:test#' -e '/pull_policy:/d' -e 's#\$COMPOSE -f compose.yml pull .*#true#' \
        -e "s#^      - lht-state:/state#&\n      - $W/cert:/cert:ro#" -e 's#^      WG_MODE:.*#&\n      SSL_CERT_FILE: "/cert"#'
}

step "A first try that fails: the code is wrong"
script | sed 's/PUNCH_CODE: ".*"/PUNCH_CODE: "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"/' > "$W/bad.sh"
bash < "$W/bad.sh" | tee "$W/bad.txt"
grep -q "Chưa kết nối được" "$W/bad.txt"

step "Again with a new command"
script > "$W/good.sh"
bash < "$W/good.sh" | tee "$W/good.txt"
grep -q "Lần cài trước chưa xong" "$W/good.txt"; grep -q "ĐÃ KẾT NỐI" "$W/good.txt"
ping -c2 -W2 10.88.88.1 >/dev/null
DATA=$(docker volume inspect -f '{{ .Mountpoint }}' lht-state)
test -f "$DATA/client.json"
[ ! -e /opt/lht/state ]

step "An installed client is not touched"
BEFORE=$(sha256sum /opt/lht/compose.yml "$DATA/client.json"; docker inspect -f '{{ .State.StartedAt }}' lht)
if bash < "$W/good.sh"; then echo "installed over an existing one"; exit 1; fi
[ "$BEFORE" = "$(sha256sum /opt/lht/compose.yml "$DATA/client.json"; docker inspect -f '{{ .State.StartedAt }}' lht)" ]

step "A new container, as after an upgrade: the data stays, no code is needed"
(cd /opt/lht && docker compose down && sed -i 's/PUNCH_CODE: ".*"/PUNCH_CODE: "used"/' compose.yml && docker compose up -d)
until_ok 60 ping -c1 -W1 10.88.88.1

step "Removed, then installed again with its data in a folder of choice"
(cd /opt/lht && docker compose down -v); rm -r /opt/lht
ask /api/remove '{"name":"ci"}'; echo; ask /api/phone '{"name":"ci"}' >/dev/null
script > "$W/folder.sh"
LHT_DATA=/srv/data bash < "$W/folder.sh" | tee "$W/folder.txt"
grep -q "ĐÃ KẾT NỐI" "$W/folder.txt"; test -f /srv/data/lht/state/client.json
if docker volume inspect lht-state >/dev/null 2>&1; then echo "a volume that is not used"; exit 1; fi
if bash < "$W/folder.sh"; then echo "installed over data in a folder"; exit 1; fi
if LHT_DATA='/x y' bash < "$W/folder.sh"; then echo "took a wrong folder"; exit 1; fi

step "The folder of another program is not touched"
mkdir -p /opt/lht3; echo mine > /opt/lht3/compose.yml
if LHT_HOME=/opt/lht3 bash < "$W/good.sh"; then echo "wrote into another program"; exit 1; fi
[ "$(cat /opt/lht3/compose.yml)" = mine ]
echo "ALL GOOD"
