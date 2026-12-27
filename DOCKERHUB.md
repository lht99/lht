# LHTunnel

WireGuard cho máy nằm sau NAT, không cần mở port trên router. Cloudflare Tunnel chỉ cho gateway biết IP public của client để punch;
dữ liệu VPN đi thẳng giữa hai máy.

- **Gateway** (mặc định): nhận client, chia sẻ Internet, có trang quản trị, cấp QR cho điện thoại.
- **Client**: đưa toàn bộ mạng của máy qua gateway.
- Chạy trên `linux/amd64` và `linux/arm64`. Cần Linux có WireGuard trong kernel.

*WireGuard gateway and client for machines behind NAT. A Cloudflare Tunnel only reveals the public IP of a client; VPN traffic goes direct.*

## Gateway

Dán vào Portainer (Stacks → Web editor) hoặc lưu thành `compose.yml`, sửa `DOMAIN`:

```yaml
services:
  lht:
    image: lht99/lhtpunch:latest
    container_name: lht
    network_mode: host
    restart: unless-stopped
    read_only: true
    cap_drop: [ALL]
    cap_add: [NET_ADMIN, NET_RAW]
    security_opt:
      - no-new-privileges:true
    tmpfs:
      - /tmp
      - /run
    volumes:
      - /opt/lht/state:/state
    environment:
      WG_MODE: "gateway"
      DOMAIN: "punch.example.com"
```

1. Trong Cloudflare Tunnel của máy đó, trỏ `DOMAIN` tới HTTP `127.0.0.1:3344`.
2. Lấy mã trong log: `docker logs lht`
3. Mở tên miền, nhập mã và tạo mật khẩu quản trị.

## Client

Trên trang quản trị: **Thêm máy** → client. Dùng compose ở trên, thay phần `environment` bằng hai dòng mã được cấp:

```yaml
    environment:
      WG_MODE: "client"
      PUNCH_URL: "https://punch.example.com"
      PUNCH_CODE: "..."
```

Mọi kết nối của máy sẽ đi qua gateway, trừ mạng LAN. Dừng container thì mạng trở lại như cũ.

## Điện thoại

**Thêm máy** → Điện thoại, quét QR bằng ứng dụng WireGuard. Trước mỗi lần bật, mở `https://DOMAIN/punch/3` (số cuối của IP VPN, hoặc tên máy). Lần đầu dùng link có mã trên trang quản trị, trình duyệt sẽ nhớ.

## Biến môi trường

| Biến | Mặc định | |
|---|---|---|
| `WG_MODE` | `gateway` | `gateway` hoặc `client` |
| `DOMAIN` | | gateway: tên miền trên Cloudflare Tunnel |
| `WG_NAME` | `lht` | tên interface |
| `UDP_PORT` | `51888` | port WireGuard, lần chạy đầu |
| `HTTP_PORT` | `3344` | port cho Cloudflare Tunnel, lần chạy đầu |
| `NETWORK` | `10.88.88.0/24` | dải VPN, lần chạy đầu |
| `ENDPOINT` | tự tìm | IP public:port của gateway, lần chạy đầu |
| `RESET_PASSWORD` | | quên mật khẩu: đặt `1` rồi deploy, lấy mã trong log. Lần sau đổi giá trị khác |
| `RESET_OTP` | | mất điện thoại OTP: đặt `1` rồi deploy để tắt OTP, mật khẩu giữ nguyên |
| `PUNCH_URL`, `PUNCH_CODE` | | client: lấy ở trang quản trị |

`/opt/lht/state` chứa khóa bí mật và cấu hình: hãy sao lưu và giữ kín.

**Giới hạn:** punch cần NAT giữ nguyên port UDP. Mạng 4G/CGNAT thường đổi port; khi đó hãy mở port UDP trên gateway.

Mã nguồn, hướng dẫn đầy đủ, khóa bằng Cloudflare Access: https://github.com/lht99/lhtpunch · Giấy phép MIT
