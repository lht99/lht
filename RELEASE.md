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

**Phát hiện mất kết nối bằng ping:** máy cài LHTunnel (Docker, Linux, Windows) ping song song gateway và Internet.

- Gateway không trả lời khoảng 15 giây thì tự nối lại ngay (trước phải chờ gần 3 phút).
- Gateway trả lời nhưng không có Internet thì báo trong log, trên trang client Windows và ở chi tiết máy trên trang quản trị. Máy không tự ra mạng ngoài VPN, nên không lộ IP thật.
- Gateway chặn ping (Windows thường chặn) thì hoạt động như bản trước.

Bản 1.7.5: chuyển về gateway nhanh hơn khi hai máy mất đường nối thẳng, khoảng 20 giây.

Cập nhật gateway và các máy cài LHTunnel để có tính năng này. Máy, khóa và link cũ không đổi.

Hướng dẫn đầy đủ: [README](https://github.com/lht99/lhtpunch#readme)
