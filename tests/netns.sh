#!/usr/bin/env bash
# Real WireGuard and firewall rules. Needs root; everything happens in its own network namespaces.
#
#   cli 192.168.1.2 -- natc (8.8.4.4) -- inet (9.9.9.9 = Cloudflare) -- natg (1.1.1.1) -- gw 10.0.0.2
#
# Both NATs drop whatever was not asked for from inside, so without a punch no handshake gets through.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
W=$(mktemp -d); NS="cli natc inet natg gw cli2 natd"; HOSTNAME_=punch.example.com URL=https://punch.example.com
on() { ip netns exec "$@"; }
PART=${1:-all}  # clients or phone: one half, so that both can run at the same time.
STEP=
step() { STEP="$*"; echo "== $(date +%T) $*"; }
finish() {
    code=$?
    if [ $code != 0 ]; then
        echo "FAILED"; tail -n 40 "$W"/*.log || true
        for n in cli cli2 gw; do echo "-- $n"; on $n wg show all endpoints || true; on $n wg show all latest-handshakes || true; on $n ip rule || true; done
        on gw iptables -S || true
        tail -n 40 "$W"/gw/wol-history.json || true
        echo "FAILED at: $STEP"
    fi
    pkill -f 'wgpunch.start' 2>/dev/null || true
    kill $(jobs -p) 2>/dev/null || true; wait 2>/dev/null || true
    for n in $NS; do ip netns del $n 2>/dev/null || true; done
    rm -rf "$W" /etc/netns/cli /etc/netns/cli2; exit $code
}
trap finish EXIT
until_ok() { local n=$1; shift; for _ in $(seq "$n"); do if "$@" >/dev/null 2>&1; then return 0; fi; sleep 1; done; echo "gave up: $*"; return 1; }

step "Network"
for n in $NS; do ip netns add $n; on $n ip link set lo up; done
join() { ip link add "$2" netns "$1" type veth peer name "$5" netns "$4"; on "$1" ip addr add "$3" dev "$2"; on "$1" ip link set "$2" up; on "$4" ip addr add "$6" dev "$5"; on "$4" ip link set "$5" up; }
join cli eth0 192.168.1.2/24 natc lan 192.168.1.1/24
join natc wan 8.8.4.4/24 inet c 8.8.4.1/24
join natg wan 1.1.1.1/24 inet g 1.1.1.254/24
join cli2 eth0 192.168.1.2/24 natd lan 192.168.1.1/24
join natd wan 8.8.8.8/24 inet two 8.8.8.1/24
join gw eth0 10.0.0.2/24 natg lan 10.0.0.1/24
on inet ip addr add 9.9.9.9/32 dev lo
on inet ip addr add 169.254.169.254/32 dev lo  # Stands for the metadata service of a cloud machine.
on cli ip route add default via 192.168.1.1; on natc ip route add default via 8.8.4.1
on cli2 ip route add default via 192.168.1.1; on natd ip route add default via 8.8.8.1
on gw ip route add default via 10.0.0.1; on natg ip route add default via 1.1.1.254
for n in natc inet natg natd; do on $n sysctl -qw net.ipv4.ip_forward=1; done
for n in natc natg natd; do
    # Like every router: nothing from the Internet for itself. Otherwise the first packet of a punch takes the port.
    on $n iptables -A INPUT -i wan -m conntrack ! --ctstate RELATED,ESTABLISHED -j DROP
    on $n iptables -P FORWARD DROP; on $n iptables -A FORWARD -i lan -j ACCEPT
    on $n iptables -A FORWARD -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
    on $n iptables -t nat -A POSTROUTING -o wan -j MASQUERADE
done
for n in cli cli2; do mkdir -p /etc/netns/$n; printf '127.0.0.1 localhost\n9.9.9.9 %s\n' $HOSTNAME_ > /etc/netns/$n/hosts; done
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

if [ "$PART" != phone ]; then
step "Client: enrol, punch, everything through the gateway"
ask /api/phone '{"name":"ci"}' >/dev/null  # As on the page: the client first, then the program that takes it over.
CODE=$(ask /api/link '{"name":"ci","mode":"client","existing":true}' | get compose | sed -n 's/^ *PUNCH_CODE: "\(.*\)"/\1/p')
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

step "Wake-on-LAN: into the network of the gateway and into that of the client"
MAC=00:11:32:AA:BB:CC
listen() {
    on "$1" python3 -c 'import socket, sys
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(45); s.bind((sys.argv[1], 9)); open(sys.argv[2] + ".ready", "w").close()
data, source = s.recvfrom(500); assert data == b"\xff" * 6 + bytes.fromhex("001132aabbcc") * 16, data; open(sys.argv[2], "w").write(source[0])' "$2" "$W/$3" &
}
join gw eth1 11.11.11.12/24 natg lan2 11.11.11.1/24  # A LAN with addresses of the Internet.
listen natg 11.11.11.255 wol-gw2; until_ok 10 test -e "$W/wol-gw2.ready"
listen natg 10.0.0.255 wol-gw; listen natc 192.168.1.255 wol-cli
until_ok 10 test -e "$W/wol-gw.ready"; until_ok 10 test -e "$W/wol-cli.ready"
ask /api/wol-save "{\"name\":\"PC\",\"mac\":\"$MAC\"}"; echo
ask /api/wol-wake "{\"mac\":\"$MAC\"}" | tee "$W/wol"; echo
[ "$(get networks < "$W/wol")" = "['10.0.0.255', '11.11.11.255']" ] && [ "$(get clients < "$W/wol")" = "['ci']" ]
until_ok 5 grep -qx 10.0.0.2 "$W/wol-gw"
until_ok 5 grep -qx 11.11.11.12 "$W/wol-gw2"
until_ok 40 grep -qx 192.168.1.2 "$W/wol-cli"

step "Wake-on-LAN: a ping tells when the machine is on; until then it is sent again"
last() { ask /api/wol '{}' | python3 -c 'import json,sys; h = json.load(sys.stdin)["history"][0]; print(h["state"], max(p["times"] for p in h["places"]))'; }
state_is() { [[ "$(last)" = "$1"* ]]; }
ask /api/wol-save "{\"name\":\"PC\",\"mac\":\"$MAC\",\"auto\":false,\"targets\":\"255.255.255.255, 11.11.11.1, 10.0.0.77\"}"; echo
ask /api/wol-wake "{\"mac\":\"$MAC\"}" >/dev/null
until_ok 15 state_is "already 1"
listen natg 255.255.255.255 wol-all; until_ok 10 test -e "$W/wol-all.ready"
on natg iptables -I INPUT -i lan2 -p icmp -j DROP  # Off.
ask /api/wol-wake "{\"mac\":\"$MAC\"}" >/dev/null
until_ok 40 state_is "waiting 2"
grep -Eqx '10\.0\.0\.2|11\.11\.11\.12' "$W/wol-all"
on natg iptables -D INPUT -i lan2 -p icmp -j DROP
until_ok 15 state_is "on "

step "Two clients behind their own NATs reach each other directly"
ask /api/phone '{"name":"ci2"}' >/dev/null
CODE2=$(ask /api/link '{"name":"ci2","mode":"client","existing":true}' | get compose | sed -n 's/^ *PUNCH_CODE: "\(.*\)"/\1/p')
stop2() { for p in $(ip netns pids cli2); do kill -TERM $p 2>/dev/null || true; done; until_ok 20 bash -c '! ip netns exec cli2 ip link show lht'; }
client2() {
    on cli2 env STATE_DIR="$W/cli2" WG_MODE=client PUNCH_URL=$URL PUNCH_CODE="$CODE2" bash -c 'mkdir -p "$STATE_DIR"; exec python3 -m wgpunch.start' >> "$W/cli2.log" 2>&1 &
}
reach() { on cli ping -c1 -W1 10.88.88.3 && on cli2 ping -c1 -W1 10.88.88.2; }
direct() { on cli wg show lht allowed-ips | grep -q '10.88.88.3/32' && on cli2 wg show lht allowed-ips | grep -q '10.88.88.2/32'; }
relayed() { ! on cli wg show lht allowed-ips | grep -q '10.88.88.3/32' && ! on cli2 wg show lht allowed-ips | grep -q '10.88.88.2/32' && reach; }
alone() { [ "$(on "$1" wg show lht peers | wc -l)" = 1 ]; }
client2
until_ok 60 reach
until_ok 90 direct
reach
SHOWN='import json,sys; print({c["name"]: c["direct"] for c in json.load(sys.stdin)["clients"]})'
until_ok 30 bash -c "ip netns exec cli curl -4s --cacert $W/cert -b $W/jar -H 'Origin: $URL' -d '{}' $URL/api/status | python3 -c '$SHOWN' | grep -q \"'ci': \['ci2'\]\""

step "Direct: works while the gateway is away"
on inet iptables -I FORWARD -o g -j DROP; on inet iptables -I FORWARD -i g -j DROP
sleep 5; for _ in 1 2 3; do reach >/dev/null; done
on inet iptables -D FORWARD -o g -j DROP; on inet iptables -D FORWARD -i g -j DROP
until_ok 60 on cli ping -c1 -W1 10.88.88.1; until_ok 60 on cli2 ping -c1 -W1 10.88.88.1

step "The gateway does not answer: noticed by ping, and connected again"
on inet iptables -I FORWARD -p udp -o g -j DROP; on inet iptables -I FORWARD -p udp -i g -j DROP
until_ok 30 grep -q "Gateway không trả lời" "$W/cli.log"
on inet iptables -D FORWARD -p udp -o g -j DROP; on inet iptables -D FORWARD -p udp -i g -j DROP
until_ok 60 grep -q "Gateway trả lời lại" "$W/cli.log"
until_ok 30 on cli2 ping -c1 -W1 10.88.88.1

step "The gateway answers but has no Internet"
offline() { [ "$(ask /api/status '{}' | python3 -c 'import json,sys; print(next(c["offline"] for c in json.load(sys.stdin)["clients"] if c["name"] == "ci"))')" = "$1" ]; }
offline False
on gw iptables -t mangle -I FORWARD -i lht ! -o lht -p icmp -j DROP
until_ok 60 grep -q "không ra được Internet" "$W/cli.log"; until_ok 30 offline True
on gw iptables -t mangle -D FORWARD -i lht ! -o lht -p icmp -j DROP
until_ok 40 offline False

step "Direct way closed: back through the gateway, and direct again when it opens"
on inet iptables -I FORWARD -i c -o two -j DROP; on inet iptables -I FORWARD -i two -o c -j DROP
until_ok 25 relayed
on inet iptables -D FORWARD -i c -o two -j DROP; on inet iptables -D FORWARD -i two -o c -j DROP
until_ok 90 direct; reach >/dev/null

step "Only one direction closed"
on inet iptables -I FORWARD -i c -o two -j DROP
until_ok 45 relayed
on inet iptables -D FORWARD -i c -o two -j DROP

step "The other client starts again"
stop2
client2
until_ok 90 direct; reach >/dev/null

step "The gateway program starts again"
pkill -f 'STATE_DIR' || true; for p in $(ip netns pids gw); do if tr '\0' ' ' < /proc/$p/cmdline | grep -q wgpunch; then kill $p || true; fi; done
sleep 3; reach >/dev/null
gateway gw
until_ok 30 on cli curl -4sf -m 3 --cacert "$W/cert" $URL/healthz
ask /api/login '{"username":"admin","password":"only for this test"}'; echo
for _ in $(seq 15); do sleep 2; direct; reach >/dev/null; done

step "A blocked client is cut off by the others too"
ask /api/access '{"name":"ci2","blocked":true,"until":0}'; echo
until_ok 60 alone cli
if on cli ping -c2 -W2 10.88.88.3 >/dev/null; then echo "reached although blocked"; exit 1; fi
ask /api/access '{"name":"ci2","blocked":false,"until":0}'; echo
until_ok 150 reach; until_ok 120 direct

step "Clients see each other, or not, as set on the page"
between() { ask /api/settings "{\"endpoint\":\"1.1.1.1:51888\",\"internet\":true,\"dns\":\"\",\"between\":$1}"; echo; }
dropped() { on gw iptables -t mangle -C FORWARD -i lht -o lht -j DROP; }
between false; until_ok 10 dropped
until_ok 60 alone cli; until_ok 60 alone cli2
if on cli ping -c2 -W2 10.88.88.3 >/dev/null; then echo "clients still see each other"; exit 1; fi
on cli ping -c1 -W2 10.88.88.1 >/dev/null; on cli ping -c1 -W2 9.9.9.9 >/dev/null
between true; until_ok 10 bash -c "! ip netns exec gw iptables -t mangle -C FORWARD -i lht -o lht -j DROP"
until_ok 30 reach; until_ok 120 direct

step "A NAT that changes the port: through the gateway, whose port is open"
stop2
on natg iptables -t nat -A PREROUTING -i wan -p udp --dport 51888 -j DNAT --to 10.0.0.2
on natg iptables -A FORWARD -i wan -p udp --dport 51888 -j ACCEPT
on natd iptables -t nat -F POSTROUTING; on natd iptables -t nat -A POSTROUTING -o wan -p udp -j MASQUERADE --random; on natd iptables -t nat -A POSTROUTING -o wan -j MASQUERADE
client2
until_ok 90 reach
for _ in $(seq 20); do sleep 4; reach >/dev/null; done
if direct; then echo "direct through a NAT that changes the port?"; fi
stop2
ask /api/remove '{"name":"ci2"}'; echo
on natg iptables -t nat -F PREROUTING; on natg iptables -D FORWARD -i wan -p udp --dport 51888 -j ACCEPT
until_ok 60 alone cli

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
until_ok 40 restored
pkill -TERM -f 'python3 -m wgpunch.start' -P "$CLIENT" || kill -TERM "$CLIENT"

fi
if [ "$PART" = clients ]; then echo "ALL GOOD"; exit; fi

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
ask /api/backup '{}' > "$W/backup.json"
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
json.dump({"data": json.load(open(folder + "/backup.json"))}, open(folder + "/restore.json", "w"))
PY
ask /api/restore "@$W/restore.json"; echo
until_ok 30 bash -c "[ \"\$(ip netns exec gw wg show lht public-key 2>/dev/null)\" = '$KEY' ]"
until_ok 30 on cli curl -4sf -m 3 --cacert "$W/cert" $URL/healthz
phone_up
on cli ping -c2 -W2 9.9.9.9 >/dev/null
phone_down
echo "ALL GOOD"
