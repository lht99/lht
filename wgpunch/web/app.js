"use strict";
const $ = (id) => document.getElementById(id);
const VIEWS = ["home", "clients", "add", "punch", "wol", "gateway", "settings"], PARENT = { add: "clients", gateway: "clients" };
let timer, otpOn = false, otpQuiet = false, shownView = "";
let opened = null;  // The machine in the dialog: {name, c, now, tab, update}

async function call(path, data = {}) {
  let res, body;
  try {
    res = await fetch("/api/" + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
    body = await res.json();
  } catch { throw new Error("Không nối được tới server. Kiểm tra mạng, hoặc tải lại trang nếu dùng Cloudflare Access."); }
  if (res.status === 401 && path !== "login") show(false);
  if (!res.ok) throw new Error(body.error || "Lỗi HTTP " + res.status);
  return body;
}

function view() {
  const hash = location.hash.slice(1), name = VIEWS.includes(hash) ? hash : "home";
  if (name !== "punch") stopPunch();
  if (name !== shownView) { if (name === "add" || shownView === "add") startAdd(); if (opened) $("machine").close(); }
  shownView = name;
  $("punchNav").href = $("home").hidden ? "/punch" : "/#punch";  // Without signing in: the page for one machine.
  for (const e of document.querySelectorAll("[data-view]")) e.hidden = e.dataset.view !== name;
  for (const a of document.querySelectorAll("nav a")) a.getAttribute("href") === "/#" + (PARENT[name] || name) ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  $("tools").open = false;
  if ($("home").hidden) return;
  if (name === "settings") loadSettings();
  if (name === "gateway") loadGateway();
  if (name === "punch") drawPunch();
  if (name === "wol") loadWol();
}
addEventListener("hashchange", view);
document.addEventListener("click", (event) => { if (!event.target.closest("#tools")) $("tools").open = false; });

function show(home) {
  $("home").hidden = !home; $("login").hidden = home;
  clearInterval(timer);
  if (home) timer = setInterval(() => document.hidden || editing() || refresh(), 5000);
  else {
    for (const box of document.querySelectorAll("dialog[open]")) box.close();
    stopPunch(); askOtp(); startAdd(); closeWol(); machines = []; waking.clear();
    for (const id of ["wolList", "wolHistory", "list", "attention", "tiles"]) $(id).replaceChildren();
    $($("username").value ? "password" : "username").focus();
  }
  view();
}

// Whether signing in needs a one-time code; it may have changed since the page was loaded.
async function askOtp() {
  try { $("loginOtp").hidden = !(await call("first")).otp; } catch { /* Shown by the next attempt. */ }
}

// --- Messages and questions

function toast(text, bad = false) {
  const item = el("div", text, "toast" + (bad ? " bad" : ""));
  item.setAttribute("role", bad ? "alert" : "status");
  placeToasts(); $("toasts").append(item);
  while ($("toasts").children.length > 3) $("toasts").firstElementChild.remove();
  setTimeout(() => item.remove(), bad ? 9000 : 5000);
}
// What lies outside of an open dialog is behind it.
function placeToasts() { ([...document.querySelectorAll("dialog[open]")].pop() || document.body).append($("toasts")); }

// True when the user agrees. effect: what happens then, in plain words.
function ask(title, effect, yes, danger = true) {
  const box = $("ask"), before = document.activeElement;
  $("askTitle").textContent = title; $("askText").textContent = effect; $("askYes").textContent = yes; $("askYes").className = danger ? "solid-danger" : "";
  box.returnValue = "";
  return new Promise((done) => {
    box.onclose = () => { placeToasts(); before?.focus?.({ preventScroll: true }); done(box.returnValue === "yes"); };
    box.showModal(); $("askNo").focus();
  });
}
$("askYes").onclick = () => $("ask").close("yes");
$("askNo").onclick = () => $("ask").close("");

// Nothing is refreshed below the hands of the user: while a field has the focus or a form has unsaved input.
document.addEventListener("input", (event) => { const form = event.target.closest("form"); if (form) form.dataset.dirty = "1"; });
function editing() {
  if ($("ask").open) return true;
  const field = document.activeElement;
  if (field?.matches("input:not([type=checkbox], [type=radio]), textarea, select") && field.closest("form")) return true;
  return [...document.querySelectorAll("#home form[data-dirty], #machine form[data-dirty]")].some((f) => f.getClientRects().length);
}

function size(n) { const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return (i ? n.toFixed(1) : n) + " " + u[i]; }
function span(s) { return s < 60 ? s + " giây" : s < 3600 ? Math.floor(s / 60) + " phút" : s < 86400 ? Math.floor(s / 3600) + " giờ" : Math.floor(s / 86400) + " ngày"; }
const ago = (s) => span(s) + " trước";
const date = (s) => new Date(s * 1000).toLocaleString("vi-VN", { dateStyle: "short", timeStyle: "short" });

// --- What is known about the machines

const DAY = 86400, SOON = 3 * DAY, NEARLY = 0.8;
const online = (c, now) => c.active && !c.missing && c.handshake > 0 && now - c.handshake < 180;
const expired = (c, now) => c.until > 0 && c.until <= now;

function state(c, now) {
  if (c.blocked) return ["Tạm khóa", "off"];
  if (c.spent) return ["Hết dung lượng", "bad"];
  if (!c.active) return ["Hết hạn", "bad"];
  if (c.missing) return ["Lỗi cấu hình", "bad"];
  return online(c, now) ? ["Đang nối", "ok"] : [c.handshake ? "Mất kết nối" : "Chưa kết nối", "off"];
}

// Why somebody should look at it: [text, tab of the dialog where it is solved]. A machine that was blocked on purpose is fine.
function issues(c, now) {
  if (c.blocked) return [];
  const found = [], silent = now - c.handshake;
  if (c.spent) found.push(["Hết dung lượng, VPN đã ngắt", "limits"]);
  else if (c.quota && c.used >= c.quota * NEARLY) found.push([`Đã dùng ${Math.floor(c.used / c.quota * 100)}% dung lượng`, "limits"]);
  if (expired(c, now)) found.push(["Đã hết hạn, VPN đã ngắt", "limits"]);
  else if (c.until && c.until - now < SOON) found.push([`Còn ${span(Math.floor(c.until - now))} là hết hạn`, "limits"]);
  if (c.active && c.missing) found.push(["Không có trong WireGuard, hãy xóa rồi thêm lại", "more"]);
  // An installed program should always be there; a phone comes and goes.
  else if (c.active && c.handshake && silent > (c.agent ? DAY : 7 * DAY)) found.push([`Mất kết nối ${span(silent)}`, "connect"]);
  return found;
}

function badge([text, cls]) { return el("span", text, "badge " + cls); }

function volumeBar(c) {
  const bar = el("progress"), part = c.used / c.quota;
  bar.max = 1; bar.value = Math.min(1, part); bar.className = part >= NEARLY ? "near" : "";
  bar.setAttribute("aria-label", `Đã dùng ${Math.floor(part * 100)}% dung lượng`);
  return bar;
}

const usedText = (c) => size(c.used) + (c.quota ? ` / ${size(c.quota)}` : "");
const goto = (hash) => () => { location.hash = hash; };

function empty(text, label, work) {
  const box = el("div", "", "empty"), button = el("button", label);
  button.type = "button"; button.onclick = work; box.append(el("p", text), button);
  return box;
}

async function refresh() {
  try {
    const s = await call("status");
    $("problem").textContent = "";
    otpOn = s.otp; otpQuiet = s.otp_quiet; if (document.activeElement !== $("otpRemind")) $("otpRemind").checked = !otpQuiet; $("changeOtp").hidden = $("backupOtp").hidden = !otpOn;
    if (!$("user2").value) $("user2").value = s.username;
    $("version").textContent = s.version ? `LHTunnel ${s.version}` : "";
    $("server").textContent = [$("version").textContent, s.interface, s.endpoint].filter(Boolean).join(" · ");
    showWaiting(s.clients);
    machines = s.clients; now = s.now;
    drawPunch(); drawHome(); drawList(); updateMachine();
    if (waking.size) loadWol();
    return true;
  } catch (e) { $("problem").textContent = e.message; return false; }
}

// Only what changed is drawn again: items are the shown data, build makes the element of one. A text selection stays, and the focus on the same item.
// build must use nothing else that can change, except by name.
function redraw(box, items, build) {
  const key = box.contains(document.activeElement) ? document.activeElement.dataset.key : null;
  items.forEach((item, i) => {
    const old = box.children[i], sign = JSON.stringify(item);
    if (old?.sign === sign) return;
    const fresh = build(item);
    fresh.sign = sign;
    if (old) old.replaceWith(fresh); else box.append(fresh);
  });
  while (box.children.length > items.length) box.lastElementChild.remove();
  if (key && !box.contains(document.activeElement)) [...box.querySelectorAll("[data-key]")].find((b) => b.dataset.key === key)?.focus({ preventScroll: true });
}

// --- Overview

function drawHome() {
  const wrong = machines.map((c) => [c, issues(c, now)]).filter(([, list]) => list.length), remind = !otpOn && !otpQuiet, count = wrong.length + (remind ? 1 : 0);
  const work = { "Đang nối": () => openList("on"), "Đã dùng": () => openList("all"), "Cần chú ý": () => $("attention").scrollIntoView({ block: "center" }), "Mã OTP": openOtp };
  redraw($("tiles"), [
    ["Đang nối", `${machines.filter((c) => online(c, now)).length}/${machines.length}`, "máy", ""],
    ["Đã dùng", size(machines.reduce((sum, c) => sum + c.used, 0)), "tổng mọi máy", ""],
    ["Cần chú ý", String(count), count ? "mục bên dưới" : "mọi thứ ổn", count ? "warn" : ""],
    ["Mã OTP", otpOn ? "Bật" : "Tắt", "khi đăng nhập", remind ? "warn" : ""],
  ], ([label, value, note, cls]) => {
    const button = el("button", "", "tile " + cls);
    button.type = "button"; button.dataset.key = label; button.onclick = work[label];
    button.append(el("span", label, "muted"), el("strong", value), el("span", note, "muted"));
    return button;
  });
  const items = wrong.map(([c, list]) => ({ name: c.name, title: c.name, text: list.map((i) => i[0]).join(" · "), label: "Xử lý", tab: list[0][1] }));
  if (remind) items.push({ title: "OTP đang tắt", text: "Bật lên thì lộ mật khẩu cũng chưa đủ để vào trang này.", label: "Bật OTP" });
  if (!machines.length) items.unshift({ none: true });
  if (!items.length) items.push({ fine: true });
  redraw($("attention"), items, ({ name, title, text, label, tab, none, fine }) => {
    if (none) return empty("Chưa có máy nào dùng VPN.", "Thêm máy đầu tiên", goto("add"));
    if (fine) return el("li", "Không có gì cần xử lý.", "muted");
    const li = el("li", "", "row"), words = el("div"), button = el("button", label, "plain");
    button.type = "button"; button.dataset.key = name ? "m-" + name : "otp"; button.setAttribute("aria-label", `${label}: ${title}`); button.onclick = name ? () => openMachine(name, tab) : openOtp;
    words.append(el("strong", title), el("p", text, "muted")); li.append(words, button);
    if (!name) {
      const buttons = el("div", "", "buttons"), off = action("Tắt nhắc", "plain", () => remindOtp(false));
      off.dataset.key = "otp-off"; buttons.append(off, button); li.append(buttons); li.classList.add("wol");
    }
    return li;
  });
}

async function remindOtp(on) {
  await call("otp-reminder", { off: !on });
  await refresh(); toast(on ? "Sẽ nhắc bật OTP ở Tổng quan." : "Đã tắt nhắc. Vẫn bật OTP được trong Cài đặt.");
}
$("otpRemind").onchange = async (event) => { try { await remindOtp(event.target.checked); } catch (e) { event.target.checked = !event.target.checked; toast(e.message, true); } };

function openOtp() {
  location.hash = "settings";
  setTimeout(() => $("otpBox").scrollIntoView({ block: "start" }), 50);
}

// --- List of machines

let machines = [], now = 0, filter = "all";
const FILTERS = { all: "Tất cả", on: "Đang nối", wrong: "Cần chú ý" };
const passes = { all: () => true, on: (c) => online(c, now), wrong: (c) => issues(c, now).length > 0 };

function openList(which) { filter = which; $("search").value = ""; location.hash = "clients"; drawList(); }

function drawList() {
  const words = $("search").value.trim().toLowerCase();
  redraw($("filters"), Object.entries(FILTERS).map(([key, text]) => [key, `${text} (${machines.filter(passes[key]).length})`, key === filter]), ([key, text, chosen]) => {
    const button = el("button", text, "plain");
    button.type = "button"; button.dataset.key = key; button.setAttribute("aria-pressed", chosen); button.onclick = () => { filter = key; drawList(); };
    return button;
  });
  $("finder").hidden = !machines.length;
  if (!machines.length) return $("list").replaceChildren(empty("Chưa có máy nào.", "Thêm máy đầu tiên", goto("add")));
  const rank = (c) => issues(c, now).length ? 0 : online(c, now) ? 1 : 2;
  const found = machines.filter((c) => passes[filter](c) && `${c.name} ${c.address} ${c.endpoint}`.toLowerCase().includes(words))
    .sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name, "vi", { numeric: true }));
  const age = (c) => { const s = Math.max(0, now - c.handshake); return !c.handshake ? "" : s < 60 ? "dưới 1 phút trước" : ago(s); };  // Changes once a minute, not at every refresh.
  redraw($("list"), found.length ? found.map((c) => ({
    name: c.name, state: state(c, now), text: [c.address.replace(/\/32/g, ""), age(c), usedText(c)].filter(Boolean).join(" · "),
    volume: c.quota ? { used: Math.floor(c.used / c.quota * 1000), quota: 1000 } : null, wrong: issues(c, now).map((i) => i[0]).join(" · "),
  })) : [{ none: filter === "wrong" && !words ? "Không có máy nào cần chú ý." : "Không có máy phù hợp." }], (c) => {
    if (c.none) return empty(c.none, "Xem tất cả máy", () => openList("all"));
    const li = el("li"), button = el("button", "", "machine"), top = el("span", "", "row");
    button.type = "button"; button.dataset.key = c.name; button.onclick = () => openMachine(c.name);
    top.append(el("strong", c.name), badge(c.state));
    button.append(top, el("span", c.text, "muted"));
    if (c.volume) button.append(volumeBar(c.volume));
    if (c.wrong) button.append(el("span", c.wrong, "warning"));
    li.append(button);
    return li;
  });
}
$("search").oninput = drawList;

function action(text, cls, work) {
  const button = el("button", text, cls);
  button.type = "button";
  button.onclick = async () => {
    button.disabled = true;
    try { await work(); } catch (e) { toast(e.message, true); }
    button.disabled = false;
  };
  return button;
}

const localTime = (ms) => { const d = new Date(ms); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16); };
const GB = 1024 ** 3;

// Last day and volume, for a new client and for one that exists. id keeps the labels apart.
function limitFields(id, until, quota) {
  const box = el("div"), day = el("input"), dayLabel = el("label", "Hạn dùng (để trống: không hạn)"), quick = el("div", "", "buttons quick"), volume = el("input"), volumeLabel = el("label", "Dung lượng tối đa, GB (để trống: không giới hạn)");
  day.type = "datetime-local"; day.id = "until-" + id; dayLabel.htmlFor = day.id; if (until) day.value = localTime(until * 1000);
  volume.type = "number"; volume.min = "0.1"; volume.step = "any"; volume.id = "quota-" + id; volumeLabel.htmlFor = volume.id; if (quota) volume.value = Number((quota / GB).toFixed(2));
  for (const n of [1, 3, 7, 30, 0]) {
    const b = el("button", n ? `${n} ngày` : "Không hạn", "plain");
    b.type = "button"; b.onclick = () => { day.value = n ? localTime(Date.now() + n * 86400000) : ""; };
    quick.append(b);
  }
  box.append(dayLabel, day, quick, volumeLabel, volume);
  return {
    box,
    values: () => ({ until: day.value ? Math.floor(new Date(day.value) / 1000) : 0, quota: volume.value ? Math.round(Number(volume.value) * GB) : 0 }),
    clear: () => { day.value = volume.value = ""; },
  };
}

// A client that is switched off keeps its key, address and settings.
function accessForm(c) {
  const form = el("form"), check = el("input"), label = el("label", "", "check"), fields = limitFields(c.name, c.until, c.quota), zero = el("input"), zeroLabel = el("label", "", "check"), note = el("p", "", "note");
  check.type = zero.type = "checkbox"; check.checked = c.blocked; label.append(check, " Tạm khóa máy này");
  zeroLabel.append(zero, " Đếm lại dung lượng từ 0"); note.setAttribute("role", "status");
  form.append(el("h3", "Quyền kết nối"), label, fields.box, zeroLabel, el("button", "Lưu"), note);
  form.onsubmit = (event) => submit(event, async () => {
    const limits = fields.values();
    await call("access", { name: c.name, blocked: check.checked, reset: zero.checked, ...limits });
    zero.checked = false; refresh();
    return check.checked ? "Đã khóa, máy mất VPN ngay." : limits.until || limits.quota ? "Đã lưu. Chạm giới hạn thì máy tự bị ngắt." : "Đã lưu, máy không bị giới hạn.";
  });
  return form;
}

// A sign-in for somebody else, who then sees only this client.
function shareForm(c) {
  const form = el("form"), user = el("input"), label = el("label", "Tên đăng nhập cho người nhận"), note = el("p", "", "note"), out = el("div"), row = el("div", "", "buttons"), make = el("button");
  user.id = "share-" + c.name; label.htmlFor = user.id; user.value = c.share || c.name; user.autocomplete = "off"; user.autocapitalize = "none"; user.required = true; note.setAttribute("role", "status");
  const off = action("Ngừng chia sẻ", "danger", async () => { await call("unshare", { name: c.name }); c.share = ""; out.replaceChildren(); draw(); note.className = "note"; note.textContent = "Đã ngừng. Máy vẫn kết nối được; muốn ngắt hẳn thì tạm khóa hoặc cấp QR mới."; });
  const draw = () => { make.textContent = c.share ? "Đổi mật khẩu chia sẻ" : "Tạo tài khoản chia sẻ"; off.hidden = !c.share; };
  row.append(make, off); draw();
  form.append(el("h3", "Chia sẻ"), el("p", "Người nhận đăng nhập ở trang riêng, chỉ thấy QR và link punch của máy này. Nên đặt hạn dùng ở trên.", "muted"), label, user, row, note, out);
  form.onsubmit = (event) => submit(event, async () => {
    const r = await call("share", { name: c.name, user: user.value.trim() });
    c.share = r.user; draw();
    out.replaceChildren(copyable("Gửi cho người nhận", "Mật khẩu chỉ hiện lần này.", `${r.url}\nTên đăng nhập: ${r.user}\nMật khẩu: ${r.password}`));
    return "Đã tạo.";
  });
  return form;
}

// --- Punch: the same call as the page /punch/<name>, for the device that shows this page.

let target = "", round = 0, looking = 0;  // target: the name of the machine to punch for; round: a new number ends the run before.
const PUNCH_SECONDS = 90;

function punchSay(title, note, cls = "") { $("punchState").textContent = title; $("punchState").className = "status " + cls; $("punchNote").textContent = note; }

const punchFacts = (p) => $("punchFacts").replaceChildren(trail.draw(p));
const vpnOf = (c) => c.address.split(",")[0].split("/")[0];

// The signed-in admin needs no code. path: phone calls the machine at the IP of this device, where only looks.
async function punchCall(path, name, ip) {
  const res = await fetch("/punch/-/" + path, { method: "POST", body: JSON.stringify({ name, ...(ip && { ip }) }), signal: AbortSignal.timeout(10000) });
  return { ok: res.ok, status: res.status, ...(await res.json()) };
}

// Only the name is kept: what is known about the machine may change between two runs.
async function punch(name) {
  const mine = ++round, over = () => mine !== round, c = machines.find((m) => m.name === name);
  let ip, alive = 0, until = 0, count;
  if (!c) return punchGone(name);
  target = name; trail.remember(name); drawPunch(); $("punchDone").hidden = true;
  punchFacts({ ...trail.start(name), vpn: vpnOf(c) });
  punchSay("Đang thực hiện punch…", "Nếu WireGuard đang bật thì tắt nó trước.");
  try {
    for (;;) {
      let r = null;
      try { r = await punchCall("phone", name, ip); } catch { if (!until) throw new Error("Không nối được tới server. Tắt WireGuard nếu đang bật rồi thử lại."); }  // Later on the network changes under it: WireGuard is being switched on.
      if (over()) return;
      if (r && !r.ok) {
        if (r.status === 404) return punchGone(name);
        if (ip || !r.error?.includes("IPv6")) throw new Error(r.error || "Lỗi HTTP " + r.status);
        ip = await ownIpv4();
        if (over()) return;
        continue;
      }
      if (r) {
        alive = r.alive ? alive + 1 : 0;
        const done = r.connected || alive > 11;  // Heard for longer than an old connection could last.
        punchFacts(trail.answer(r, done));
        if (done) { punchSay("Đã kết nối", "", "on"); break; }
        if (!until) {
          until = Date.now() + PUNCH_SECONDS * 1000;
          const tick = () => { if (!over()) punchSay("Bật WireGuard được rồi", `Còn ${Math.max(0, Math.ceil((until - Date.now()) / 1000))} giây. Mở ứng dụng WireGuard trên ${name} và bật tunnel.`, "on"); };
          tick(); count = setInterval(tick, 1000);
        }
      }
      if (Date.now() > until) throw new Error("Chưa kết nối được. Bấm Punch lại rồi bật WireGuard ngay, hoặc đổi sang Wi-Fi.");
      await new Promise((done) => setTimeout(done, 3000));
      if (over()) return;
    }
  } catch (e) {
    if (over()) return;
    punchSay("Punch thất bại", e.message, "error");
  } finally { clearInterval(count); }
  $("punchDone").hidden = false; $("punchAgain").focus({ preventScroll: true });
}

function stopPunch() { round++; looking++; target = ""; $("punchCard").hidden = true; }

function punchGone(name) {
  stopPunch(); trail.forget(name); drawPunch();
  toast(`Máy ${name} đã bị xóa. Hãy chọn máy khác.`, true);
}

// The machine punched last: its old IP and the one of now. It never punches by itself, as this device may be on another network than the machine.
async function lookPunch(c) {
  const mine = ++looking, past = { ...trail.known(c.name), vpn: vpnOf(c) };
  const say = (title, p, cls = "", verdict = "") => { $("punchCardState").textContent = title; $("punchCardState").className = "status " + cls; $("punchCardFacts").replaceChildren(trail.draw(p, verdict)); };
  $("punchCard").hidden = false; $("punchCardName").textContent = c.name; $("punchCardLook").disabled = true;
  const none = past.history && !past.old ? "Chưa có lần punch thành công nào trên trình duyệt này." : "";
  say("Đang kiểm tra IP hiện tại…", past, "", none);
  try {
    let r = await punchCall("where", c.name);
    if (!r.ok && r.error?.includes("IPv6")) r = await punchCall("where", c.name, await ownIpv4());
    if (mine !== looking) return;
    if (!r.ok) throw new Error(r.error || "Lỗi HTTP " + r.status);
    const seen = { ...past, ip: r.vpn ? "" : r.ip, through: r.vpn };
    if (r.vpn) say("Đang đi qua VPN", seen, "on", trail.verdict(seen));
    else say(r.name ? "Đang kết nối" : "Chưa kết nối", seen, r.name ? "on" : "", none || trail.verdict(seen));
  } catch (e) {
    if (mine !== looking) return;
    say("Chưa xem được IP hiện tại", past, "error", e instanceof TypeError || e.name === "TimeoutError" ? "Không nối được tới server. Kiểm tra mạng rồi thử lại." : e.message);
  }
  $("punchCardLook").disabled = false;
}

function drawPunch() {
  if (target && !machines.some((c) => c.name === target)) return punchGone(target);
  $("punchRun").hidden = !target; $("punchChoose").hidden = Boolean(target);
  $("punchName").textContent = target;
  const last = !target && shownView === "punch" && machines.find((c) => c.punch && c.name === trail.last());
  if (!last) { looking++; $("punchCard").hidden = true; } else if ($("punchCard").hidden || $("punchCardName").textContent !== last.name) lookPunch(last);
  const list = machines.filter((c) => c.punch), names = list.map((c) => c.name).join();
  if (target || $("punchMachines").dataset.names === names && names) return;
  $("punchMachines").dataset.names = names;
  $("punchMachines").replaceChildren(...(list.length ? list.map((c) => { const b = el("button", c.name, "plain"); b.type = "button"; b.onclick = () => punch(c.name); return b; }) : [empty("Chưa có máy nào cần punch.", "Thêm máy", goto("add"))]));
}

function openPunch(c) { $("machine").close(); location.hash = "punch"; punch(c.name); }
$("punchAgain").onclick = () => punch(target);
$("punchCardGo").onclick = () => punch($("punchCardName").textContent);
$("punchCardLook").onclick = () => { $("punchCard").hidden = true; drawPunch(); };
$("punchBack").onclick = () => { location.hash = "clients"; };
// Back from the WireGuard app after the time was over: maybe it is connected by now.
document.addEventListener("visibilitychange", () => { if (!document.hidden && !$("punchCard").hidden) $("punchCardLook").onclick(); });  // Maybe on another network now.
document.addEventListener("visibilitychange", () => { if (!document.hidden && target && !$("punchDone").hidden && $("punchState").classList.contains("error")) punch(target); });

// --- The dialog of one machine

const TABS = { info: "Tổng quan", connect: "Kết nối", limits: "Quyền & hạn", share: "Chia sẻ", more: "Nâng cao" };
const BUILD = { info: infoTab, connect: connectTab, limits: accessForm, share: shareForm, more: moreTab };

function openMachine(name, tab = "info") {
  const c = machines.find((m) => m.name === name);
  if (!c) return;
  opened = { name, c, tab };
  $("machineName").textContent = name;
  drawTab(tab);
  if (!$("machine").open) $("machine").showModal();
  placeToasts();
}

function drawTab(tab) {
  const c = opened.c, tabs = Object.keys(TABS).filter((t) => t !== "share" || c.qr);
  opened.tab = tab; opened.update = null;
  $("machineTabs").replaceChildren(...tabs.map((t) => {
    const button = el("button", TABS[t], "plain");
    button.type = "button"; button.id = "tab-" + t; button.setAttribute("role", "tab"); button.setAttribute("aria-selected", t === tab); button.setAttribute("aria-controls", "machineBody"); button.tabIndex = t === tab ? 0 : -1;
    button.onclick = () => { drawTab(t); $("tab-" + t).focus(); };
    return button;
  }));
  $("machineBody").setAttribute("aria-labelledby", "tab-" + tab);
  $("machineBody").replaceChildren(BUILD[tab](c));  // Only this tab exists: no secret stays in a hidden one.
  $("tab-" + tab).scrollIntoView({ block: "nearest", inline: "nearest" });
  updateMachine();
}
$("machineTabs").onkeydown = (event) => {
  const list = [...$("machineTabs").children], at = list.indexOf(document.activeElement), to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: list.length - 1 }[event.key];
  if (to === undefined || at < 0) return;
  event.preventDefault(); list[(to + list.length) % list.length].click();
};

function updateMachine() {
  if (!opened) return;
  const c = machines.find((m) => m.name === opened.name);
  if (!c) return $("machine").close();
  opened.c = c;
  $("machineState").replaceChildren(badge(state(c, now)));
  opened.update?.(c);
}
$("machineClose").onclick = () => $("machine").close();
$("machine").onclose = () => {
  const name = opened?.name;
  opened = null; $("machineBody").replaceChildren(); placeToasts();
  [...document.querySelectorAll("#list [data-key]")].find((b) => b.dataset.key === name)?.focus({ preventScroll: true });
};
$("machine").onclick = (event) => { if (event.target === $("machine") && !editing()) $("machine").close(); };  // Beside it.

function infoTab() {
  const box = el("div"), list = el("dl"), problems = el("div"), bar = el("div");
  opened.update = (c) => {
    const wrong = issues(c, now), rows = [
      ["Kết nối gần nhất", c.handshake ? ago(Math.max(0, now - c.handshake)) : "Chưa lần nào"], ["IP trong VPN", c.address.replace(/\/32/g, "") || "—"], ["Địa chỉ hiện tại", c.endpoint || "Chưa có"],
      ["Dung lượng", usedText(c) + (c.quota ? "" : ", không giới hạn")], ["Hạn dùng", c.until ? date(c.until) : "Không hạn"], ["Loại", c.agent ? "Cài chương trình, tự kết nối" : "Ứng dụng WireGuard, cần punch"]];
    if (c.offline) rows.push(["Internet qua gateway", "Không ra được. Kiểm tra mạng của gateway."]);
    if (c.direct?.length) rows.push(["Nối thẳng với", c.direct.join(", ")]);
    problems.replaceChildren(...wrong.map(([text, tab]) => {
      const line = el("div", "", "row notice"), button = el("button", "Xử lý", "plain");
      button.type = "button"; button.onclick = () => drawTab(tab); line.append(el("span", text), button);
      return line;
    }));
    redraw(list, rows.flatMap(([a, b]) => [["dt", a], ["dd", b]]), ([tag, text]) => el(tag, text));
    bar.replaceChildren(...(c.quota ? [volumeBar(c)] : []));
  };
  box.append(problems, list, bar);
  return box;
}

function bigButton(title, note, work) {
  const button = el("button", "", "plain");
  button.type = "button"; button.append(el("strong", title), el("span", note)); button.onclick = work;
  return button;
}

function connection(c) {
  const age = Math.max(0, now - c.handshake);
  return online(c, now) ? [`Tự kết nối: đang hoạt động, bắt tay ${ago(age)}.`, "on"] :
    !c.active ? ["Tự kết nối: đang bị khóa, hết hạn hoặc hết dung lượng.", "error"] :
    [`Tự kết nối: đang mất kết nối${c.handshake ? `, lần cuối ${ago(age)}` : ""}. Máy tự nối lại khi bật và có mạng.`, "muted"];
}

function connectTab(c) {
  const box = el("div"), options = el("div", "", "options"), out = el("div"), note = el("p", "", "error");
  note.setAttribute("role", "alert");
  const attempt = (work) => async () => { note.textContent = ""; try { await work(); } catch (e) { note.textContent = e.message; } };
  if (c.agent) {
    const line = el("p");
    line.setAttribute("role", "status");
    opened.update = (fresh) => { const [text, cls] = connection(fresh); if (line.textContent !== text) line.textContent = text; line.className = cls; };
    options.append(bigButton("Tải config", "File .conf, không có khóa", attempt(async () => saveConf(await call("agent-conf", { name: c.name })))));
    box.append(line, el("p", "Máy này tự punch bằng chương trình đã cài, không cần QR hay link punch.", "muted"), options, note,
      el("p", "Khóa riêng chỉ nằm trên máy đó, nên file này để xem hoặc đối chiếu, không dùng để kết nối máy khác.", "muted"));
    return box;
  }
  const lost = "Gateway không lưu khóa của máy này nên không có QR. Máy đang dùng vẫn kết nối bình thường. Cần QR thì mở tab Nâng cao, bấm Cấp QR mới rồi quét lại.";
  const showQr = async () => { const r = await call("qr", { name: c.name }); if (box.isConnected) out.replaceChildren(wireguard(r, false)); };
  const mark = () => qr.setAttribute("aria-expanded", out.hasChildNodes());
  const qr = bigButton("QR", "Bấm để hiện hoặc ẩn", attempt(async () => {
    if (!c.qr) throw new Error(lost);
    if (out.hasChildNodes()) out.replaceChildren(); else await showQr();
    mark();
  }));
  options.append(qr, bigButton("Tải .conf", "Cho máy tính hoặc nhập file", attempt(async () => { if (!c.qr) throw new Error(lost); saveConf(await call("qr", { name: c.name })); })));
  box.append(options, note);
  if (c.punch) {
    const copy = el("button", "Chép link punch", "plain"), row = el("div", "", "buttons");
    options.append(bigButton("Link punch", "Punch ngay trên thiết bị này", () => openPunch(c)));
    copy.type = "button";
    copy.onclick = attempt(async () => {
      const link = call("punch-link", { name: c.name }).then((r) => r.link);
      try { await copyLater(link); } catch { note.textContent = `Hãy chép tay: ${await link}`; return; }
      toast("Đã chép link punch.");
    });
    row.append(copy);
    box.append(row, el("p", "Punch chỉ đúng khi mở trên chính máy cần kết nối, hoặc cùng Wi-Fi với nó. Máy ở nơi khác: chép link gửi sang.", "muted"));
  }
  box.append(out); mark();
  if (!c.qr) note.textContent = lost;
  return box;
}

function configForm(c) {
  const form = el("form"), check = el("input"), label = el("label", "", "check"), dns = el("input"), dnsLabel = el("label", "DNS"), said = el("p", "", "note");
  check.type = "checkbox"; check.checked = c.internet; label.append(check, " Ra Internet qua gateway (0.0.0.0/0)");
  dns.value = c.dns; dns.id = "dns-" + c.name; dnsLabel.htmlFor = dns.id; dns.autocomplete = "off"; said.setAttribute("role", "status");
  form.append(el("h3", "Cấu hình"), label, dnsLabel, dns, el("button", "Lưu"), said);
  form.onsubmit = (event) => submit(event, async () => {
    dns.value = (await call("client", { name: c.name, internet: check.checked, dns: dns.value })).dns;
    return c.app ? "Đã lưu. Máy tự nhận trong một phút." : c.qr ? "Đã lưu, QR và file .conf đã đổi theo. Máy phải quét hoặc nhập lại." : "Đã lưu. Bấm Cấp QR mới rồi quét lại, hoặc tự sửa trong ứng dụng WireGuard.";
  });
  return form;
}

function moreTab(c) {
  const box = el("div");
  const part = (title, text, button) => { const row = el("div", "", "row part"), words = el("div"); words.append(el("strong", title), el("p", text, "muted")); row.append(words, button); return row; };
  if (c.punch || c.app) box.append(configForm(c));
  if (!c.agent) box.append(automatic(c.name, c.qr));
  box.append(el("h3", "Khóa và xóa"));
  if (c.punch) box.append(part("Đổi mã punch", "Dùng khi link punch bị lộ.", action("Đổi mã", "plain", async () => {
    if (!await ask(`Đổi mã punch của ${c.name}?`, "Link cũ và trình duyệt đã nhớ mã cũ không punch được nữa, phải dùng link mới. VPN đang nối không bị ngắt.", "Đổi mã", false)) return;
    await call("new-code", { name: c.name }); await refresh(); toast("Đã đổi mã punch. Hãy gửi link mới.");
  })));
  if (!c.agent) box.append(part("Cấp QR mới", "Dùng khi mất thiết bị hoặc lộ khóa.", action("Cấp QR", "plain", async () => {
    if (!await ask(`Cấp QR mới cho ${c.name}?`, "Khóa cũ hết hiệu lực ngay: máy đang dùng mất VPN và phải quét lại QR. Lệnh cài chưa dùng cũng bị hủy.", "Cấp QR mới")) return;
    await call("new-qr", { name: c.name }); await refresh();
    if (opened?.name === c.name) drawTab("connect");
    toast("Đã cấp QR mới. Bấm QR rồi quét lại trên máy đó.");
  })));
  if (!c.agent && c.qr) box.append(part("Xóa khóa khỏi gateway", "Sau khi đã quét QR, để không ai lấy được khóa từ gateway.", action("Xóa khóa", "plain", async () => {
    if (!await ask(`Xóa khóa của ${c.name} khỏi gateway?`, "Chỉ làm khi máy đã quét QR và kết nối được: máy vẫn dùng bình thường, nhưng không xem lại được QR hay file .conf, và tài khoản chia sẻ của máy này bị xóa. Bản sao lưu đã tải trước đó vẫn còn khóa.", "Xóa khóa")) return;
    await call("forget-key", { name: c.name }); await refresh();
    if (opened?.name === c.name) drawTab("more");
    toast("Đã xóa khóa khỏi gateway.");
  })));
  box.append(part("Xóa máy", "Không hoàn tác được.", action("Xóa", "danger", async () => {
    if (!await ask(`Xóa ${c.name}?`, "Máy mất VPN ngay và khóa của nó bị xóa hẳn. Muốn dùng lại phải thêm mới và cài lại từ đầu.", "Xóa máy")) return;
    await call("remove", { name: c.name }); trail.forget(c.name); if (opened) $("machine").close(); await refresh(); toast(`Đã xóa ${c.name}.`);
  })));
  return box;
}

// Safari copies only within the click itself, so it is handed the text that is still being fetched.
async function copyLater(text) {
  try { await navigator.clipboard.write([new ClipboardItem({ "text/plain": text.then((t) => new Blob([t], { type: "text/plain" })) })]); }
  catch { await navigator.clipboard.writeText(await text); }
}

// Text with a button that copies it.
function copyBox(text) {
  const box = el("div"), button = el("button", "Chép", "plain");
  button.type = "button";
  button.onclick = async () => {
    try { await navigator.clipboard.writeText(text); button.textContent = "Đã chép"; } catch { button.textContent = "Hãy chọn và chép tay"; }
    setTimeout(() => { button.textContent = "Chép"; }, 2000);
  };
  box.append(el("pre", text), button);
  return box;
}

function copyable(title, note, text) {
  const box = el("div");
  box.append(el("h3", title), el("p", note, "muted"), copyBox(text));
  return box;
}

function download(text, path) { const link = el("a", text, "button plain"); link.href = path; link.download = ""; return link; }

function step(title, ...content) { const li = el("li"); li.append(el("strong", title), ...content.map((c) => typeof c === "string" ? el("p", c) : c)); return li; }

function folded(title, ...content) { const box = el("details"); box.append(el("summary", title), ...content); return box; }

const PLACES = { windows: "Windows", docker: "Docker, dùng lệnh", portainer: "Docker, dùng Portainer", linux: "Linux không có Docker" };
let place = "windows", waiting = null;  // waiting: the client whose first automatic connection is shown, {name, note, until}

function showWaiting(clients) {
  if (!waiting) return;
  const c = clients.find((x) => x.name === waiting.name);
  const on = c?.agent && c.handshake;
  const text = on ? "✓ Đã kết nối." : c?.agent ? "Đã cài, đang chờ kết nối…" : Date.now() > waiting.until ? "Lệnh đã hết hạn, hãy lấy lệnh mới." : "Đang chờ máy đó chạy lệnh…";
  if (waiting.note.textContent !== text) { waiting.note.textContent = text; waiting.note.className = on ? "on" : "muted"; }
}

// Where the data lies: a volume that Docker makes, or lht/state below a folder of the user's choice.
let dataRoot = "";
const cleanRoot = () => { const d = dataRoot.trim().replace(/\/+$/, "").replace(/\/lht(\/state)?$/, ""); return /^(\/[A-Za-z0-9._-]+)+$/.test(d) ? d : ""; };
const inFolder = (compose) => cleanRoot() ? compose.trim().replace("- lht-state:/state", `- ${cleanRoot()}/lht/state:/state`).replace(/\n+volumes:\n {2}lht-state:[\s\S]*$/, "") : compose.trim();

function folderField(id, draw) {
  const box = el("div"), label = el("label", "Thư mục lưu dữ liệu (tùy chọn)"), input = el("input"), note = el("p");
  const say = () => {
    const root = cleanRoot(), wrong = dataRoot.trim() && !root;
    note.className = wrong ? "error" : "muted";
    note.textContent = wrong ? "Đường dẫn phải bắt đầu bằng / và không có dấu cách, ví dụ /volume1/docker." :
      root ? `Dữ liệu nằm ở ${root}/lht/state. Phải có thư mục này trước khi Deploy.` : "Để trống: Docker tự tạo volume lht-state, máy nào cũng dùng được.";
  };
  input.id = id; label.htmlFor = id; input.placeholder = "vd: /volume1/docker hoặc /opt"; input.autocomplete = "off"; input.autocapitalize = "none"; input.spellcheck = false; input.value = dataRoot;
  input.oninput = () => { dataRoot = input.value; say(); draw(); };
  say(); box.append(label, input, note);
  return box;
}

const PORTAINER = "Vào Stacks → Add stack, đặt tên lht, chọn Web editor, dán đoạn này rồi bấm Deploy the stack.";
const makeFolder = () => cleanRoot() ? [step("Tạo thư mục lưu dữ liệu", "Chạy lệnh này trên máy đó:", copyBox(`sudo mkdir -p ${cleanRoot()}/lht/state`),
  el("p", "NAS Synology: cũng có thể mở File Station, trong thư mục đó tạo lht, rồi trong lht tạo state.", "muted"))] : [];
const windowsSteps = (r) => [step("Mở PowerShell bằng quyền quản trị", "Bấm Start, gõ PowerShell, bấm chuột phải vào kết quả → Run as administrator."), step("Dán lệnh này rồi bấm Enter", copyBox(r.windows))];
const windowsFile = (r) => folded("Tải file cài thay cho lệnh", el("p", "Giải nén, bấm chuột phải vào Install.cmd → Run as administrator."), download("Tải gói Windows (.zip)", r.windows_file));

function drawTabs(tabs, places, chosen, choose) {
  tabs.replaceChildren(...places.map((p) => {
    const b = el("button", PLACES[p], "plain");
    b.type = "button"; b.setAttribute("aria-pressed", p === chosen);
    b.onclick = () => { choose(p); tabs.children[places.indexOf(p)].focus(); };
    return b;
  }));
}

// Three ways side by side. phone: the QR code data of the client, for the WireGuard app.
function windowsWays(r, phone) {
  const box = el("div"), command = el("ol", "", "steps"), file = el("ol", "", "steps");
  command.append(...windowsSteps(r));
  file.append(step("Tải gói rồi giải nén", download("Tải gói Windows (.zip)", r.windows_file)), step("Bấm chuột phải vào Install.cmd → Run as administrator"));
  box.append(el("p", "Chọn một cách. Lệnh PowerShell và gói .zip cài cùng một chương trình, chạy nền và tự kết nối; cài xong thì QR và file .conf của máy này hết hiệu lực.", "muted"));
  if (phone) {
    const list = el("ol", "", "steps"), app = el("a", "wireguard.com/install"), get = el("button", "Tải file .conf", "plain");
    app.href = "https://www.wireguard.com/install/"; app.target = "_blank"; app.rel = "noopener";
    get.type = "button"; get.onclick = () => saveConf(phone);
    list.append(step("Cài ứng dụng WireGuard cho Windows", app),
      step("Nhập cấu hình", get, el("p", "Trong WireGuard chọn Import tunnel(s) from file, rồi chọn file này. Chưa bấm Activate.")),
      step("Mở link punch trên chính máy đó", "Chờ dòng “Bật WireGuard được rồi”.", copyBox(phone.link)),
      step("Bấm Activate trong vòng 90 giây", "Lần sau cũng vậy: tắt WireGuard, mở link punch, rồi bật lại."));
    box.append(el("h3", "Cách 1: ứng dụng WireGuard và file .conf"), list);
  }
  box.append(el("h3", `Cách ${phone ? 2 : 1}: một lệnh PowerShell, tự kết nối`), command, el("h3", `Cách ${phone ? 3 : 2}: gói .zip, tự kết nối`), file, waiting.note);
  return box;
}

// The steps for one kind of machine, in the order in which they are done.
function clientSteps(r, where, phone) {
  if (where === "windows") return windowsWays(r, phone);
  const list = el("ol", "", "steps"), box = el("div");
  box.append(list);
  box.append(el("p", "Lưu ý: mọi kết nối ra Internet của máy sẽ đi qua gateway. Nếu là VPS, SSH vào bằng IP public sẽ mất, nên chỉ cài khi còn cách vào khác.", "muted"));
  if (where === "portainer") list.append(...makeFolder(), step("Dán vào Portainer", `${PORTAINER} Không cần sửa gì. VPS, NAS và Linux dùng chung đoạn này.`, copyBox(inFolder(r.compose))));
  else list.append(step("Dán lệnh này vào terminal của máy đó", copyBox(where === "linux" ? r.linux : cleanRoot() ? r.docker.replace("| sudo bash", `| sudo LHT_DATA=${cleanRoot()} bash`) : r.docker)));
  if (where === "docker") list.lastChild.append(el("p", "Lệnh tự tạo compose, tải image mới nhất rồi chạy. Cài dở thì chạy lại chính lệnh này.", "muted"));
  list.append(step("Chờ kết nối", waiting.note));
  return box;
}

function installer(r, phone) {
  const box = el("div"), tabs = el("div", "", "buttons tabs"), body = el("div");
  waiting = { name: r.name, note: el("p"), until: r.minutes ? Date.now() + r.minutes * 60000 : Infinity };
  showWaiting([]);
  tabs.setAttribute("role", "group"); tabs.setAttribute("aria-label", "Loại máy");
  const folder = folderField("folder-" + r.name, () => draw());
  const draw = () => { folder.hidden = !["docker", "portainer"].includes(place); drawTabs(tabs, Object.keys(PLACES), place, (p) => { place = p; draw(); }); body.replaceChildren(clientSteps(r, place, phone)); };
  box.append(el("p", "Máy đó thuộc loại nào?"), tabs, folder, body, el("p", "Lệnh không hết hạn, dùng được tới khi máy cài xong. Đừng gửi cho người khác; muốn hủy thì bấm Cấp QR mới.", "muted"));
  draw();
  return box;
}

// The program instead of the WireGuard app: it punches and reconnects by itself.
function automatic(name, stored) {
  const box = el("div"), out = el("div"), note = el("p", "", "error"), get = el("button", "Xem cách cài", "plain");
  get.type = "button";
  get.onclick = async () => {
    get.disabled = true; note.textContent = "";
    try { out.replaceChildren(await install(name, stored ? await call("qr", { name }) : null)); get.hidden = true; } catch (e) { note.textContent = e.message; }
    get.disabled = false;
  };
  box.append(el("h3", "Cài trên máy tính, VPS, NAS"), el("p", "Windows, Docker hoặc Linux. Chương trình LHTunnel tự kết nối, không cần mở link punch.", "muted"), get, note, out);
  return box;
}

const install = async (name, phone) => installer(await call("link", { name, mode: "client", existing: true }), phone);

async function clientResult(r) {
  waiting = null;
  $("result").replaceChildren(el("h3", `Đã tạo ${r.name}`), wireguard(r), el("h3", "Cài trên máy đó"), await install(r.name, r),
    el("p", "Xem lại lúc nào cũng được: trang Client, bấm vào tên máy → Kết nối.", "muted"));
}

// Another gateway is a server of its own: nothing here is registered on this one.
let gatewayPlace = "portainer", gatewayCompose = "";
const newDomain = () => { const d = $("domain").value.trim().toLowerCase().replace(/^https?:\/\/|\/.*$/g, ""); return /^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(d) ? d : ""; };
const outside = (href, text) => { const a = el("a", text); a.href = href; a.target = "_blank"; a.rel = "noopener"; return a; };
const cloudflareStep = (domain) => step("Trỏ tên miền về máy đó trên Cloudflare", "Mở tunnel đang chạy trên máy đó, thêm một public hostname:", outside("https://one.dash.cloudflare.com/", "Mở trang Cloudflare"), el("pre", `Hostname:  ${domain}\nType:      HTTP\nURL:       127.0.0.1:3344`), el("p", "Nếu cloudflared chạy trong Docker thì nó phải dùng network_mode: host.", "muted"));

function drawGateway() {
  const known = newDomain(), domain = known || "punch.example.com", list = el("ol", "", "steps");
  const compose = inFolder(gatewayCompose.replace("punch.example.com", domain)), remember = known ? "" : " Nhớ thay punch.example.com bằng tên miền của bạn.";
  drawTabs($("gatewayTabs"), ["portainer", "docker"], gatewayPlace, (p) => { gatewayPlace = p; drawGateway(); });
  if (gatewayPlace === "portainer") list.append(...makeFolder());
  list.append(gatewayPlace === "portainer" ? step("Dán vào Portainer", `${PORTAINER} VPS và NAS dùng chung đoạn này.${remember}`, copyBox(compose))
    : step("Dán vào terminal của máy đó", remember.trim(), copyBox(`sudo mkdir -p /opt/lht${cleanRoot() ? ` ${cleanRoot()}/lht/state` : ""}\nsudo tee /opt/lht/compose.yml >/dev/null <<'END'\n${compose}\nEND\ncd /opt/lht && sudo docker compose up -d`)));
  list.append(cloudflareStep(domain), step("Cho phép UDP 51888 đi vào, nếu máy có tường lửa", "VPS: tường lửa của nhà cung cấp. NAS Synology: Control Panel → Security → Firewall, chi tiết nằm trong Cài đặt → Tường lửa Synology của gateway mới."));
  list.append(step("Lấy mã cài đặt", "Portainer → Containers → lht → Logs, tìm dòng “Mã cài đặt” và chép 8 số. Hoặc dùng lệnh:", copyBox("sudo docker logs lht 2>&1 | grep 'Mã cài đặt' | tail -1")),
    step("Tạo tài khoản quản trị", `Mở https://${domain}, nhập mã rồi đặt tên đăng nhập và mật khẩu.`),
    step("Thêm máy cho gateway mới", "Làm trên trang của gateway mới, không phải trang này."));
  $("gatewaySteps").replaceChildren(list);
}

async function loadGateway() {
  try { gatewayCompose = gatewayCompose || (await call("gateway-compose")).compose; $("gatewayFolder").replaceChildren(folderField("folderGateway", drawGateway)); drawGateway(); } catch (e) { $("problem").textContent = e.message; }
}
$("domain").oninput = () => { $("gatewayWindows").lastElementChild.replaceChildren(); drawGateway(); };
$("gatewayLink").onclick = async () => {
  const error = $("gatewayWindows").querySelector(".error"), out = $("gatewayWindows").lastElementChild;
  error.textContent = "";
  try {
    if (!newDomain()) throw new Error("Hãy nhập tên miền của gateway mới ở trên.");
    const r = await call("link", { mode: "gateway", domain: newDomain() }), list = el("ol", "", "steps");
    list.append(...windowsSteps(r), cloudflareStep(r.name), step("Tạo tài khoản quản trị", "Mở link mà trình cài in ra; mã đã có sẵn trong đó."));
    out.replaceChildren(list, windowsFile(r), el("p", `Lệnh dùng được trong ${r.minutes} phút.`, "muted"));
  } catch (e) { error.textContent = e.message; }
};

// --- Machines that are switched off. The packet has no answer, so the gateway pings them for five minutes.

let wolMachines = [], wolEdited = "", waking = new Set();  // wolEdited: the MAC address of the machine in the form; waking: entries of the history whose end is not known yet.
const WAKE_SECONDS = 300, WAKE_TIMES = 5;  // As in awake.py.

function wakeResult(h, at) {
  const time = `Lần gửi ${Math.max(1, ...h.places.map((p) => p.times))}/${WAKE_TIMES}`;
  const unsure = h.router ? "Router ở đó tự trả lời ping nên không biết được máy đã bật chưa." : "Chưa nhập IP máy nên không ping được.";
  const ip = h.ip ? ` (${h.ip})` : "";
  return { waiting: [`${time}, đang ping ${h.places.map((p) => p.ping).filter(Boolean).join(", ")} và tự gửi lại nếu chưa lên. Còn khoảng ${Math.max(1, Math.ceil((WAKE_SECONDS - (at - h.at)) / 60))} phút.`, "muted"],
    blind: [`${time}. ${unsure}`, "muted"],
    on: [`Đã bật${ip}, phản hồi sau ${span(h.seconds)}.`, "on"],
    already: [`Máy đang bật sẵn${ip}.`, "on"],
    silent: ["Không thấy phản hồi trong 5 phút. Máy chưa bật, hoặc chặn ping.", "warning"],
    unseen: [`Đã gửi xong. ${unsure}`, "muted"],
    again: ["Đã bấm Bật lần nữa sau đó.", "muted"],
    unknown: ["Gateway khởi động lại nên không kiểm tra tiếp được.", "muted"] }[h.state] || ["", "muted"];
}

const wakePlaces = (h) => "Đã gửi: " + h.places.map((p) => `${p.client ? "mạng của " : ""}${p.to}${p.ip ? ` (${p.ip})` : ""} ${p.times ? `${p.times} lần` : "không gửi được"}`).join(", ") + ".";

function drawWol(r) {
  wolMachines = r.machines;
  const lan = r.networks.join(", ");
  $("wolLan").textContent = `IP tự nhận: ${lan || "gateway không ở trong mạng LAN nào"} (cả mạng LAN) và mạng của các client đang kết nối`;
  for (const h of r.history) {  // Told on whatever page the admin is by now.
    if (h.state === "waiting" || h.state === "blind") waking.add(h.id);
    else if (waking.delete(h.id) && h.state !== "again") toast(`${h.name}: ${wakeResult(h, r.now)[0]}`, h.state === "silent");
  }
  redraw($("wolList"), wolMachines.length ? wolMachines.map((m) => {
    const last = r.history.find((h) => h.mac === m.mac);
    return { name: m.name, mac: m.mac, to: [m.auto ? lan || "mạng của client" : "", ...m.targets].filter(Boolean).join(", "), last: last ? [wakePlaces(last), date(last.at), ...wakeResult(last, r.now)] : null };
  }) : [{ none: true }], (m) => {
    if (m.none) return empty("Chưa có máy nào để bật.", "Thêm máy cần bật", () => editWol());
    const li = el("li"), row = el("div", "", "row wol"), words = el("div"), buttons = el("div", "", "buttons");
    const button = (text, cls, work) => { const b = action(text, cls, work); b.dataset.key = text + m.mac; b.setAttribute("aria-label", `${text} ${m.name}`); return b; };
    words.append(el("strong", m.name), el("p", m.mac, "muted"), el("p", `Gửi tới: ${m.to}`, "muted"));
    buttons.append(button("Bật", "", async () => { await call("wol-wake", { mac: m.mac }); toast(`Đã gửi lệnh bật ${m.name}.`); await loadWol(); }),
      button("Sửa", "plain", () => editWol(wolMachines.find((x) => x.mac === m.mac))),
      button("Xóa", "danger", async () => {
        if (!await ask(`Xóa ${m.name} khỏi danh sách?`, "Trang này không bật được máy đó nữa cho tới khi bạn nhập lại địa chỉ MAC. Máy không bị ảnh hưởng.", "Xóa")) return;
        await call("wol-remove", { mac: m.mac }); if (wolEdited === m.mac) closeWol(); await loadWol(); toast(`Đã xóa ${m.name}.`);
      }));
    row.append(words, buttons); li.append(row);
    if (m.last) li.append(el("p", `${m.last[1]}. ${m.last[0]}`, "muted"), el("p", m.last[2], m.last[3]));
    return li;
  });
  redraw($("wolHistory"), r.history.length ? r.history.map((h) => [h.name, date(h.at), wakePlaces(h), wakeResult(h, r.now)]) : [["none"]], ([name, at, to, result]) => {
    const li = el("li"), top = el("div", "", "row");
    if (!at) return el("li", "Chưa gửi lệnh nào.", "muted");
    top.append(el("strong", name), el("span", at, "muted")); li.append(top, el("p", to, "muted"), el("p", ...result));
    return li;
  });
}

async function loadWol() {
  try { drawWol(await call("wol")); } catch (e) { $("problem").textContent = e.message; }
}

function editWol(m) {  // Without a machine: a new one.
  wolEdited = m?.mac || "";
  $("wolForm").reset(); delete $("wolForm").dataset.dirty; $("wolForm").querySelector(".note").textContent = "";
  $("wolTitle").textContent = m ? `Sửa ${m.name}` : "Thêm máy";
  if (m) { $("wolName").value = m.name; $("wolMac").value = m.mac; $("wolAuto").checked = m.auto; $("wolTargets").value = m.targets.join(", "); }
  $("wolEdit").hidden = false; $("wolEdit").scrollIntoView({ block: "nearest" }); $("wolName").focus({ preventScroll: true });
}
function closeWol() { wolEdited = ""; $("wolForm").reset(); delete $("wolForm").dataset.dirty; $("wolEdit").hidden = true; }
$("wolNew").onclick = () => editWol();
$("wolCancel").onclick = closeWol;

$("wolForm").onsubmit = (event) => submit(event, async () => {
  const name = $("wolName").value.trim();
  await call("wol-save", { name, mac: $("wolMac").value, auto: $("wolAuto").checked, targets: $("wolTargets").value, ...(wolEdited && { old: wolEdited }) });
  closeWol(); await loadWol(); toast(`Đã lưu ${name}.`);
  return "";
});

function phoneResult(r) {
  waiting = null;
  $("result").replaceChildren(el("h3", `Mã QR WireGuard của ${r.name}`), wireguard(r),
    copyable("Link punch", "Mở một lần trên điện thoại để trình duyệt nhớ mã, rồi lưu vào màn hình chính. Mở trang này trước mỗi lần bật WireGuard.", r.link),
    el("p", "Xem lại lúc nào cũng được: trang Client, bấm vào tên máy → Kết nối.", "muted"));
}

async function loadSettings() {
  try {
    const s = await call("settings");
    $("endpoint").value = s.endpoint; $("internet").checked = s.internet; $("dns").value = s.dns;
    $("betweenBox").hidden = s.between === undefined; $("between").checked = s.between !== false;
    drawOtp();
  } catch (e) { $("problem").textContent = e.message; }
}

$("synology").ontoggle = async () => {
  if (!$("synology").open) return;
  try {
    const f = await call("firewall");
    $("fwUdp").textContent = f.udp; $("fwSubnet").textContent = f.subnet; $("fwMask").textContent = f.mask;
  } catch (e) { $("problem").textContent = e.message; }
};

// The file is encrypted and opened here: its password never leaves this browser.
const b64 = (bytes) => { let t = ""; for (const b of new Uint8Array(bytes)) t += String.fromCharCode(b); return btoa(t); };
const unb64 = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));
async function fileKey(phrase, salt, rounds, use) {
  const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(phrase), "PBKDF2", false, ["deriveKey"]);
  return crypto.subtle.deriveKey({ name: "PBKDF2", hash: "SHA-256", salt, iterations: rounds }, base, { name: "AES-GCM", length: 256 }, false, [use]);
}
async function seal(phrase, data) {
  if (!phrase) return JSON.stringify({ format: "lhtunnel-backup", version: 1, plain: data });
  const salt = crypto.getRandomValues(new Uint8Array(16)), iv = crypto.getRandomValues(new Uint8Array(12)), rounds = 600000;
  const secret = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await fileKey(phrase, salt, rounds, "encrypt"), new TextEncoder().encode(JSON.stringify(data)));
  return JSON.stringify({ format: "lhtunnel-backup", version: 1, rounds, salt: b64(salt), iv: b64(iv), data: b64(secret) });
}
async function unseal(phrase, text) {
  let box;
  try { box = JSON.parse(text); } catch { /* Said below. */ }
  if (box?.format === "lhtunnel-backup" && box.version === 1 && box.plain) return box.plain;
  if (box?.format !== "lhtunnel-backup" || box.version !== 1 || !(box.rounds >= 100000 && box.rounds <= 5000000)) throw new Error("Đây không phải file sao lưu của LHTunnel.");
  if (!phrase) throw new Error("File này có mật khẩu. Hãy nhập mật khẩu của file.");
  try {
    const open = await crypto.subtle.decrypt({ name: "AES-GCM", iv: unb64(box.iv) }, await fileKey(phrase, unb64(box.salt), box.rounds, "decrypt"), unb64(box.data));
    return JSON.parse(new TextDecoder().decode(open));
  } catch { throw new Error("Sai mật khẩu của file, hoặc file bị hỏng."); }
}

const restoring = () => $("backup").elements.job.value === "restore";
$("backup").onchange = () => {
  $("backupFile").hidden = !restoring(); $("backupAgain").hidden = restoring();
  $("backupGo").textContent = restoring() ? "Khôi phục" : "Tải bản sao lưu";
};
$("phrase").oninput = () => { $("phraseWarning").hidden = $("phrase").value !== ""; };
$("backup").onsubmit = (event) => submit(event, async () => {
  const phrase = $("phrase").value, login = { otp: $("otp3").value };
  $("otp3").value = "";
  if (!restoring()) {
    if (phrase !== $("phrase2").value) throw new Error("Hai lần nhập mật khẩu của file không giống nhau.");
    const text = await seal(phrase, await call("backup", login)), day = new Date().toISOString().slice(0, 10);
    save(new Blob([text], { type: "application/octet-stream" }), `lhtunnel-${location.hostname}-${day}.lht`);
    event.target.reset(); event.target.onchange(); $("phrase").oninput();
    return phrase ? "Đã tải bản sao lưu. Giữ file và mật khẩu của nó ở hai nơi khác nhau." : "Đã tải bản sao lưu không có mật khẩu. Hãy cất kỹ.";
  }
  const file = $("file").files[0];
  if (!file) throw new Error("Hãy chọn file sao lưu.");
  const data = await unseal(phrase, await file.text()), count = Object.keys(data.clients || {}).length;
  if (!await ask(`Khôi phục ${count} máy?`, `Toàn bộ ${machines.length} máy đang có trên gateway này bị thay bằng máy trong file; máy không có trong file mất VPN. Gateway khởi động lại, VPN ngắt trong giây lát.`, "Khôi phục")) return "";
  await call("restore", { ...login, data });
  event.target.reset(); event.target.onchange(); $("phrase").oninput();
  clearInterval(timer);
  setTimeout(() => location.reload(), 20000);
  return `Đã khôi phục ${count} máy. Gateway đang khởi động lại, trang tự tải lại sau 20 giây.`;
});

function drawOtp() {
  $("otpState").textContent = otpOn ? "Đang bật: đăng nhập cần thêm mã trong ứng dụng." : "Đang tắt. Bật lên thì người biết mật khẩu cũng không vào được nếu không có điện thoại của bạn.";
  $("otpRemindBox").hidden = otpOn;
  $("otpStart").hidden = otpOn || !$("otpScan").hidden;
  $("otpForm").hidden = !otpOn && $("otpScan").hidden;
  $("otpSave").textContent = otpOn ? "Tắt OTP" : "Bật OTP"; $("otpSave").className = otpOn ? "danger" : "";
}

async function startOtp() {
  try {
    const r = await call("otp-new");
    $("otpQr").replaceChildren(image("Mã QR để thêm vào ứng dụng OTP", r.qr)); $("otpSecret").textContent = r.secret;
    $("otpScan").hidden = false; drawOtp(); $("otpPassword").focus({ preventScroll: true });
  } catch (e) { $("problem").textContent = e.message; }
}
$("otpStart").onclick = startOtp;

$("otpForm").onsubmit = (event) => submit(event, async () => {
  const off = otpOn;
  await call(off ? "otp-off" : "otp-on", { password: $("otpPassword").value, otp: $("otpCode").value });
  event.target.reset(); $("otpScan").hidden = true; $("otpQr").replaceChildren(); $("otpSecret").textContent = "";
  await refresh(); drawOtp();
  $("otpState").textContent = off ? "Đã tắt OTP." : "Đã bật OTP. Lần đăng nhập sau cần thêm mã trong ứng dụng.";
  return "";
});

async function submit(event, work) {
  event.preventDefault();
  const note = event.target.querySelector(".note"), button = event.target.querySelector("button");
  note.textContent = ""; button.disabled = true;
  try { note.textContent = await work(); note.className = "note on"; delete event.target.dataset.dirty; } catch (e) { note.textContent = e.message; note.className = "note error"; }
  button.disabled = false;
}

$("settings").onsubmit = (event) => submit(event, async () => {
  const s = await call("settings", { endpoint: $("endpoint").value.trim(), internet: $("internet").checked, dns: $("dns").value, ...($("betweenBox").hidden ? {} : { between: $("between").checked }) });
  $("dns").value = s.dns;
  return "Đã lưu.";
});

$("change").onsubmit = (event) => submit(event, async () => {
  if ($("new").value !== $("again").value) throw new Error("Hai lần nhập mật khẩu mới không giống nhau.");
  $("hint").hidden = true;
  await call("password", { username: $("user2").value.trim(), old: $("old").value, new: $("new").value, otp: $("otp2").value });
  for (const id of ["old", "new", "again", "otp2"]) $(id).value = "";
  return "Đã lưu. Các máy khác phải đăng nhập lại.";
});

$("login").querySelector("form").onsubmit = async (event) => {
  event.preventDefault();
  const error = event.target.querySelector(".error"), button = event.target.querySelector("button");
  error.textContent = ""; button.disabled = true;
  try { await call("login", { username: $("username").value, password: $("password").value, otp: $("otp").value }); $("password").value = $("otp").value = ""; show(true); await refresh(); }
  catch (e) { error.textContent = e.message; $("otp").value = ""; askOtp(); }
  button.disabled = false;
};

$("logout").onclick = async () => { try { await call("logout"); } catch { /* The session is gone already. */ } show(false); };

const newLimits = limitFields("new", 0, 0);
$("limits").append(newLimits.box);

// Adding a machine: first the kind, then its name; the limits are folded away.
const KINDS = { phone: ["Điện thoại", "Tạo mã QR", "Tạo xong có ngay QR để quét bằng ứng dụng WireGuard."],
  client: ["Máy tính, NAS, VPS", "Tạo máy", "Tạo xong có ngay QR, file .conf và lệnh cài cho Windows, Docker, NAS và Linux."] };
let kind = "";

function startAdd(chosen = "") {
  kind = chosen; waiting = null;
  $("result").replaceChildren(); $("addDone").hidden = true;
  $("addKind").hidden = Boolean(kind); $("add").hidden = !kind;
  $("addStep").hidden = false; $("addStep").textContent = kind ? `Bước 2/2: ${KINDS[kind][0]}` : "Bước 1/2: Bạn muốn thêm gì?";
  $("add").reset(); newLimits.clear(); delete $("add").dataset.dirty; $("add").querySelector(".error").textContent = ""; $("addOptions").open = false;
  if (!kind) return;
  $("create").textContent = KINDS[kind][1]; $("about").textContent = KINDS[kind][2]; $("name").focus();
}
$("pickPhone").onclick = () => startAdd("phone");
$("pickClient").onclick = () => startAdd("client");
$("addBack").onclick = $("addMore").onclick = () => startAdd();
$("addOptions").addEventListener("invalid", () => { $("addOptions").open = true; }, true);  // A folded field cannot say what is wrong.

$("add").onsubmit = async (event) => {
  event.preventDefault();
  const error = $("add").querySelector(".error"), chosen = kind;
  error.textContent = ""; $("create").disabled = true;
  try {
    const made = await call("phone", { name: $("name").value.trim(), ...newLimits.values() });
    delete $("add").dataset.dirty; refresh();
    if (kind !== chosen) toast(`Đã tạo ${made.name}.`);  // The user went elsewhere meanwhile.
    else {
      $("add").hidden = $("addStep").hidden = true; $("addDone").hidden = false; toast(`Đã tạo ${made.name}.`);
      await (chosen === "phone" ? phoneResult : clientResult)(made);
    }
  } catch (e) { (kind === chosen && !$("add").hidden ? (error.textContent = e.message) : toast(e.message, true)); }
  $("create").disabled = false;
};

$("first").querySelector("form").onsubmit = (event) => submit(event, async () => {
  if ($("pass1").value !== $("pass2").value) throw new Error("Hai lần nhập mật khẩu không giống nhau.");
  await call("create-password", { code: $("code").value, username: $("user1").value.trim(), password: $("pass1").value });
  const otp = $("wantOtp").checked;
  event.target.reset(); $("first").hidden = $("hint").hidden = true; show(true); await refresh();
  if (otp) { location.hash = "settings"; await startOtp(); $("otpBox").scrollIntoView(); }
  return "";
});

async function begin() {
  const code = location.hash.match(/^#ma=(\d{8})$/);
  if (code) history.replaceState(null, "", "/");
  try {
    const start = await call("first");
    $("loginOtp").hidden = !start.otp;
    if (start.username) { $("username").value = start.username; $("hint").hidden = false; }
    if (start.first) {
      $("first").hidden = false; view();
      if (code) $("code").value = code[1];
      (code ? $("pass1") : $("code")).focus();
      return;
    }
    await call("status"); show(true); refresh();
  } catch { show(false); }
}
begin();
