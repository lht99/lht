# Bảo mật

## Báo lỗ hổng

Xin **đừng mở issue công khai**. Hãy bấm [Report a vulnerability](https://github.com/lht99/lhtpunch/security/advisories/new) (tab Security của kho này),
chỉ người bảo trì đọc được. Nên kèm phiên bản, cách tái hiện và ảnh hưởng. **Đừng gửi** khóa, file sao lưu hay volume `lht-state`.

## Bản được hỗ trợ

Chỉ bản mới nhất. Bản vá được phát hành thành bản mới, không vá ngược cho bản cũ.

## Phạm vi

- **Mở ra Internet:** UDP của WireGuard, và những gì Cloudflare Tunnel chuyển vào `127.0.0.1:3344`. Nên khóa trang quản trị bằng
  [Cloudflare Access](HUONG-DAN-DOCKER.md#khóa-trang-quản-trị-bằng-cloudflare-access), chỉ để công khai `/punch` và `/ip`, và bật OTP.
- **Container:** `read_only`, chỉ có quyền `NET_ADMIN` và `NET_RAW`, dùng mạng của máy chủ để quản lý WireGuard.
- **Khóa của máy cài LHTunnel:** tạo và nằm trên chính máy đó, gateway chỉ biết khóa công khai.
- **Khóa của điện thoại và file `.conf`:** gateway tạo và lưu trong volume `lht-state` để hiện lại QR. Ai đọc được volume, file sao lưu hoặc vào
  được trang quản trị thì có các khóa này. Quét xong có thể bấm **Nâng cao → Xóa khóa khỏi gateway** để không lưu nữa.

## Nguồn của image

GitHub Actions build từ mã nguồn có thẻ phiên bản, chỉ đẩy lên khi mọi test đạt. Actions được ghim theo SHA, image Python nền được ghim theo digest.

Tag `latest` tự nhận bản mới, nên cũng nhận cả bản xấu nếu tài khoản phát hành bị chiếm. Muốn tự quyết định lúc nâng cấp thì ghim số bản và digest:
xem [Ghim một bản](HUONG-DAN-DOCKER.md#ghim-một-bản).
