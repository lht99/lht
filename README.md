# LHTunnel

WireGuard cho máy nằm sau NAT. Cloudflare Tunnel chỉ làm một việc: cho gateway biết **IP public của client**.
Dữ liệu VPN đi thẳng giữa hai máy, không qua Cloudflare.

```
client ── HTTPS {port} ──> Cloudflare ── tunnel ──> gateway (127.0.0.1:3344)
                           thêm CF-Connecting-IP        │ wg set … endpoint IP:port
client <═════════════ WireGuard UDP, đi thẳng ═════════> gateway ──> Internet
```

| Chế độ | Làm gì | Chạy trên |
|---|---|---|
| **gateway** (mặc định) | Nhận client, chia sẻ Internet, có trang quản trị | Docker (VPS, NAS), Windows |
| **client** | Chỉ kết nối tới gateway và đi Internet qua nó | Docker, Linux, Windows, điện thoại (ứng dụng WireGuard) |

Mọi thứ nằm trong thư mục tên `lht`. Nếu tên đó đã có và thuộc chương trình khác, trình cài dừng và báo để thêm ký tự, không ghi đè:
Docker `sudo LHT_HOME=/opt/lht2 bash docker.sh …` (container cũng tên `lht2`), Windows hỏi ngay trong cửa sổ cài.

Dùng image đã phát hành hoặc tự phát hành: xem [HUONG-DAN-DOCKER.md](HUONG-DAN-DOCKER.md).

## Gateway bằng Docker

    sudo bash docker.sh punch.example.com

1. Trong Cloudflare Tunnel có sẵn của máy đó, thêm hostname `punch.example.com`, loại HTTP, địa chỉ `127.0.0.1:3344`.
   cloudflared chạy trong Docker thì phải dùng `network_mode: host`.
2. Lấy mã cài đặt: `sudo docker logs lht | grep 'Mã cài đặt' | tail -1`. Mã đổi mỗi lần container khởi động, cho tới khi có mật khẩu.
3. Mở `https://punch.example.com`, nhập mã, đặt tên đăng nhập và mật khẩu.

**Portainer:** chạy `sudo bash docker.sh --portainer punch.example.com`. Script build image và in đoạn compose để dán vào
Stacks → Web editor. Nâng cấp: chạy lại lệnh đó với gói mới, rồi bấm Recreate container (tắt Re-pull image). Lệnh cài Docker một dòng từ trang
quản trị cũng dùng được: thay `sudo bash` bằng `sudo LHT_PORTAINER=1 bash`.

Dữ liệu nằm ở `/opt/lht/state`. Đổi giá trị mặc định trong `/opt/lht/.env` trước lần chạy đầu:
`WG_NAME`, `UDP_PORT`, `HTTP_PORT`, `NETWORK`, `ENDPOINT`.

Container tự thêm và giữ các rule: nhận UDP của WireGuard, FORWARD hai chiều, NAT ra Internet, client gọi nhau, chỉnh MSS.
Bị chương trình khác xóa thì 30 giây sau có lại. Tường lửa của nhà cung cấp VPS thì phải tự mở. Dừng container không ngắt tunnel.
Gỡ hẳn: `cd /opt/lht && sudo docker compose down && sudo ip link del lht`.

## Các máy khác

Mở **Thêm máy** trên trang quản trị, chọn loại, rồi chép lệnh hoặc tải gói đã điền sẵn cấu hình.

- **Điện thoại:** quét QR. Trước mỗi lần bật WireGuard, mở `https://TÊN_MIỀN/punch/3` (số cuối của IP VPN, hoặc tên máy).
- **Windows client / gateway:** chạy lệnh trong PowerShell quyền Administrator, hoặc giải nén gói và chạy `Install.cmd`. Thiếu WireGuard hay
  Python 3.10+ thì trình cài thử cài bằng winget. Client có trang quản lý ở `http://127.0.0.1:44360`; người dùng khác trên máy đó cũng bật, tắt được VPN.
- **Docker client:** toàn bộ mạng của máy đi qua gateway, trừ mạng LAN. SSH vào máy đó từ Internet sẽ mất. DNS của máy không đổi.
- **Linux client không dùng Docker:** một lệnh, chạy bằng systemd (`lht-client`).

Windows gateway chia sẻ Internet bằng NetNat. Máy chưa có NetNat thì phải bật Hyper-V hoặc Containers trong Windows Features rồi khởi động lại.

Mỗi máy đặt được **hạn dùng** và **dung lượng tối đa** (tải lên và xuống cộng lại), lúc thêm hoặc sửa sau; hoặc **tạm khóa**. Máy bị khóa, hết hạn hay
hết dung lượng bị gỡ khỏi WireGuard trong vòng 20 giây nên không bắt tay được nữa, nhưng giữ nguyên khóa, IP và cấu hình để mở lại.
**Tài khoản chia sẻ** cho người khác xem QR và link punch của đúng một máy, tại `https://TÊN_MIỀN/punch/-/share`.

**Sao lưu và khôi phục** nằm trong Cài đặt: một file `.lht` mã hóa bằng mật khẩu bạn đặt. Đổi máy chủ: dựng gateway mới với cùng `DOMAIN`, trỏ tunnel
sang, tạo tài khoản, rồi khôi phục. Client Windows, Linux và Docker tự nhận địa chỉ mới; điện thoại quét lại QR vì địa chỉ gateway nằm trong ứng dụng.

Sửa đường đi (0.0.0.0/0 hay chỉ dải VPN) và DNS: bấm vào tên máy. Windows client tự nhận trong một phút; điện thoại phải quét QR mới.

## Khi nào không punch được

Cloudflare biết IP nhưng không biết port UDP, nên NAT hai phía phải giữ nguyên port. 4G/5G và CGNAT thường đổi port; khi đó cần mở
port UDP trên gateway. Chỉ dùng IPv4. Không chạy cùng agent khác đang sửa peer trên cùng interface.

## Bảo mật

- Gateway chỉ nghe ở 127.0.0.1 và chỉ tin `CF-Connecting-IP` từ `trusted_proxies`.
- Nên bật mã OTP trong Cài đặt và khóa trang quản trị bằng Cloudflare Access.
- Ai có mật khẩu quản trị đều thêm được máy vào VPN. Sai 5 lần thì IP đó bị khóa 15 phút; phiên hết hạn sau 12 giờ.
- Khóa của máy tính được tạo trên chính máy đó. Khóa của điện thoại được tạo và lưu trên gateway (trong `state`)
  để xem lại mã QR, và đi qua Cloudflare tới trình duyệt khi bạn mở mã. Ai vào được trang quản trị thì lấy được khóa này.
- `/punch/<tên>` hỏi mã riêng của máy một lần, rồi nhớ bằng cookie. Không có mã thì gateway không gọi, nên người lạ không làm lệch địa chỉ của máy.
- Quên mật khẩu (Docker): `sudo docker exec lht python -m wgpunch password --reset`.

## Test

    python -m unittest discover -s tests -t .
    sudo bash tests/netns.sh      # Linux: punch bằng WireGuard thật qua hai lớp NAT

## Giấy phép

MIT, xem [LICENSE](LICENSE).
