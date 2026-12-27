#!/usr/bin/env bash
# Real WireGuard and firewall rules. Needs root; everything happens in its own network namespaces.
#
#   cli 192.168.1.2 -- natc (8.8.4.4) -- inet (9.9.9.9 = Cloudflare) -- natg (1.1.1.1) -- gw 10.0.0.2
#
# Both NATs drop whatever was not asked for from inside, so without a punch no handshake gets through.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
W=$(mktemp -d); NS="cli natc inet natg gw"; HOSTNAME_=punch.example.com URL=https://punch.example.com
on() { ip netns exec "$@"; }
step() { echo "== $*"; }
finish() {
    code=$?
    if [ $code != 0 ]; then
        echo "FAILED"; tail -n 40 "$W"/*.log || true
        for n in cli gw; do echo "-- $n"; on $n wg show all endpoints || true; on $n wg show all latest-handshakes || true; on $n ip rule || true; done
        on gw iptables -S || true
    fi
    pkill -f 'wgpunch.start' 2>/dev/null || true
    kill $(jobs -p) 2>/dev/null || true; wait 2>/dev/null || true
    for n in $NS; do ip netns del $n 2>/dev/null || true; done
    rm -rf "$W" /etc/netns/cli; exit $code
}
trap finish EXIT
until_ok() { local n=$1; shift; for _ in $(seq "$n"); do if "$@" >/dev/null 2>&1; then return 0; fi; sleep 1; done; echo "gave up: $*"; return 1; }

step "Network"
for n in $NS; do ip netns add $n; on $n ip link set lo up; done
join() { ip link add "$2" netns "$1" type veth peer name "$5" netns "$4"; on "$1" ip addr add "$3" dev "$2"; on "$1" ip link set "$2" up; on "$4" ip addr add "$6" dev "$5"; on "$4" ip link set "$5" up; }
join cli eth0 192.168.1.2/24 natc lan 192.168.1.1/24
join natc wan 8.8.4.4/24 inet c 8.8.4.1/24
join natg wan 1.1.1.1/24 inet g 1.1.1.254/24
join gw eth0 10.0.0.2/24 natg lan 10.0.0.1/24
on inet ip addr add 9.9.9.9/32 dev lo
on inet ip addr add 169.254.169.254/32 dev lo  # Stands for the metadata service of a cloud machine.
on cli ip route add default via 192.168.1.1; on natc ip route add default via 8.8.4.1
on gw ip route add default via 10.0.0.1; on natg ip route add default via 1.1.1.254
for n in natc inet natg; do on $n sysctl -qw net.ipv4.ip_forward=1; done
for n in natc natg; do
    # Like every router: nothing from the Internet for itself. Otherwise the first packet of a punch takes the port.
    on $n iptables -A INPUT -i wan -m conntrack ! --ctstate RELATED,ESTABLISHED -j DROP
    on $n iptables -P FORWARD DROP; on $n iptables -A FORWARD -i lan -j ACCEPT
    on $n iptables -A FORWARD -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
    on $n iptables -t nat -A POSTROUTING -o wan -j MASQUERADE
done
mkdir -p /etc/netns/cli; printf '127.0.0.1 localhost\n9.9.9.9 %s\n' $HOSTNAME_ > /etc/netns/cli/hosts
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=$HOSTNAME_" -addext "subjectAltName=DNS:$HOSTNAME_" -keyout "$W/key" -out "$W/cert" 2>/dev/null
export SSL_CERT_FILE=$W/cert

step "Gateway"
gateway() {  # As Docker does it: started again after exit code 3.
    on gw env STATE_DIR="$W/$1" DOMAIN=$HOSTNAME_ ENDPOINT=1.1.1.1:51888 bash -c 'mkdir -p "$STATE_DIR"; while :; do python3 -m wgpunch.start; [ $? = 3 ] || exit; done' > "$W/$1.log" 2>&1 &
}
gateway gw
on gw python3 tests/cloud.py back "$W/tunnel" 3344 > "$W/back.log" 2>&1 &
on inet python3 tests/cloud.py front 9.9.9.9 "$W/cert" "$W/key" "$W/tunnel" > "$W/front.log" 2>&1 &
ask() { on cli curl -4sS --fail-with-body -m 15 --cacert "$W/cert" -b "$W/jar" -c "$W/jar" -H "Origin: $URL" -d "$2" "$URL$1"; }
get() { python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"; }
until_ok 30 on cli curl -4sf -m 3 --cacert "$W/cert" $URL/healthz
account() {
    local code; code=$(sed -n 's/^Mã cài đặt: //p' "$W/$1.log" | tail -1)
    ask /api/create-password "{\"username\":\"admin\",\"code\":\"$code\",\"password\":\"only for this test\"}"; echo
}
account gw
[ "$(on cli curl -4s --cacert "$W/cert" $URL/ip | get ip)" = 8.8.4.4 ]

step "Client: enrol, punch, everything through the gateway"
CODE=$(ask /api/link '{"name":"ci","mode":"client"}' | get env | sed -n 's/^PUNCH_CODE: "\(.*\)"/\1/p')
client() {
    on cli env STATE_DIR="$W/cli" WG_MODE=client PUNCH_URL=$URL PUNCH_CODE="$CODE" bash -c 'mkdir -p "$STATE_DIR"; exec python3 -m wgpunch.start' >> "$W/cli.log" 2>&1 &
    CLIENT=$!
}
restored() { ! on cli ip link show lht 2>/dev/null && ! on cli ip rule | grep -qE '^3088[01]:' && [ "$(on cli curl -4s -m 5 --cacert "$W/cert" $URL/ip | get ip)" = 8.8.4.4 ]; }
client
until_ok 60 on cli ping -c1 -W1 10.88.88.1
on gw wg show lht endpoints | grep '8\.8\.4\.4:5182'
on cli ping -c2 -W2 9.9.9.9 >/dev/null
on cli ping -c1 -W2 192.168.1.1 >/dev/null
on gw ping -c1 -W2 169.254.169.254 >/dev/null
if on cli ping -c1 -W2 169.254.169.254 >/dev/null; then echo "a client reaches the metadata service"; exit 1; fi
on cli curl -4s --cacert "$W/cert" $URL/ip | tee "$W/ip"; echo
[ "$(get ip < "$W/ip")" = 1.1.1.1 ]
grep -q "$URL" "$W/cli.log"

step "A flushed firewall is repaired"
on gw iptables -t nat -F POSTROUTING
until_ok 45 on gw iptables -t nat -C POSTROUTING -s 10.88.88.0/24 -o eth0 -j MASQUERADE

step "Client stops: the network is as before"
pkill -TERM -f 'python3 -m wgpunch.start' -P "$CLIENT" || kill -TERM "$CLIENT"
until_ok 20 restored

step "Client starts again without a code, then is removed on the gateway"
client
until_ok 60 on cli ping -c1 -W1 10.88.88.1
ask /api/remove '{"name":"ci"}' || true  # Asked through the very tunnel that it ends, so the answer is lost.
until_ok 60 restored
pkill -TERM -f 'python3 -m wgpunch.start' -P "$CLIENT" || kill -TERM "$CLIENT"

step "Phone: open the page, then switch WireGuard on"
ask /api/phone '{"name":"phone"}' > "$W/phone.json"; get conf < "$W/phone.json" | grep -v '^DNS' > "$W/phone.conf"; chmod 600 "$W/phone.conf"
CODE=$(get link < "$W/phone.json" | sed 's/.*#//')
rm "$W/jar"  # From here on a browser that is not signed in.
if ask /punch/-/phone '{"name":"phone"}'; then echo "called without the code"; exit 1; fi
[ "$(ask /punch/-/phone "{\"name\":\"phone\",\"code\":\"$CODE\"}" | get connected)" = False ]
ask /punch/-/phone '{"name":"phone"}' >/dev/null  # The cookie is enough now.
sleep 3
on cli wg-quick up "$W/phone.conf" 2>/dev/null
until_ok 40 on cli ping -c1 -W1 10.88.88.1
on cli ping -c2 -W2 9.9.9.9 >/dev/null
ask /punch/-/where '{"name":"phone"}' | tee "$W/where"; echo
[ "$(get vpn < "$W/where")" = True ] && [ "$(get connected < "$W/where")" = True ]
phone_down() { on cli wg-quick down "$W/phone.conf" 2>/dev/null; }
phone_up() {
    sleep 31  # A client that was heard a moment ago is not called.
    ask /punch/-/phone "{\"name\":\"phone\",\"code\":\"$CODE\"}" >/dev/null || return 1
    on cli wg-quick up "$W/phone.conf" 2>/dev/null
    until_ok 40 on cli ping -c1 -W1 10.88.88.1
}
phone_down

step "A blocked phone gets no handshake; then it may connect again"
ask /api/login '{"username":"admin","password":"only for this test"}'; echo
ask /api/access '{"name":"phone","blocked":true,"until":0}'; echo
if on gw wg show lht peers | grep -q .; then echo "still a peer"; exit 1; fi
if ask /punch/-/phone '{"name":"phone"}'; then echo "called although blocked"; exit 1; fi
on cli wg-quick up "$W/phone.conf" 2>/dev/null
sleep 8
[ "$(on cli wg show phone latest-handshakes | awk '{ print $2 }')" = 0 ]
phone_down
ask /api/access '{"name":"phone","blocked":false,"until":0,"quota":3000000}'; echo
phone_up

step "Over its volume: cut off within seconds"
on cli curl -4s --cacert "$W/cert" -o /dev/null $URL/healthz
on cli ping -q -f -c 1500 -s 1200 10.88.88.1 >/dev/null || true
until_ok 40 bash -c "! ip netns exec gw wg show lht peers | grep -q ."
phone_down
[ "$(ask /api/status '{}' | python3 -c 'import json,sys; print(next(c["spent"] for c in json.load(sys.stdin)["clients"] if c["name"] == "phone"))')" = True ]
ask /api/access '{"name":"phone","blocked":false,"until":0,"quota":0,"reset":true}'; echo

step "Backup, a new gateway, restore: the phone connects without a new QR code"
ask /api/backup '{"password":"only for this test"}' > "$W/backup.json"
KEY=$(on gw wg show lht public-key)
pkill -f 'wgpunch.start' || true
sleep 1
on gw ip link del lht
rm "$W/jar"; gateway gw2
until_ok 30 on cli curl -4sf -m 3 --cacert "$W/cert" $URL/healthz
[ "$(on gw wg show lht public-key)" != "$KEY" ]
account gw2
python3 - "$W" <<'PY'
import json, sys
folder = sys.argv[1]
json.dump({"password": "only for this test", "data": json.load(open(folder + "/backup.json"))}, open(folder + "/restore.json", "w"))
PY
ask /api/restore "@$W/restore.json"; echo
until_ok 30 bash -c "[ \"\$(ip netns exec gw wg show lht public-key 2>/dev/null)\" = '$KEY' ]"
until_ok 30 on cli curl -4sf -m 3 --cacert "$W/cert" $URL/healthz
phone_up
on cli ping -c2 -W2 9.9.9.9 >/dev/null
phone_down
echo "ALL GOOD"
