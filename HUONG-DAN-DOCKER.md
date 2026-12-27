# LHTunnel bằng Docker

Image: `docker.io/lht99/lht:latest` (Docker Hub) hoặc `ghcr.io/lht99/lht:latest` (GitHub).

## Cần có

- Linux (VPS, NAS, máy chủ) có Docker và WireGuard trong kernel. Kiểm tra: `sudo modprobe wireguard && echo co`.
  NAS Synology thường phải cài thêm gói WireGuard. Docker Desktop trên Windows và Mac không dùng được; Windows có bản cài riêng.
- Gateway cần một Cloudflare Tunnel có sẵn trên máy đó.

## Chạy gateway

1. Mở [deploy/compose.gateway.yml](deploy/compose.gateway.yml), sửa `DOMAIN`.
2. **Portainer:** Stacks → Add stack → tên `lht` → Web editor → dán → Deploy.
   **Dòng lệnh:** `sudo docker compose -f compose.gateway.yml up -d`
3. Trong Cloudflare Tunnel, thêm hostname đúng như `DOMAIN`, loại HTTP, địa chỉ `127.0.0.1:3344`.
   cloudflared chạy trong Docker thì phải dùng `network_mode: host`.
4. Xem **Logs** của container để lấy mã: `sudo docker logs lht 2>&1 | grep 'Mã cài đặt' | tail -1`
5. Mở tên miền, nhập mã, tạo mật khẩu quản trị.

Log báo `ip_forward` chưa bật thì chạy trên máy chủ:

    echo 'net.ipv4.ip_forward = 1' | sudo tee /etc/sysctl.d/99-lht.conf && sudo sysctl -w net.ipv4.ip_forward=1

## Chạy client

1. Trên trang quản trị của gateway: **Thêm máy** → client → nhập tên → Tạo.
2. Chép hai dòng ở **Mã cài cho compose, Portainer** vào [deploy/compose.client.yml](deploy/compose.client.yml), rồi Deploy.
   Mã dùng một lần, trong 30 phút. Đăng ký xong thì cấu hình nằm trong `/opt/lht/state`, không cần mã nữa.

Toàn bộ mạng của máy đi qua gateway, trừ LAN. SSH từ Internet vào máy đó sẽ mất, nên hãy cài khi vào được máy qua LAN.
Dừng container thì mạng trở lại như cũ. Một máy chỉ chạy một chế độ với một thư mục dữ liệu.

## Nâng cấp, sao lưu, gỡ

- **Nâng cấp:** Portainer: mở stack → Update the stack, bật Re-pull image. Dòng lệnh: `docker compose pull && docker compose up -d`.
  Tunnel của gateway không bị tắt khi nâng cấp.
- **Sao lưu:** chép `/opt/lht/state`. Thư mục này chứa khóa bí mật, không gửi cho ai.
- **Trùng tên:** đổi `container_name`, tên thư mục dữ liệu và `WG_NAME`, ví dụ `lht2`. Hai gateway trên một máy còn phải khác `HTTP_PORT`, `UDP_PORT`, `NETWORK`.
- **Quên mật khẩu:** `sudo docker exec lht python -m wgpunch password --reset`
- **Gỡ gateway:** xóa stack, `sudo ip link del lht`, rồi xóa `/opt/lht`. Rule tường lửa còn lại mất khi khởi động lại máy.

## Phát hành image (cho người giữ mã nguồn)

Làm trên máy Linux có Docker và buildx, ví dụ VPS.

1. Docker Hub: tạo repository `lht`, chọn Public hoặc Private. GHCR: package tự được tạo và lúc đầu là Private; muốn công khai thì vào
   GitHub → Packages → lht → Package settings → Change visibility. Image Private thì máy khác phải `docker login` trước khi kéo.
2. Đăng nhập bằng access token, không dùng mật khẩu chính:
   `sudo docker login` và `sudo docker login ghcr.io` (token GitHub loại classic, quyền `write:packages`).
3. `sudo bash release.sh` đẩy lên cả hai nơi. Chỉ một nơi: `sudo bash release.sh ghcr.io/lht99/lht`.

Script build cho Intel/AMD và ARM, đẩy hai tag (số trong file `VERSION` và `latest`), rồi ghi compose đã điền tên image vào `dist/`.
Bản sau: tăng số trong `VERSION` rồi chạy lại. Script không ghi đè số đã phát hành.

Image không chứa khóa, mật khẩu hay tên miền: chúng chỉ nằm trong `/opt/lht/state` của từng máy. Image công khai thì ai cũng đọc được mã nguồn.
