"use strict";
const $ = (id) => document.getElementById(id);

$("enter").querySelector("form").onsubmit = async (event) => {
  event.preventDefault();
  const error = event.target.querySelector(".error"), button = event.target.querySelector("button");
  error.textContent = ""; button.disabled = true;
  try {
    let res, r;
    try {
      res = await fetch("/punch/-/share", { method: "POST", body: JSON.stringify({ user: $("user").value, password: $("password").value }) });
      r = await res.json();
    } catch { throw new Error("Không nối được tới server. Kiểm tra mạng rồi thử lại."); }
    if (!res.ok) throw new Error(r.error || "Lỗi HTTP " + res.status);
    const first = el("section"), second = el("section"), open = el("a", "Mở trang punch", "button");
    open.href = new URL(r.link).pathname;
    first.append(el("h2", "1. Thêm vào ứng dụng WireGuard"), wireguard(r), el("p", "Đang mở trên chính điện thoại này thì không quét được: bấm Tải file .conf, rồi trong ứng dụng WireGuard bấm + → Create from file or archive.", "muted"));
    if (r.until) first.prepend(el("p", `Dùng được tới ${new Date(r.until * 1000).toLocaleString("vi-VN", { dateStyle: "short", timeStyle: "short" })}.`));
    const gb = (n) => (n / 1024 ** 3).toFixed(n < 1024 ** 3 ? 2 : 1) + " GB";
    if (r.quota) first.prepend(el("p", `Dung lượng: đã dùng ${gb(r.used)} trong ${gb(r.quota)}.`));
    second.append(el("h2", "2. Mỗi lần kết nối"), el("p", "Tắt WireGuard, mở trang punch, chờ dòng “Bật WireGuard được rồi” rồi bật lại. Nên lưu trang punch vào màn hình chính."), open);
    $("shown").replaceChildren(first, second);
    $("enter").hidden = true; $("password").value = "";
  } catch (e) { error.textContent = e.message; }
  button.disabled = false;
};
