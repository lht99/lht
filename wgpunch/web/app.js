"use strict";
const $ = (id) => document.getElementById(id);
let timer, otpOn = false, opened = null;  // opened: the client whose details are shown, {name, box}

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
  const name = ["add", "wol", "gateway", "settings"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "clients";
  for (const e of document.querySelectorAll("[data-view]")) e.hidden = e.dataset.view !== name;
  for (const a of document.querySelectorAll("nav a")) a.getAttribute("href") === "/#" + name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  if (name === "settings" && !$("home").hidden) loadSettings();
  if (name === "gateway" && !$("home").hidden) loadGateway();
  if (name === "wol" && !$("home").hidden) loadWol();
}
addEventListener("hashchange", view);

function show(home) {
  $("home").hidden = !home; $("login").hidden = home;
  clearInterval(timer);
  if (home) timer = setInterval(() => document.hidden || refresh(), 5000);
  else { askOtp(); $("result").replaceChildren(); $("wolList").replaceChildren(); opened = waiting = null; $($("username").value ? "password" : "username").focus(); }
  view();
}

// Whether signing in needs a one-time code; it may have changed since the page was loaded.
async function askOtp() {
  try { $("loginOtp").hidden = !(await call("first")).otp; } catch { /* Shown by the next attempt. */ }
}

function size(n) { const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return (i ? n.toFixed(1) : n) + " " + u[i]; }
function ago(s) { return s < 60 ? s + " giây trước" : s < 3600 ? Math.floor(s / 60) + " phút trước" : s < 86400 ? Math.floor(s / 3600) + " giờ trước" : Math.floor(s / 86400) + " ngày trước"; }

async function refresh() {
  try {
    const s = await call("status");
    $("problem").textContent = "";
    otpOn = s.otp; $("changeOtp").hidden = $("backupOtp").hidden = !otpOn;
    if (!$("user2").value) $("user2").value = s.username;
    $("server").textContent = `${s.interface} · ${s.endpoint}`;
    showWaiting(s.clients);
    const items = s.clients.map((c) => {
      const age = Math.max(0, s.now - c.handshake), on = c.handshake && age < 180, open = opened?.name === c.name;
      const li = el("li"), title = el("button", c.name, "name"), state = el("p");
      title.type = "button"; title.dataset.name = c.name; title.setAttribute("aria-expanded", open);
      title.onclick = () => { opened = open ? null : { name: c.name, box: details(c) }; refresh(); };
      state.append(el("span", c.blocked ? "Tạm khóa" : c.spent ? "Hết dung lượng" : !c.active ? "Hết hạn" : c.missing ? "Không có trong WireGuard" : on ? "Đang kết nối" : "Mất kết nối", on ? "on" : "muted"));
      if (c.handshake) state.append(el("span", ` · bắt tay ${ago(age)}`, "muted"));
      if (c.direct?.length) state.append(el("span", ` · nối thẳng với ${c.direct.join(", ")}`, "muted"));
      if (c.until && c.active) state.append(el("span", ` · hạn ${new Date(c.until * 1000).toLocaleString("vi-VN", { dateStyle: "short", timeStyle: "short" })}`, "muted"));
      li.append(title, state, el("p", [c.address, c.endpoint || "chưa có địa chỉ", `đã dùng ${size(c.used)}${c.quota ? ` / ${size(c.quota)}` : ""}`].filter(Boolean).join(" · "), "muted"));
      if (open) li.append(opened.box);
      return li;
    });
    const focus = document.activeElement, inside = focus?.closest("#list") ? focus : null;
    $("list").replaceChildren(...(items.length ? items : [el("li", "Chưa có máy nào.", "muted")]));
    if (inside) (inside.isConnected ? inside : [...document.querySelectorAll("#list .name")].find((b) => b.dataset.name === inside.dataset.name))?.focus({ preventScroll: true });
    return true;
  } catch (e) { $("problem").textContent = e.message; return false; }
}



function action(text, cls, work) {
  const button = el("button", text, cls);
  button.type = "button";
  button.onclick = async () => {
    button.disabled = true; $("problem").textContent = "";
    try { await work(); } catch (e) { $("problem").textContent = e.message; $("problem").scrollIntoView({ block: "nearest" }); }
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

// The same call as the page /punch/<name>, for the device that shows this page.
async function punchHere(name, say) {
  let ip, alive = 0;
  for (let i = 0; i < 30; i++) {
    if (i) await new Promise((done) => setTimeout(done, 3000));
    let res = null, body = {};
    try { res = await fetch("/punch/-/phone", { method: "POST", body: JSON.stringify({ name, ...(ip && { ip }) }) }); body = await res.json(); } catch { /* Said below. */ }
    if (!res) throw new Error("Không nối được tới server. Tắt WireGuard nếu đang bật rồi thử lại.");
    if (!res.ok) {
      if (ip || !body.error?.includes("IPv6")) throw new Error(body.error || "Lỗi HTTP " + res.status);
      // WireGuard needs the IPv4 address of a visitor who came over IPv6.
      try { ip = (await (await fetch("https://api.ipify.org")).text()).trim(); } catch { throw new Error("Không lấy được IPv4 của thiết bị này. Tắt chặn quảng cáo rồi thử lại."); }
      i--; continue;
    }
    alive = body.alive ? alive + 1 : 0;
    if (body.connected || alive > 11) return say(`Đã kết nối (${body.ip}).`, "on");
    say(`Đang punch tới ${body.ip}. Bật WireGuard trên máy đó được rồi.`, "on");
  }
  throw new Error("Chưa kết nối được. Bấm Punch ngay rồi bật WireGuard, hoặc đổi sang Wi-Fi.");
}

function punchBox(c) {
  const box = el("div"), url = `${c.punch}#${c.code}`, link = el("a", url), row = el("div", "", "buttons"), state = el("p"), go = el("button", "Punch ngay"), copy = el("button", "Chép link", "plain");
  const say = (text, cls) => { state.textContent = text; state.className = cls; };
  link.href = `${new URL(c.punch).pathname}#${c.code}`; link.target = "_blank"; link.rel = "noopener"; link.className = "link";
  go.type = copy.type = "button"; state.setAttribute("role", "status");
  go.onclick = async () => {
    go.disabled = true; say("Đang punch…", "muted");
    try { await punchHere(c.name, say); } catch (e) { say(e.message, "error"); }
    go.disabled = false;
  };
  copy.onclick = async () => {
    try { await navigator.clipboard.writeText(url); copy.textContent = "Đã chép"; } catch { copy.textContent = "Hãy chép tay"; }
    setTimeout(() => { copy.textContent = "Chép link"; }, 2000);
  };
  row.append(go, copy);
  box.append(el("h3", "Punch"), link, row, state,
    el("p", "Punch ngay gọi tới mạng của thiết bị bạn đang dùng, nên chỉ đúng khi máy cần nối là thiết bị này hoặc cùng mạng Wi-Fi. Máy ở nơi khác: gửi link để mở trên máy đó, lần sau chỉ cần mở " + new URL(c.punch).pathname + ".", "muted"));
  return box;
}

function details(c) {
  const box = el("div", "", "details"), buttons = el("div", "", "buttons"), code = el("div");
  const showCode = () => call("qr", { name: c.name }).then((r) => code.replaceChildren(wireguard(r)), (e) => code.replaceChildren(el("p", e.message, "error")));
  if (c.punch) {
    box.append(punchBox(c), el("h3", "Mã QR WireGuard"), code);
    if (c.qr) showCode(); else code.append(el("p", "Máy này tạo từ bản cũ nên chưa có QR lưu sẵn. Bấm Cấp QR mới một lần; máy phải quét lại.", "muted"));
  }
  if (c.punch) {
    buttons.append(action("Đổi mã punch", "plain", async () => {
      if (!confirm(`Đổi mã punch của ${c.name}? Các trình duyệt đã nhớ mã cũ phải nhập mã mới. VPN đang nối không bị ngắt.`)) return;
      c.code = (await call("new-code", { name: c.name })).code; opened = { name: c.name, box: details(c) }; await refresh();
    }), action("Cấp QR mới", "plain", async () => {
      if (!confirm(`Cấp mã QR WireGuard mới cho ${c.name}? Khóa cũ hết hiệu lực: máy đang dùng sẽ mất VPN và phải quét lại.`)) return;
      const r = await call("new-qr", { name: c.name });
      c.qr = true; c.code = r.link.split("#")[1]; opened = { name: c.name, box: details(c) }; await refresh();
    }));
  } else if (c.agent) box.append(el("p", "Máy này tự punch bằng chương trình đã cài, không cần link.", "muted"));
  if (c.punch || c.app) {
    const form = el("form"), check = el("input"), label = el("label", "", "check"), dns = el("input"), dnsLabel = el("label", "DNS"), save = el("button", "Lưu"), note = el("p", "", "note");
    check.type = "checkbox"; check.checked = c.internet; label.append(check, " Ra Internet qua gateway (0.0.0.0/0)");
    dns.value = c.dns; dns.id = "dns-" + c.name; dnsLabel.htmlFor = dns.id; dns.autocomplete = "off"; note.setAttribute("role", "status");
    form.append(el("h3", "Cấu hình"), label, dnsLabel, dns, save, note);
    form.onsubmit = (event) => submit(event, async () => {
      const r = await call("client", { name: c.name, internet: check.checked, dns: dns.value });
      dns.value = r.dns;
      if (c.qr) showCode();
      return c.app ? "Đã lưu. Máy tự nhận trong một phút." : c.qr ? "Đã lưu, mã QR ở trên đã đổi theo. Máy phải quét lại." : "Đã lưu. Bấm Cấp QR mới rồi quét lại, hoặc tự sửa trong ứng dụng WireGuard.";
    });
    box.append(form);
  }
  box.append(accessForm(c));
  if (c.qr) box.append(shareForm(c));
  if (!c.agent) box.append(automatic(c.name, c.qr));
  buttons.append(action("Xóa", "danger", async () => {
    if (!confirm(`Xóa ${c.name}? Máy này sẽ mất VPN ngay và phải cài lại nếu muốn dùng tiếp.`)) return;
    await call("remove", { name: c.name }); opened = null; await refresh();
  }));
  box.append(buttons);
  return box;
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
    el("p", "Xem lại lúc nào cũng được: trang Client, bấm vào tên máy.", "muted"));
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

// Machines that are switched off. The packet has no answer, so only the sending can be shown.
function drawWol(machines) {
  $("wolList").replaceChildren(...(machines.length ? machines.map((m) => {
    const li = el("li"), row = el("div", "", "row"), name = el("div"), buttons = el("div", "", "buttons"), note = el("p"), on = el("button", "Bật"), off = el("button", "Xóa", "danger");
    on.type = off.type = "button"; on.setAttribute("aria-label", `Bật ${m.name}`); off.setAttribute("aria-label", `Xóa ${m.name}`); note.setAttribute("role", "status");
    const run = (button, work) => async () => {
      button.disabled = true; note.textContent = "";
      try { note.textContent = await work(); note.className = "on"; } catch (e) { note.textContent = e.message; note.className = "error"; }
      button.disabled = false;
    };
    on.onclick = run(on, async () => {
      const r = await call("wol-wake", { mac: m.mac });
      return [r.networks.length ? `Đã gửi vào mạng LAN của gateway (${r.networks.join(", ")}).` : "Gateway không ở trong mạng LAN.",
        r.clients.length ? `Mạng của ${r.clients.join(", ")}: gửi trong 20 giây.` : "", "Máy cần khoảng một phút để khởi động."].filter(Boolean).join(" ");
    });
    off.onclick = run(off, async () => {
      if (confirm(`Xóa ${m.name} khỏi danh sách?`)) drawWol((await call("wol-remove", { mac: m.mac })).machines);
      return "";
    });
    name.append(el("strong", m.name), el("p", m.mac, "muted"));
    buttons.append(on, off); row.append(name, buttons); li.append(row, note);
    return li;
  }) : [el("li", "Chưa có máy nào. Thêm máy ở bên dưới.", "muted")]));
}

async function loadWol() {
  try { drawWol((await call("wol")).machines); } catch (e) { $("problem").textContent = e.message; }
}

$("wolForm").onsubmit = (event) => submit(event, async () => {
  const name = $("wolName").value.trim();
  drawWol((await call("wol-save", { name, mac: $("wolMac").value })).machines);
  event.target.reset();
  return `Đã lưu ${name}.`;
});

function phoneResult(r) {
  waiting = null;
  $("result").replaceChildren(el("h3", `Mã QR WireGuard của ${r.name}`), wireguard(r),
    copyable("Link punch", "Mở một lần trên điện thoại để trình duyệt nhớ mã, rồi lưu vào màn hình chính. Mở trang này trước mỗi lần bật WireGuard.", r.link),
    el("p", "Xem lại lúc nào cũng được: trang Client, bấm vào tên máy.", "muted"));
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
  if (!confirm(`Khôi phục ${count} máy? Toàn bộ máy đang có trên gateway này sẽ bị thay thế, và VPN ngắt trong giây lát.`)) return "";
  await call("restore", { ...login, data });
  event.target.reset(); event.target.onchange(); $("phrase").oninput();
  clearInterval(timer);
  setTimeout(() => location.reload(), 20000);
  return `Đã khôi phục ${count} máy. Gateway đang khởi động lại, trang tự tải lại sau 20 giây.`;
});

function drawOtp() {
  $("otpState").textContent = otpOn ? "Đang bật: đăng nhập cần thêm mã trong ứng dụng." : "Đang tắt. Bật lên thì người biết mật khẩu cũng không vào được nếu không có điện thoại của bạn.";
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
  try { note.textContent = await work(); note.className = "note on"; } catch (e) { note.textContent = e.message; note.className = "note error"; }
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

const ABOUT = {
  phone: "",
  client: "Cấp cho một máy quyền dùng VPN của gateway này. Tạo xong có ngay QR, file .conf và cách dùng trên Windows; Docker, NAS và Linux.",
};
const CREATE = { phone: "Tạo mã QR", client: "Tạo client" };

function kindChanged() {
  const kind = $("add").elements.kind.value;
  $("about").textContent = ABOUT[kind]; $("create").textContent = CREATE[kind];
}
$("add").onchange = (event) => {
  if (event.target.name !== "kind") return;
  waiting = null; $("result").replaceChildren(); kindChanged();
};
kindChanged();

$("add").onsubmit = async (event) => {
  event.preventDefault();
  const form = event.target, error = form.querySelector(".error"), button = form.querySelector("button");
  const name = $("name").value.trim(), kind = form.elements.kind.value;
  error.textContent = ""; button.disabled = true;
  try {
    await (kind === "phone" ? phoneResult : clientResult)(await call("phone", { name, ...newLimits.values() }));
    $("name").value = ""; newLimits.clear(); $("result").scrollIntoView({ block: "start" }); await refresh();
  } catch (e) { error.textContent = e.message; }
  button.disabled = false;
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
