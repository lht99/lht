# LHTunnel bằng Docker

Image: `docker.io/lht99/lhtpunch:latest` (Docker Hub) hoặc `ghcr.io/lht99/lhtpunch:latest` (GitHub).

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
5. Mở tên miền, nhập mã, đặt tên đăng nhập và mật khẩu. Bản nâng cấp từ trước 1.0.3 dùng tên `admin`.

Log báo `ip_forward` chưa bật thì chạy trên máy chủ:

    echo 'net.ipv4.ip_forward = 1' | sudo tee /etc/sysctl.d/99-lht.conf && sudo sysctl -w net.ipv4.ip_forward=1

## NAS Synology

- **Dữ liệu:** dùng `/volume1/docker/lht/state` trong `volumes`, tạo thư mục trước: `sudo mkdir -p /volume1/docker/lht/state`.
- **Tường lửa** (nếu bật): Control Panel → Security → Firewall → Edit Rules → Create, tạo hai quy tắc **Allow** và kéo lên trên mọi quy tắc Deny:
  1. Ports: Custom, Destination port, UDP theo `UDP_PORT` (mặc định `51888`). Source IP: All.
  2. Ports: All. Source IP: Specific IP → Subnet theo `NETWORK` (mặc định `10.88.88.0`, mask `255.255.255.0`). Quy tắc này mở mọi dịch vụ của NAS
     cho máy trong VPN; muốn chặt hơn thì chỉ chọn port cần dùng.

  Mục **Cài đặt → Tường lửa Synology** trên trang quản trị hiện đúng port và dải IP của gateway đó. Không cần mở `HTTP_PORT`.
- **Giữ Internet cho client sau khi khởi động lại:** Control Panel → Task Scheduler → Create → Triggered Task → User-defined script, user `root`,
  Event Boot-up, lệnh `sysctl -w net.ipv4.ip_forward=1`.

## Chạy client

1. Trên trang quản trị của gateway: **Thêm máy** → client → nhập tên → Tạo.
2. Chép hai dòng ở **Mã cài cho compose, Portainer** vào [deploy/compose.client.yml](deploy/compose.client.yml), rồi Deploy.
   Mã dùng một lần, trong 30 phút. Đăng ký xong thì cấu hình nằm trong `/opt/lht/state`, không cần mã nữa.

Toàn bộ mạng của máy đi qua gateway, trừ LAN. SSH từ Internet vào máy đó sẽ mất, nên hãy cài khi vào được máy qua LAN.
Dừng container thì mạng trở lại như cũ. Một máy chỉ chạy một chế độ với một thư mục dữ liệu.

## Khóa trang quản trị bằng Cloudflare Access

Chỉ `/punch` và `/ip` cần mở cho mọi người. Phần còn lại (trang chủ, `/api`) nên bắt đăng nhập Cloudflare trước, rồi mới tới mật khẩu của LHTunnel.
Trong Cloudflare One (Zero Trust) → Access → Applications, tạo ba ứng dụng loại **Self-hosted**, cùng hostname của gateway:

| Ứng dụng | Path | Policy |
|---|---|---|
| LHT punch | `punch` | Action **Bypass**, Include **Everyone** |
| LHT ip | `ip` | Action **Bypass**, Include **Everyone** |
| LHT admin | để trống | Action **Allow**, Include **Emails**: email của bạn |

Tạo hai ứng dụng Bypass **trước**, để điện thoại và client không bị chặn. Đường dẫn cụ thể hơn được ưu tiên và gồm cả đường dẫn con, nên
`/punch/3` và `/punch/-/...` (client, link cài) đều mở. Kiểm tra bằng cửa sổ ẩn danh: `/punch` và `/ip` mở được, trang chủ hiện đăng nhập Cloudflare.

Client cài từ bản trước 1.0.0 dùng đường dẫn cũ, phải cập nhật trước khi bật khóa.

## Nâng cấp, sao lưu, gỡ

- **Nâng cấp:** Portainer: mở stack → Update the stack, bật Re-pull image. Dòng lệnh: `docker compose pull && docker compose up -d`.
  Tunnel của gateway không bị tắt khi nâng cấp.
- **Sao lưu:** chép `/opt/lht/state`. Thư mục này chứa khóa bí mật, không gửi cho ai.
- **Trùng tên:** đổi `container_name`, tên thư mục dữ liệu và `WG_NAME`, ví dụ `lht2`. Hai gateway trên một máy còn phải khác `HTTP_PORT`, `UDP_PORT`, `NETWORK`.
- **Quên tên đăng nhập hoặc mật khẩu:** thêm `RESET_PASSWORD: "1"` vào `environment`, deploy lại, rồi lấy mã trong log để tạo lại tài khoản.
  Mỗi giá trị chỉ có tác dụng một lần, nên để lại trong compose cũng được; lần sau đổi thành `"2"`. Hoặc chạy lệnh:
  `sudo docker exec lht python -m wgpunch password --reset`. Client không bị ảnh hưởng.
- **Mất điện thoại OTP:** thêm `RESET_OTP: "1"` rồi deploy lại, hoặc `sudo docker exec lht python -m wgpunch otp --reset`. Mật khẩu giữ nguyên.
- **Gỡ gateway:** xóa stack, `sudo ip link del lht`, rồi xóa `/opt/lht`. Rule tường lửa còn lại mất khi khởi động lại máy.

## Phát hành (cho người giữ mã nguồn)

GitHub tự test và build, giống wg-suite. Làm một lần: trong repo, Settings → Secrets and variables → Actions, tạo `DOCKERHUB_USERNAME` và
`DOCKERHUB_TOKEN` (access token Read & Write của Docker Hub). GHCR không cần secret.

Mỗi bản: sửa số trong `VERSION`, commit, rồi gắn thẻ cùng số:

    git tag v1.0.1
    git push origin main v1.0.1

GitHub chạy test, gồm punch bằng WireGuard thật qua hai lớp NAT; đạt hết mới đẩy image cho Intel/AMD và ARM lên Docker Hub và GHCR, rồi tạo
trang Release. GHCR lúc đầu là riêng tư, đổi ở GitHub → Packages → lhtpunch → Package settings.

Không dùng GitHub Actions thì chạy trên máy Linux có buildx: `sudo docker login`, `sudo docker login ghcr.io`, rồi `sudo bash release.sh`.

Image không chứa khóa, mật khẩu hay tên miền: chúng chỉ nằm trong `/opt/lht/state` của từng máy. Image công khai thì ai cũng đọc được mã nguồn.
