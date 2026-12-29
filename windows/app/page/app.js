"use strict";
const $ = (id) => document.getElementById(id);
let on = false, busy = false;

async function call(path, data = {}) {
  let res, body;
  try {
    res = await fetch("/api/" + path, { method: "POST", body: JSON.stringify(data) });
    body = await res.json();
  } catch { throw new Error("Chương trình chưa trả lời. Kiểm tra tác vụ LHT trong Task Scheduler."); }
  if (!res.ok) throw new Error(body.error || "Lỗi HTTP " + res.status);
  return body;
}

function draw(s) {
  $("main").hidden = !s.registered; $("join").hidden = s.registered;
  $("error").textContent = s.message || (s.on && s.connected && s.offline ? "Gateway trả lời nhưng không có Internet. Kiểm tra mạng của gateway." : "");
  if (!s.registered) return;
  on = s.on;
  $("state").textContent = !s.on ? "Đã tắt" : s.connected ? "Đã kết nối" : "Đang kết nối…";
  $("state").className = "status" + (s.connected ? " on" : "");
  $("info").textContent = [s.name, s.address, new URL(s.gateway).host, s.age === null ? "" : `bắt tay ${s.age} giây trước`].filter(Boolean).join(" · ");
  $("route").textContent = s.internet ? `Toàn bộ Internet đi qua gateway. DNS: ${s.dns || "của máy"}` : "Chỉ dải VPN đi qua gateway.";
  if (s.direct?.length) $("route").textContent += ` Đang nối thẳng với: ${s.direct.join(", ")}.`;
  $("toggle").textContent = s.on ? "Tắt VPN" : "Bật VPN";
  $("punch").hidden = !s.on;
}

async function act(path, data) {
  if (busy) return;
  busy = true;
  for (const b of document.querySelectorAll("button")) b.disabled = true;
  try { draw(await call(path, data)); } catch (e) { $("error").textContent = e.message; }
  for (const b of document.querySelectorAll("button")) b.disabled = false;
  busy = false;
}

async function refresh() {
  if (busy || document.hidden) return;
  try { const s = await call("status"); if (!busy) draw(s); } catch (e) { $("error").textContent = e.message; }
}

$("toggle").onclick = () => act(on ? "off" : "on");
$("punch").onclick = () => act("punch");
$("join").querySelector("form").onsubmit = (event) => { event.preventDefault(); act("code", { link: $("link").value }); };
setInterval(refresh, 3000);
refresh();
