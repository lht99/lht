**VPN WireGuard cho nhà bạn, chạy bằng một container Docker, không cần mở port trên router trong đa số trường hợp.**
Điện thoại quét QR; Windows, VPS và NAS dán một lệnh. Cloudflare Tunnel chỉ giúp hai bên tìm thấy nhau, dữ liệu đi thẳng.

## Cài trong 5 phút

**Cần có:** VPS, NAS hoặc máy Linux có Docker; một Cloudflare Tunnel đang chạy trên máy đó; một tên miền, ví dụ `vpn.example.com`.

**1. Dán vào Portainer** (Stacks → Add stack → Web editor), đổi `vpn.example.com` thành tên miền của bạn, bấm Deploy:

```yaml
services:
  lht:
    image: lht99/lhtpunch:latest
    pull_policy: always
    container_name: lht
    network_mode: host
    restart: unless-stopped
    read_only: true
    cap_drop: [ALL]
    cap_add: [NET_ADMIN, NET_RAW]
    security_opt:
      - no-new-privileges:true
    stop_grace_period: 15s
    logging:
      driver: json-file
      options: {max-size: "10m", max-file: "3"}
    tmpfs:
      - /tmp
      - /run
    volumes:
      - lht-state:/state
    environment:
      WG_MODE: "gateway"
      DOMAIN: "vpn.example.com"

volumes:
  lht-state:
    name: lht-state
```

**2. Trong Cloudflare Tunnel**, thêm hostname `vpn.example.com` → **HTTP** → `127.0.0.1:3344`.

**3. Mở Logs** của container `lht`, chép **mã cài đặt** 8 số.

**4. Mở `https://vpn.example.com`**, nhập mã, đặt mật khẩu. Xong.

**5. Bấm Thêm máy.** Điện thoại: quét QR. Máy tính, VPS, NAS: làm theo từng bước trên trang.

Không kết nối được? Cho phép **UDP 51888** vào máy chủ, hoặc thử Wi-Fi thay cho 4G.

## Đang dùng bản cũ?

Đặt `image: lht99/lhtpunch:latest`, **giữ nguyên dòng `volumes` đang có**, rồi Update the stack và bật Re-pull image. Máy, khóa và cấu hình không đổi.

## Mới trong bản này

- Một compose dùng chung cho VPS, NAS và Linux; có thể chọn thư mục lưu dữ liệu riêng.
- Nút **Punch ngay** và link punch ở đầu chi tiết client; trang Hướng dẫn có sẵn link của từng máy khi đã đăng nhập.
- Lệnh cài client không hết hạn, dùng được tới khi cài xong; cài dở thì chạy lại được.
- Để trống tên máy thì tự đặt theo IP VPN, ví dụ `lht_tunnel_3`.
- Sao lưu và khôi phục không hỏi mật khẩu trang quản lý; mật khẩu của file là tùy chọn.
- Giới hạn số lần gọi theo IP, và thêm bộ test tấn công, test cài thật trên Windows.

Hướng dẫn đầy đủ: [README](https://github.com/lht99/lhtpunch#readme)
