# LHTunnel: hướng dẫn thêm

Dựng lần đầu: xem [README.md](README.md). Trang này chỉ dùng khi cần.

## Sự cố thường gặp

- **Quên tên đăng nhập hoặc mật khẩu:** thêm `RESET_PASSWORD: "1"` vào `environment`, deploy lại, lấy mã mới trong log. Lần sau đổi thành `"2"`.
- **Mất điện thoại OTP:** thêm `RESET_OTP: "1"` rồi deploy lại. Mật khẩu giữ nguyên.
- **Không punch được:** mạng 4G/5G và CGNAT thường đổi port UDP. Mở UDP 51888 trên router của gateway, hoặc thử Wi-Fi.
- **Log báo chưa bật được `ip_forward` hoặc `src_valid_mark`:** chạy lệnh `sudo sysctl -w …` mà log in ra.
- **Báo thiếu WireGuard:** kiểm tra bằng `sudo modprobe wireguard && echo co`. NAS Synology thường phải cài thêm gói WireGuard.
  Docker Desktop trên Windows và Mac không dùng được.

## NAS Synology

- **Tường lửa** (nếu bật): Control Panel → Security → Firewall → Edit Rules → Create, tạo hai quy tắc **Allow** và kéo lên trên mọi quy tắc Deny:
  1. Ports: Custom, Destination port, UDP theo `UDP_PORT` (mặc định `51888`). Source IP: All.
  2. Ports: All. Source IP: Specific IP → Subnet theo `NETWORK` (mặc định `10.88.88.0`, mask `255.255.255.0`). Quy tắc này mở mọi dịch vụ của NAS
     cho máy trong VPN; muốn chặt hơn thì chỉ chọn port cần dùng.

  Mục **Cài đặt → Tường lửa Synology** trên trang quản trị hiện đúng port và dải IP của gateway đó. Không cần mở `HTTP_PORT`.
- **Giữ Internet cho client sau khi khởi động lại:** Control Panel → Task Scheduler → Create → Triggered Task → User-defined script, user `root`,
  Event Boot-up, lệnh `sysctl -w net.ipv4.ip_forward=1`.


## Client bằng Docker

Lấy lệnh hoặc compose ở **Thêm máy → Máy tính, NAS, VPS**. Mã trong đó không hết hạn, dùng được tới khi máy cài xong; cài xong để nguyên
trong compose cũng được. Lộ lệnh khi chưa cài thì bấm tên máy → **Nâng cao → Cấp QR** để hủy.

Toàn bộ mạng của máy đi qua gateway, trừ LAN. SSH từ Internet vào máy đó sẽ mất, nên chỉ cài khi còn cách vào khác.
Dừng container thì mạng trở lại như cũ. Một máy chỉ chạy một chế độ với một volume dữ liệu.

## Các máy thấy nhau

Bật, tắt ở **Cài đặt → Cho các máy trong VPN thấy nhau** (gateway Docker, mặc định bật). Hai máy cùng cài chương trình LHTunnel tự nối thẳng với nhau;
không được thì đi qua gateway. Điện thoại và máy dùng file `.conf` luôn đi qua gateway. Phần nối thẳng không tính vào giới hạn dung lượng.
Máy cài LHTunnel ping gateway mỗi 3 giây: mất trả lời khoảng 15 giây thì tự nối lại. Gateway mất Internet thì báo, máy không tự ra mạng ngoài VPN.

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


## Chỗ lưu dữ liệu

- **Mặc định:** volume `lht-state`, Docker tự tạo, không cần tạo thư mục.
- **Thư mục riêng:** cấu trúc luôn là `<thư mục>/lht/state`.
  1. Tạo trước: `sudo mkdir -p /volume1/docker/lht/state` (Synology: có thể dùng File Station).
  2. Trong compose, đổi `lht-state:/state` thành `/volume1/docker/lht/state:/state` và bỏ khối `volumes:` ở cuối. Trang quản trị tự điền khi bạn nhập thư mục.
  3. Dùng lệnh cài: thay `sudo bash` bằng `sudo LHT_DATA=/volume1/docker bash`, script tự tạo thư mục.

Máy đang chạy thì giữ nguyên dòng `volumes`; đổi là container không thấy dữ liệu cũ.

## Sao lưu, đổi VPS

Trên trang quản trị: **Cài đặt → Sao lưu và khôi phục**. Đổi VPS: dựng gateway mới với cùng `DOMAIN`, trỏ tunnel sang, tạo tài khoản, rồi khôi phục.
Client Windows, Linux và Docker tự nhận IP mới; điện thoại và máy dùng file `.conf` phải nhập lại QR hoặc file.

Dữ liệu nằm trong volume `lht-state` của Docker (bản cài trước 1.5.1: thư mục ghi ở dòng `volumes`). Volume này chứa khóa bí mật, không gửi cho ai;
xóa nó là mất toàn bộ máy và cấu hình.

## Các biến

| Biến | Mặc định | |
|---|---|---|
| `WG_MODE` | `gateway` | `gateway` hoặc `client` |
| `DOMAIN` | | gateway: tên miền trên Cloudflare Tunnel |
| `WG_NAME` | `lht` | tên interface |
| `UDP_PORT` | `51888` | port WireGuard, lần chạy đầu |
| `HTTP_PORT` | `3344` | port cho Cloudflare Tunnel, lần chạy đầu |
| `NETWORK` | `10.88.88.0/24` | dải VPN, lần chạy đầu |
| `ENDPOINT` | tự tìm | IP public:port của gateway, lần chạy đầu |
| `PUNCH_URL`, `PUNCH_CODE` | | client: đã điền sẵn trong compose lấy ở trang quản trị |

Hai bản trên một máy: đổi `container_name`, tên volume (`name: lht-state`) và `WG_NAME`; hai gateway còn phải khác `HTTP_PORT`, `UDP_PORT`, `NETWORK`.

## Ghim một bản

Tag `latest` tiện nhưng tự nhận mọi bản mới. Muốn tự quyết định lúc nâng cấp thì đổi dòng `image` trong stack thành số bản kèm digest, và bỏ dòng `pull_policy`:

    image: lht99/lhtpunch:<số bản>@sha256:<digest>

Digest nằm ở trang [Tags](https://hub.docker.com/r/lht99/lhtpunch/tags) của Docker Hub, hoặc chạy `docker buildx imagetools inspect lht99/lhtpunch:<số bản>`. Có digest thì image không thể bị
thay bằng bản khác dù cùng số. Đổi lại bạn phải tự nâng cấp khi có bản vá.

## Gỡ gateway

Xóa stack, chạy `sudo ip link del lht`, rồi `sudo docker volume rm lht-state` để xóa dữ liệu. Có `/opt/lht` thì xóa luôn.

## Bảo mật

- Gateway chỉ nghe ở 127.0.0.1. Nên bật OTP và khóa trang quản trị bằng Cloudflare Access.
- Ai vào được trang quản trị thì thêm được máy và xem được khóa trong các mã QR.
- Client cài tự động giữ khóa trên chính máy đó, gateway không lưu.
- Khóa của điện thoại được lưu để hiện lại QR. Quét xong muốn không lưu nữa: bấm tên máy → **Nâng cao → Xóa khóa khỏi gateway**. Bản sao lưu đã tải trước đó vẫn còn khóa.
- Báo lỗ hổng: xem [SECURITY.md](SECURITY.md).

## Phát hành (cho người giữ mã nguồn)

GitHub tự test và build, giống wg-suite. Làm một lần: trong repo, Settings → Secrets and variables → Actions, tạo `DOCKERHUB_USERNAME` và
`DOCKERHUB_TOKEN` (access token Read & Write của Docker Hub). GHCR không cần secret.

Mỗi bản: sửa số trong `VERSION`, commit, rồi gắn thẻ cùng số:

    git tag v1.0.1
    git push origin main v1.0.1

GitHub chạy test, gồm punch bằng WireGuard thật qua hai lớp NAT; đạt hết mới đẩy image cho Intel/AMD và ARM lên Docker Hub và GHCR, rồi tạo
trang Release. GHCR lúc đầu là riêng tư, đổi ở GitHub → Packages → lhtpunch → Package settings.

Không dùng GitHub Actions thì chạy trên máy Linux có buildx: `sudo docker login`, `sudo docker login ghcr.io`, rồi `sudo bash release.sh`.

Image không chứa khóa, mật khẩu hay tên miền: chúng chỉ nằm trong volume dữ liệu của từng máy. Image công khai thì ai cũng đọc được mã nguồn.
