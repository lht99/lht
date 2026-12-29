# LHTunnel

**VPN WireGuard của riêng bạn, chạy bằng một container Docker. Đa số trường hợp không cần mở port trên router.**

Vào mạng nhà từ xa hoặc ra Internet qua VPS của bạn. Điện thoại quét QR; Windows, VPS, NAS và Linux dán một lệnh. Mọi việc làm trên trang quản trị tiếng Việt.

## Có gì

- **Thêm máy nhanh:** tạo xong có ngay QR, file `.conf` và lệnh cài.
- **Kết nối đi thẳng:** Cloudflare Tunnel chỉ giúp hai bên biết địa chỉ của nhau, dữ liệu VPN không qua Cloudflare.
- **Tự nối lại:** máy cài bằng lệnh tự kết nối. Điện thoại mở link punch rồi bật WireGuard, trang báo luôn IP public cũ và mới.
- **Quản lý từng máy:** hạn dùng, dung lượng, tạm khóa, chia sẻ cho người khác.
- **Bật máy từ xa (WOL):** bấm một nút, gateway gửi lệnh vào LAN, IP WAN hoặc tên miền DDNS, ping và báo khi máy đã lên. Có lịch sử gửi.
- **An toàn hơn:** mật khẩu kèm mã OTP, sao lưu có mã hóa, trang quản trị chỉ nghe ở `127.0.0.1`.

## Cài trong 5 phút

**Cần có:**

- VPS, NAS hoặc máy Linux có Docker và WireGuard trong kernel. Docker Desktop trên Windows và Mac không dùng được.
- Một Cloudflare Tunnel đang chạy trên máy đó. cloudflared chạy trong Docker thì phải dùng `network_mode: host`.
- Một tên miền, ví dụ `vpn.example.com`.

**1. Dán vào Portainer** (Stacks → Add stack → tên `lht` → Web editor), đổi `vpn.example.com` thành tên miền của bạn, bấm Deploy:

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

Không có Portainer: lưu đoạn trên thành `/opt/lht/compose.yml`, rồi chạy `cd /opt/lht && sudo docker compose up -d`.

**2. Trong Cloudflare Tunnel**, thêm hostname `vpn.example.com` → **HTTP** → `127.0.0.1:3344`.

**3. Mở Logs** của container `lht`, chép **mã cài đặt** 8 số.

**4. Mở `https://vpn.example.com`**, nhập mã, đặt tên đăng nhập và mật khẩu.

**5. Bấm Thêm máy** và làm theo trang.

Không kết nối được? Cho phép **UDP 51888** vào máy chủ, hoặc thử Wi-Fi thay cho 4G.

## Cài client bằng Docker

Dùng chung image này. Trên trang quản trị, bấm **Thêm máy → Máy tính, NAS, VPS**, chọn Docker: trang đưa sẵn lệnh hoặc đoạn compose đã điền, chỉ cần dán.

**Cẩn thận với VPS:** mọi kết nối của máy sẽ đi qua gateway và SSH bằng IP public sẽ mất. Chỉ cài khi còn cách vào khác.

## Nâng cấp

Portainer: mở stack → **Update the stack**, bật **Re-pull image**. Dòng lệnh: `sudo docker compose pull && sudo docker compose up -d`.

**Giữ nguyên dòng `volumes` đang có.** Máy, khóa và cấu hình không đổi. Số phiên bản đang chạy hiện ở trang Tổng quan.

## Tag

- `latest`: bản mới nhất, nên dùng.
- `1.7.5`, `1.7.4`…: cố định một bản.

Chạy trên Intel/AMD (`linux/amd64`) và ARM 64-bit (`linux/arm64`). Cũng có ở `ghcr.io/lht99/lhtpunch`.

## Liên kết

[Hướng dẫn đầy đủ](https://github.com/lht99/lhtpunch#readme) · [NAS Synology, sao lưu, các biến](https://github.com/lht99/lhtpunch/blob/main/HUONG-DAN-DOCKER.md) · [Có gì mới](https://github.com/lht99/lhtpunch/releases) · [Báo lỗi](https://github.com/lht99/lhtpunch/issues) · Giấy phép MIT

---

**English:** Self-hosted WireGuard VPN in one Docker container, for machines behind NAT. A Cloudflare Tunnel only tells the gateway the public IP of a client; VPN traffic goes direct. Web admin page (in Vietnamese), QR codes, limits per machine, Wake-on-LAN.
