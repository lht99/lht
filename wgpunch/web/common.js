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


