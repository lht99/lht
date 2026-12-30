# LHTunnel

[![Bản mới nhất](https://img.shields.io/github/v/release/lht99/lhtpunch?label=b%E1%BA%A3n)](https://github.com/lht99/lhtpunch/releases) [![Docker Hub](https://img.shields.io/docker/pulls/lht99/lhtpunch)](https://hub.docker.com/r/lht99/lhtpunch)

**VPN WireGuard của riêng bạn, chạy bằng một container Docker. Đa số trường hợp không cần mở port trên router.**

Vào mạng nhà từ xa hoặc ra Internet qua VPS của bạn. Mọi việc làm trên trang quản trị tiếng Việt.

- **Điện thoại** quét mã QR. **Windows, VPS, NAS, Linux** dán một lệnh.
- **Trang quản trị trên web:** xem máy nào cần chú ý, thêm máy, đặt hạn dùng và dung lượng, khóa máy, chia sẻ, sao lưu.
- **Biết IP public đã đổi hay chưa:** punch xong, trang hiện IP cũ → IP mới.
- **Bật máy từ xa (WOL):** bấm một nút, trang báo khi máy đã lên. Gửi được vào LAN, IP WAN hoặc tên miền DDNS.
- **Đi thẳng:** Cloudflare Tunnel chỉ giúp hai bên biết địa chỉ của nhau, dữ liệu VPN không qua Cloudflare.

```mermaid
flowchart LR
  C["Điện thoại, máy tính"] -. "1. hỏi địa chỉ" .-> F["Cloudflare Tunnel"]
  F -.-> G["Gateway: VPS hoặc NAS"]
  C == "2. dữ liệu VPN đi thẳng" ==> G
  G --> N["Internet, mạng LAN"]
```

## Cài trong 5 phút

**Cần có:**

- VPS, NAS hoặc máy Linux có Docker và WireGuard trong kernel. Docker Desktop trên Windows và Mac không dùng được.
- Một Cloudflare Tunnel đang chạy trên máy đó. cloudflared chạy trong Docker thì phải dùng `network_mode: host`.
- Một tên miền cho trang quản trị, ví dụ `vpn.example.com`.

**1. Dán vào Portainer** (Stacks → Add stack → tên `lht` → Web editor), đổi `vpn.example.com` thành tên miền của bạn rồi bấm Deploy:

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

**2. Trong Cloudflare Tunnel**, thêm hostname `vpn.example.com`, loại **HTTP**, địa chỉ `127.0.0.1:3344`.

**3. Lấy mã cài đặt** 8 số trong Logs của container `lht`, hoặc chạy:

```sh
sudo docker logs lht 2>&1 | grep 'Mã cài đặt' | tail -1
```

**4. Mở `https://vpn.example.com`**, nhập mã, đặt tên đăng nhập và mật khẩu. Xong.

VPS hoặc NAS có tường lửa thì cho phép **UDP 51888** đi vào.

## Thêm máy

Trên trang quản trị, bấm **Thêm máy**:

| Máy | Cách cài | Mỗi lần kết nối |
|---|---|---|
| Điện thoại | Quét QR bằng ứng dụng WireGuard | Mở link punch, rồi bật WireGuard |
| Windows | Một lệnh PowerShell, hoặc gói `.zip` có `Install.cmd` | Tự kết nối |
| VPS, NAS, Linux | Một lệnh, hoặc compose điền sẵn cho Portainer | Tự kết nối |
| Máy khác | File `.conf` với ứng dụng WireGuard | Mở link punch, rồi bật WireGuard |

Khi cài trên VPS, mọi kết nối của máy sẽ đi qua gateway và SSH bằng IP public sẽ mất. Chỉ cài khi còn cách vào khác.

Xem lại QR, file `.conf` hoặc link punch: **Client** → bấm tên máy → **Kết nối**. QR chỉ hiện khi bấm, vì nó chứa khóa bí mật.

## Kết nối bằng link punch

Dành cho điện thoại và máy dùng ứng dụng WireGuard. Máy cài bằng lệnh, gói `.zip` hoặc Docker thì bỏ qua phần này.

1. **Tắt WireGuard** nếu đang bật.
2. Mở link punch **trên chính máy cần kết nối**, chờ dòng **Bật WireGuard được rồi**.
3. Bật tunnel trong ứng dụng WireGuard **trong vòng 90 giây**.
4. Quay lại trang, thấy **Đã kết nối** là xong.

Trang cho biết IP public đã đổi so với lần trước hay chưa; IP trong VPN thì không đổi. Lịch sử này chỉ lưu trong trình duyệt đó, tab ẩn danh không có.
Đổi giữa Wi-Fi và 4G, hoặc mất kết nối: làm lại từ bước 1.

## Bật máy từ xa (WOL)

Không cần bật VPN trước, chỉ cần đăng nhập trang quản trị.

1. Mở **Bật máy** → **Thêm máy**, nhập tên và địa chỉ MAC.
2. Để nguyên ô tick **IP tự nhận**: lệnh được gửi vào mạng LAN của gateway.
3. Nhập **IP máy muốn bật**, ví dụ `192.168.1.20`. Nhập được cả IP WAN và tên miền DDNS.
4. Bấm **Bật**: lệnh được gửi tới cả hai, rồi gateway ping đúng IP bạn nhập.

Gateway ping trong 5 phút, tự gửi lại tối đa 4 lần, báo **Đã bật** và ngừng ngay khi có phản hồi. Để trống IP thì vẫn gửi vào LAN, nhưng không báo được. Windows thường chặn ping, phải cho phép trong tường lửa.
Trang giữ lịch sử 50 lần gửi gần nhất: gửi tới đâu, mấy lần, kết quả thế nào.

- **Gateway là VPS:** cần một client cài bằng lệnh, gói `.zip` hoặc Docker (từ bản 1.6.0) đang kết nối trong mạng của máy cần bật. Client đó tự gửi lệnh vào LAN của nó.
- **Gửi qua IP WAN hoặc DDNS:** router ở đó phải chuyển port UDP (thường là 9) vào LAN. Router thường tự trả lời ping, khi đó trang không biết được máy đã bật.

## Nâng cấp

Portainer: mở stack → **Update the stack**, bật **Re-pull image**. Dòng lệnh:

```sh
cd /opt/lht && sudo docker compose pull && sudo docker compose up -d
```

Máy, khóa và cấu hình được giữ nguyên. Xem số phiên bản đang chạy ở trang **Tổng quan** (từ bản 1.7.1). **Bản cài trước 1.5.1:** giữ nguyên dòng `volumes` đang có trong stack, đổi là container không thấy dữ liệu cũ.

## Không kết nối được?

- **Điện thoại báo chưa kết nối:** tắt WireGuard, mở link punch, chờ báo được rồi mới bật lại. Mạng 4G hay đổi port, hãy thử Wi-Fi.
- **Vẫn không được:** mở UDP 51888 trên router, trỏ về gateway.
- **Trang báo IP đang thấy là của gateway:** thiết bị đang đi qua VPN, hoặc ở cùng mạng với gateway. Muốn punch lại thì tắt WireGuard trước.
- **Quên mật khẩu:** thêm `RESET_PASSWORD: "1"` vào `environment`, deploy lại rồi lấy mã mới trong Logs.

## Bảo mật

- Trang quản trị chỉ nghe ở `127.0.0.1`, bên ngoài phải đi qua Cloudflare Tunnel.
- Nên bật mã OTP, và khóa trang quản trị bằng [Cloudflare Access](HUONG-DAN-DOCKER.md#khóa-trang-quản-trị-bằng-cloudflare-access).
- Khóa VPN nằm trong volume `lht-state`. Đừng gửi volume hay file sao lưu cho người khác.
- Không muốn gateway giữ khóa của điện thoại: quét QR xong, bấm **Nâng cao → Xóa khóa khỏi gateway**.
- Muốn tự quyết định lúc nâng cấp thay cho `latest`: [ghim một bản](HUONG-DAN-DOCKER.md#ghim-một-bản).
- Phát hiện lỗ hổng: báo riêng theo [SECURITY.md](SECURITY.md), đừng mở issue công khai.

## Xem thêm

[HUONG-DAN-DOCKER.md](HUONG-DAN-DOCKER.md): [NAS Synology](HUONG-DAN-DOCKER.md#nas-synology) · [thư mục lưu dữ liệu riêng](HUONG-DAN-DOCKER.md#chỗ-lưu-dữ-liệu) ·
[sao lưu, đổi VPS](HUONG-DAN-DOCKER.md#sao-lưu-đổi-vps) · [các biến](HUONG-DAN-DOCKER.md#các-biến) · [gỡ gateway](HUONG-DAN-DOCKER.md#gỡ-gateway)

Image: [Docker Hub](https://hub.docker.com/r/lht99/lhtpunch) · [các bản phát hành](https://github.com/lht99/lhtpunch/releases) · giấy phép [MIT](LICENSE)
