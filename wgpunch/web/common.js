"use strict";
// Shared by the admin page and the page for guests.
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text) e.textContent = text; if (cls) e.className = cls; return e; };

function image(alt, svg) { const img = el("img"); img.alt = alt; img.src = "data:image/svg+xml," + encodeURIComponent(svg); return img; }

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

const saveConf = (r) => save(new Blob([r.conf], { type: "application/octet-stream" }), `${r.name.slice(0, 15)}.conf`);

// The QR code of WireGuard with its downloads, drawn on request.
function wireguard(r, file = true) {  // file: with a button for the .conf file
  const box = el("div"), img = image(`Mã QR WireGuard của ${r.name}`, r.qr), row = el("div", "", "buttons"), more = el("details"), note = el("p", "", "error");
  const button = (text, work) => {
    const b = el("button", text, "plain");
    b.type = "button";
    b.onclick = async () => { try { await work(); } catch (e) { note.textContent = e.message; } };
    return b;
  };
  row.append(button("Tải ảnh QR", () => savePicture(img, `wireguard-${r.name}.png`)),
    ...(file ? [button("Tải file .conf", () => saveConf(r))] : []));
  more.append(el("summary", "Xem cấu hình dạng chữ"), el("pre", r.conf));
  box.append(el("p", "Quét bằng ứng dụng WireGuard: + → Scan from QR code. Mã chứa khóa bí mật, đừng gửi cho người khác.", "muted"), img, row, note, more);
  return box;
}

// WireGuard needs the IPv4 address of a visitor who came over IPv6.
async function ownIpv4() {
  try { return (await (await fetch("https://api.ipify.org")).text()).trim(); }
  catch { throw new Error("Không lấy được IPv4 của thiết bị này. Tắt chặn quảng cáo hoặc iCloud Private Relay rồi thử lại."); }
}

// The public IP of the last punch that worked, for each machine and in this browser only: {name: {ip, at, vpn}}.
// The admin page and the page /punch/<name> both use it. Without storage (private mode) there is no history and the punch still works.
const trail = (() => {
  const KEY = "punches", MACHINE = "machine", KEEP = 5 * 60000;
  let last = "";       // The machine punched last, also where nothing can be stored.
  let called = null;   // {name, ip, at}: where the gateway was told to call. Once WireGuard is on, the page itself only shows the IP of the gateway.
  let success = null;  // What was shown for the last success on this page.

  function load() {  // null: no storage.
    try { const all = JSON.parse(localStorage.getItem(KEY) || "{}"); return all && typeof all === "object" ? all : {}; }
    catch (e) { return e instanceof SyntaxError ? {} : null; }
  }
  function store(all) { try { localStorage.setItem(KEY, JSON.stringify(all)); } catch { /* Private mode. */ } }

  // By name, VPN address or the last number of it, as the server finds it: the address of the page may have any of them.
  function known(who) {
    const all = load(), list = Object.entries(all || {}).filter(([, p]) => typeof p?.ip === "string" && p.at > 0).map(([name, p]) => ({ name, vpn: "", ...p }));
    const old = list.find((p) => p.name === who) || list.find((p) => p.name.toLowerCase() === who.toLowerCase()) || list.find((p) => p.vpn === who || (p.vpn && p.vpn.split(".").pop() === who)) || null;
    return { name: old?.name || who, vpn: old?.vpn || "", old, ip: "", history: Boolean(all) };
  }

  return {
    known,
    last() { try { return localStorage.getItem(MACHINE) || last; } catch { return last; } },
    remember(name) { last = name; try { localStorage.setItem(MACHINE, name); } catch { /* Private mode. */ } },
    forget(name) { const all = load(); if (all?.[name]) { delete all[name]; store(all); } },
    // back: the page only came to the front again, so what it showed still counts.
    start(who, back = false) { if (!back) success = null; return success || known(who); },
    // For every answer of /phone. done: the machine is really connected; only then something is stored.
    answer(r, done) {
      const at = Date.now(), base = { ...known(r.name), name: r.name, vpn: r.vpn || "" };
      if (!r.via_gateway) called = { name: r.name, ip: r.ip, at };
      else if (called && (called.name !== r.name || at - called.at > KEEP)) called = null;
      if (!called) return success?.name === r.name ? success : { ...base, through: true };
      const seen = { ...base, ip: called.ip };
      if (success?.name === r.name && success.ip === seen.ip) seen.old = success.old;
      if (!done) return seen;
      const all = load();
      if (all) {
        for (const name of Object.keys(all)) if (name !== r.name && all[name]?.vpn === seen.vpn) delete all[name];  // The address has a new owner.
        store({ ...all, [r.name]: { ip: seen.ip, at, vpn: seen.vpn } });
      }
      success = seen; called = null;
      return seen;
    },
    verdict(p) {
      if (p.through) return "IP đang thấy là của gateway: đang đi qua VPN, hoặc ở cùng mạng với gateway. Không so sánh và không lưu IP này.";
      if (!p.history || !p.ip) return "";
      return !p.old ? "Lần punch đầu tiên trên trình duyệt này" : p.old.ip === p.ip ? "IP public không đổi" : "IP public đã đổi";
    },
    draw(p, verdict = trail.verdict(p)) {
      const box = el("div"), list = el("dl"), row = (a, b) => list.append(el("dt", a), el("dd", b));
      if (p.old) row("IP cũ", `${p.old.ip} · ${new Date(p.old.at).toLocaleString("vi-VN", { dateStyle: "short", timeStyle: "short" })}`);
      if (p.ip) row(p.old ? "→ IP mới" : "IP public", p.ip);
      if (p.vpn) row("IP VPN", `${p.vpn} (không đổi)`);
      if (verdict) box.append(el("p", verdict, p.ip && p.old && p.ip !== p.old.ip ? "warning" : ""));
      if (list.children.length) box.append(list);
      return box;
    },
  };
})();
