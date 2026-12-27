"use strict";
const $ = (id) => document.getElementById(id);
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text) e.textContent = text; if (cls) e.className = cls; return e; };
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
  const name = ["add", "settings"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "clients";
  for (const e of document.querySelectorAll("[data-view]")) e.hidden = e.dataset.view !== name;
  for (const a of document.querySelectorAll("nav a")) a.getAttribute("href") === "/#" + name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  if (name === "settings" && !$("home").hidden) loadSettings();
}
addEventListener("hashchange", view);

function show(home) {
  $("home").hidden = !home; $("login").hidden = home;
  clearInterval(timer);
  if (home) timer = setInterval(() => document.hidden || refresh(), 5000);
  else { askOtp(); $("result").replaceChildren(); opened = null; $($("username").value ? "password" : "username").focus(); }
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
    otpOn = s.otp; $("changeOtp").hidden = !otpOn;
    if (!$("user2").value) $("user2").value = s.username;
    $("server").textContent = `${s.interface} · ${s.endpoint}`;
    const items = s.clients.map((c) => {
      const age = Math.max(0, s.now - c.handshake), on = c.handshake && age < 180, open = opened?.name === c.name;
      const li = el("li"), title = el("button", c.name, "name"), state = el("p");
      title.type = "button"; title.dataset.name = c.name; title.setAttribute("aria-expanded", open);
      title.onclick = () => { opened = open ? null : { name: c.name, box: details(c) }; refresh(); };
      state.append(el("span", c.missing ? "Không có trong WireGuard" : on ? "Đang kết nối" : "Mất kết nối", on ? "on" : "muted"));
      if (c.handshake) state.append(el("span", ` · bắt tay ${ago(age)}`, "muted"));
      li.append(title, state, el("p", [c.address, c.endpoint || "chưa có địa chỉ", `nhận ${size(c.rx)}, gửi ${size(c.tx)}`].filter(Boolean).join(" · "), "muted"));
      if (open) li.append(opened.box);
      return li;
    });
    const focus = document.activeElement, inside = focus?.closest("#list") ? focus : null;
    $("list").replaceChildren(...(items.length ? items : [el("li", "Chưa có máy nào.", "muted")]));
    if (inside) (inside.isConnected ? inside : [...document.querySelectorAll("#list .name")].find((b) => b.dataset.name === inside.dataset.name))?.focus({ preventScroll: true });
    return true;
  } catch (e) { $("problem").textContent = e.message; return false; }
}

function image(alt, svg) { const img = el("img"); img.alt = alt; img.src = "data:image/svg+xml," + encodeURIComponent(svg); return img; }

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

function save(blob, name) {
  const link = el("a"), url = URL.createObjectURL(blob);
  link.href = url; link.download = name; document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

async function savePicture(img, name) {
  await img.decode();
  const canvas = el("canvas"), size = 1024;
  canvas.width = canvas.height = size;
  const paper = canvas.getContext("2d");
  paper.imageSmoothingEnabled = false; paper.fillStyle = "#fff"; paper.fillRect(0, 0, size, size); paper.drawImage(img, 0, 0, size, size);
  const blob = await new Promise((done) => canvas.toBlob(done, "image/png"));
  if (!blob) throw new Error("Trình duyệt không tạo được ảnh. Hãy chụp màn hình mã QR.");
  save(blob, name);
}

// The QR code of WireGuard with its downloads, drawn on request.
function wireguard(r) {
  const box = el("div"), img = image(`Mã QR WireGuard của ${r.name}`, r.qr), row = el("div", "", "buttons"), more = el("details");
  row.append(action("Tải ảnh QR", "plain", () => savePicture(img, `wireguard-${r.name}.png`)),
    action("Tải file .conf", "plain", () => save(new Blob([r.conf], { type: "application/octet-stream" }), `${r.name.slice(0, 15)}.conf`)));
  more.append(el("summary", "Xem cấu hình dạng chữ"), el("pre", r.conf));
  box.append(el("p", "Quét bằng ứng dụng WireGuard: + → Scan from QR code. Mã chứa khóa bí mật, đừng gửi cho người khác.", "muted"), img, row, more);
  return box;
}

function details(c) {
  const box = el("div", "", "details"), buttons = el("div", "", "buttons"), code = el("div");
  const showCode = () => call("qr", { name: c.name }).then((r) => code.replaceChildren(wireguard(r)), (e) => code.replaceChildren(el("p", e.message, "error")));
  if (c.punch) {
    box.append(el("h3", "Mã QR WireGuard"), code);
    if (c.qr) showCode(); else code.append(el("p", "Máy này tạo từ bản cũ nên chưa có QR lưu sẵn. Bấm Cấp QR mới một lần; máy phải quét lại.", "muted"));
  }
  if (c.punch) {
    const open = el("a", "Mở trang punch", "button");
    open.href = new URL(c.punch).pathname;
    box.append(copyable("Link punch", `Mở một lần trên máy đó để trình duyệt nhớ mã (${c.code}). Sau này chỉ cần mở ${new URL(c.punch).pathname}.`, `${c.punch}#${c.code}`));
    buttons.append(open, action("Đổi mã punch", "plain", async () => {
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
  buttons.append(action("Xóa", "danger", async () => {
    if (!confirm(`Xóa ${c.name}? Máy này sẽ mất VPN ngay và phải cài lại nếu muốn dùng tiếp.`)) return;
    await call("remove", { name: c.name }); opened = null; await refresh();
  }));
  box.append(buttons);
  return box;
}

function copyable(title, note, text) {
  const box = el("div"), button = el("button", "Chép", "plain");
  button.type = "button";
  button.onclick = async () => {
    try { await navigator.clipboard.writeText(text); button.textContent = "Đã chép"; } catch { button.textContent = "Hãy chọn và chép tay"; }
    setTimeout(() => { button.textContent = "Chép"; }, 2000);
  };
  box.append(el("h3", title), el("p", note, "muted"), el("pre", text), button);
  return box;
}

function download(text, path) { const link = el("a", text, "button plain"); link.href = path; link.download = ""; return link; }

function exported(r) {
  const gateway = r.mode === "gateway", parts = [];
  parts.push(el("p", gateway ? `Config gateway cho ${r.name}. Dùng được trong ${r.minutes} phút.` : `Config client cho máy ${r.name}. Chọn một cách cài, dùng được một lần trong ${r.minutes} phút.`));
  parts.push(copyable("Windows", "Mở PowerShell bằng Run as administrator, dán lệnh.", r.windows),
    download("Hoặc tải gói Windows (.zip)", r.windows_file), el("p", "Giải nén, bấm chuột phải Install.cmd → Run as administrator.", "muted"),
    copyable("Docker (VPS, NAS, Linux)", "Dán vào terminal của máy đó.", r.docker), download("Hoặc tải gói Docker (.tar.gz)", r.docker_file));
  if (r.env) parts.push(copyable("Mã cài cho compose, Portainer", "Thay hai dòng này trong compose.client.yml khi dùng image đã phát hành.", r.env));
  if (r.linux) parts.push(copyable("Linux không dùng Docker", "Dán vào terminal.", r.linux));
  if (gateway) parts.push(el("h3", "Sau khi cài"), el("p", `Trong tunnel Cloudflare của máy đó, thêm hostname ${r.name}, loại HTTP, địa chỉ 127.0.0.1:3344. Rồi mở link trình cài in ra để tạo mật khẩu.`));
  $("result").replaceChildren(...parts);
}

function phoneResult(r) {
  $("result").replaceChildren(el("h3", `Mã QR WireGuard của ${r.name}`), wireguard(r),
    copyable("Link punch", "Mở một lần trên điện thoại để trình duyệt nhớ mã, rồi lưu vào màn hình chính. Mở trang này trước mỗi lần bật WireGuard.", r.link),
    el("p", "Xem lại lúc nào cũng được: trang Client, bấm vào tên máy.", "muted"));
}

async function loadSettings() {
  try {
    const s = await call("settings");
    $("endpoint").value = s.endpoint; $("internet").checked = s.internet; $("dns").value = s.dns;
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
  const s = await call("settings", { endpoint: $("endpoint").value.trim(), internet: $("internet").checked, dns: $("dns").value });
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

const ABOUT = {
  phone: "Quét QR bằng ứng dụng WireGuard, đi Internet qua gateway này.",
  client: "Máy chỉ kết nối tới gateway này và đi Internet qua nó, không chia sẻ mạng của mình.",
  gateway: "Máy nhận client và chia sẻ Internet, có trang quản trị riêng. Cần một hostname riêng trên Cloudflare Tunnel.",
};

function kindChanged() {
  const kind = $("add").elements.kind.value, gateway = kind === "gateway";
  $("about").textContent = ABOUT[kind];
  $("forName").hidden = $("name").disabled = gateway;
  $("forDomain").hidden = $("domain").disabled = !gateway;
}
$("add").onchange = kindChanged;
kindChanged();

$("add").onsubmit = async (event) => {
  event.preventDefault();
  const form = event.target, error = form.querySelector(".error"), button = form.querySelector("button");
  const name = $("name").value.trim(), kind = form.elements.kind.value;
  error.textContent = ""; button.disabled = true;
  try {
    if (kind === "phone") phoneResult(await call("phone", { name }));
    else exported(await call("link", kind === "client" ? { name, mode: kind } : { mode: kind, domain: $("domain").value }));
    $("name").value = ""; await refresh();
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
