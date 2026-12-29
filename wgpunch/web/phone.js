"use strict";
const $ = (id) => document.getElementById(id);
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const name = location.pathname.split("/")[2] || "";
// The code of the first link comes after "#": it is not sent when the page is loaded, and is taken out of the address.
let code = /^#[a-z0-9]{8}$/.test(location.hash) ? location.hash.slice(1) : "";
if (code) history.replaceState(null, "", location.pathname);
let running = false, connected = false, ip;

async function call() {
  let res, body;
  try {
    res = await fetch("/punch/-/phone", { method: "POST", body: JSON.stringify({ name, ...(ip && { ip }), ...(code && { code }) }) });
    body = await res.json();
  } catch { throw new Error("Không nối được tới server. Kiểm tra mạng rồi thử lại."); }
  if (res.ok) return body;
  if (res.status === 401) throw Object.assign(new Error(body.error), { code: true });
  if (ip || !body.error?.includes("IPv6")) throw Object.assign(new Error(body.error || "Lỗi HTTP " + res.status), { gone: res.status === 404 });
  ip = await ownIpv4();  // Mobile networks reach Cloudflare over IPv6.
  return call();
}

const facts = (p) => $("facts").replaceChildren(trail.draw(p));

async function run(back = false) {
  if (running) return;
  let alive = 0;
  running = true; connected = false; ip = undefined;  // The network may have changed.
  $("go").hidden = true; $("ask").hidden = true; $("detail").textContent = "";
  facts(trail.start(name, back));  // The old IP is there before the first answer.
  $("state").className = "status"; $("state").textContent = "Đang punch…";
  try {
    for (let i = 0; i < 30 && !connected; i++) {
      if (i) await wait(3000);
      const r = await call();
      $("detail").textContent = r.name;
      trail.remember(r.name);
      alive = r.alive ? alive + 1 : 0;
      connected = r.connected || alive > 11;  // Heard for longer than an old connection could last.
      facts(trail.answer(r, connected));
      if (!connected) { $("state").classList.add("on"); $("state").textContent = "Bật WireGuard được rồi"; }
    }
    $("state").className = "status " + (connected ? "on" : "error");
    $("state").textContent = connected ? "Đã kết nối" : "Chưa kết nối được. Bấm Thử lại rồi bật WireGuard, hoặc đổi sang Wi-Fi.";
    $("go").hidden = false;
  } catch (e) {
    if (e.gone) $("facts").replaceChildren();
    $("state").className = e.code && !code ? "" : "status error"; $("state").textContent = e.message;
    $("ask").hidden = !e.code; $("go").hidden = Boolean(e.code);
    if (e.code) { code = ""; $("code").value = ""; $("code").focus(); }
  }
  running = false;
}

$("go").onclick = () => run();
$("ask").onsubmit = (event) => { event.preventDefault(); code = $("code").value.trim().toLowerCase(); run(); };
// Back from the WireGuard app, or on another network.
document.addEventListener("visibilitychange", () => { if (name && !document.hidden && $("ask").hidden) run(true); });

async function choose() {
  $("choose").hidden = false;
  $("who").onsubmit = (event) => { event.preventDefault(); location.href = "/punch/" + encodeURIComponent($("name").value.trim()); };
  try {  // Only a signed-in admin sees the list.
    const res = await fetch("/api/status", { method: "POST", body: "{}" });
    if (!res.ok) return;
    $("signIn").hidden = true;
    for (const c of (await res.json()).clients.filter((c) => c.punch)) {
      const li = document.createElement("li"), a = document.createElement("a"), note = document.createElement("p");
      a.href = new URL(c.punch).pathname; a.textContent = c.name;
      note.className = "muted"; note.textContent = c.punch;
      li.append(a, note); $("links").append(li);
    }
  } catch { /* The form still works. */ }
}

if (name) { $("run").hidden = false; run(); } else choose();
