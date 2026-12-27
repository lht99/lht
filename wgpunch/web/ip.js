"use strict";
const $ = (id) => document.getElementById(id);
let busy = false, timer, connected = false;

async function ask(ip) {
  let name = "";
  try { name = localStorage.getItem("machine") || ""; } catch { /* Private mode. */ }  // Set by the punch page.
  const res = await fetch("/punch/-/where", { method: "POST", body: JSON.stringify(ip ? { name, ip } : { name }) }), body = await res.json();
  if (res.ok) return body;
  // This visitor uses IPv6, which says nothing about the IPv4 address that WireGuard uses.
  if (!ip && body.error?.includes("IPv6")) return ask((await (await fetch("https://api.ipify.org")).text()).trim());
  throw new Error(body.error || "Lỗi HTTP " + res.status);
}

function describe(r) {
  if (r.vpn) return "Đang đi Internet qua gateway." + (r.ipv6 ? " Riêng IPv6 vẫn đi ngoài VPN: thêm ::/0 vào Allowed IPs trong ứng dụng WireGuard." : "");
  if (r.connected) return "VPN đã nối, nhưng web chưa đi qua gateway. Muốn đi qua: đặt Allowed IPs là 0.0.0.0/0, ::/0 trong ứng dụng WireGuard.";
  return "Chưa kết nối VPN. Mở trang punch rồi bật WireGuard.";
}

async function look() {
  if (busy || document.hidden) return;
  busy = true; clearTimeout(timer);
  try {
    const r = await ask();
    connected = r.connected;
    $("answer").textContent = r.connected ? "Punch thành công" + (r.name ? ` · ${r.name}` : "") : "Chưa kết nối";
    $("answer").className = "status" + (r.connected ? " on" : "");
    $("ip").textContent = r.ip;
    $("note").textContent = describe(r);
  } catch {
    $("answer").className = "status error"; $("answer").textContent = "Không xem được. Kiểm tra mạng rồi thử lại.";
    $("ip").textContent = ""; $("note").textContent = "";
  }
  busy = false;
  timer = setTimeout(look, connected ? 30000 : 5000);
}

$("again").onclick = look;
document.addEventListener("visibilitychange", look);
look();
