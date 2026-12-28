# LHTunnel

VPN WireGuard cho máy nằm sau NAT, chạy bằng một container Docker. Cloudflare Tunnel chỉ cho gateway biết IP public của client;
dữ liệu VPN đi thẳng giữa hai máy.

## Dựng gateway

Cần: Linux (VPS, NAS) có Docker, WireGuard trong kernel, và một Cloudflare Tunnel đang chạy trên máy đó.

1. **Dán compose.** Portainer: Stacks → Add stack → tên `lht` → Web editor. Sửa `DOMAIN` rồi bấm Deploy the stack.

   VPS, NAS và Linux dùng chung đoạn này; Docker tự tạo chỗ lưu dữ liệu `lht-state`.
   Muốn lưu vào thư mục riêng: đổi `lht-state:/state` thành `/thu/muc/lht/state:/state` (ví dụ `/volume1/docker/lht/state:/state`) và bỏ khối `volumes:` ở cuối.
   Tạo thư mục trước khi Deploy: `sudo mkdir -p /volume1/docker/lht/state`.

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
      DOMAIN: "punch.example.com"

volumes:
  lht-state:
    name: lht-state
```

   Không có Portainer: lưu thành `/opt/lht/compose.yml`, chạy `cd /opt/lht && sudo docker compose up -d`
   (tạo thư mục trước bằng `sudo mkdir -p /opt/lht`).

2. **Cloudflare Tunnel** của máy đó: thêm hostname đúng như `DOMAIN`, loại **HTTP**, địa chỉ `127.0.0.1:3344`.
   cloudflared chạy trong Docker thì phải dùng `network_mode: host`.
3. **Lấy mã cài đặt** 8 số trong Logs của container `lht`, hoặc: `sudo docker logs lht 2>&1 | grep 'Mã cài đặt' | tail -1`
4. **Mở tên miền**, nhập mã, đặt tên đăng nhập và mật khẩu.
5. VPS hoặc NAS có tường lửa: cho phép **UDP 51888** đi vào.

## Thêm máy

Trên trang quản trị, bấm **Thêm máy**:

- **Điện thoại:** quét QR bằng ứng dụng WireGuard. Trước mỗi lần bật VPN, mở link punch của máy đó.
- **Windows:** file `.conf`, một lệnh PowerShell, hoặc gói `.zip` có `Install.cmd`.
- **VPS, NAS, Linux:** một lệnh, hoặc compose đã điền sẵn để dán vào Portainer.

## Bật máy từ xa (WOL)

Trên trang quản trị, mở **Bật máy (WOL)**, thêm tên và địa chỉ MAC, rồi bấm **Bật**. Lệnh được gửi vào toàn mạng LAN của gateway và của
mọi client cài chương trình LHTunnel đang kết nối. Gateway là VPS thì cần một client như vậy (từ bản 1.6.0) trong mạng của máy cần bật.

## Nâng cấp

Portainer: mở stack → Update the stack, bật **Re-pull image**. Dòng lệnh:

    cd /opt/lht && sudo docker compose pull && sudo docker compose up -d

Máy, khóa và cấu hình được giữ nguyên.

**Bản cài trước 1.5.1:** giữ nguyên dòng `volumes` đang có trong stack (ví dụ `/opt/lht/state:/state`). Đổi sang `lht-state` thì container không thấy dữ liệu cũ.

## Xem thêm

- [HUONG-DAN-DOCKER.md](HUONG-DAN-DOCKER.md): quên mật khẩu, tường lửa Synology, Cloudflare Access, đổi VPS, các biến, xử lý lỗi.
- Giấy phép [MIT](LICENSE).
