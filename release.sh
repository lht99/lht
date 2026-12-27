#!/usr/bin/env bash
# Build image cho Intel/AMD và ARM rồi đẩy lên Docker Hub và GHCR.
#   sudo docker login            (Docker Hub)
#   sudo docker login ghcr.io    (GitHub, token có quyền write:packages)
#   sudo bash release.sh                                    cả hai nơi, tài khoản lht99
#   sudo bash release.sh ten_khac                           cả hai nơi, tài khoản khác
#   sudo bash release.sh docker.io/ten1/lhtpunch ghcr.io/ten2/lhtpunch    tên khác nhau, hoặc chỉ một nơi
# Chỉ một loại máy:  sudo PLATFORMS=linux/amd64 bash release.sh ...
set -euo pipefail
die() { echo "LỖI: $*" >&2; exit 1; }
cd "$(dirname "$0")"
[ $# -ge 1 ] || set -- lht99
if [ $# = 1 ] && [[ $1 =~ ^[A-Za-z0-9-]+$ ]]; then set -- "docker.io/${1,,}/lhtpunch" "ghcr.io/${1,,}/lhtpunch"; fi
for image in "$@"; do
    [[ $image =~ ^[a-z0-9.-]+(:[0-9]+)?/[a-z0-9._/-]+$ ]] || die "tên image không hợp lệ: $image (chữ thường, ví dụ docker.io/ten/lhtpunch)"
done
VERSION=$(tr -d '[:space:]' < VERSION)
[[ $VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "file VERSION phải có dạng 1.0.0"
PLATFORMS=${PLATFORMS:-linux/amd64,linux/arm64}
docker buildx version >/dev/null 2>&1 || die "máy này chưa có docker buildx: sudo apt-get install docker-buildx-plugin"
TAGS=()
for image in "$@"; do
    if docker buildx imagetools inspect "$image:$VERSION" >/dev/null 2>&1; then
        die "$image:$VERSION đã phát hành. Tăng số trong file VERSION rồi chạy lại"
    fi
    TAGS+=(-t "$image:$VERSION" -t "$image:latest")
done
docker buildx inspect lht-release >/dev/null 2>&1 || docker buildx create --name lht-release --driver docker-container --driver-opt network=host >/dev/null
CAN=$(docker buildx inspect --bootstrap lht-release)
for platform in ${PLATFORMS//,/ }; do
    grep -q "$platform" <<< "$CAN" || die "máy này chưa build được cho $platform. Bật giả lập bằng:
    docker run --privileged --rm tonistiigi/binfmt --install ${platform#linux/}
  rồi: docker buildx rm lht-release, và chạy lại. Hoặc chỉ build cho máy này với PLATFORMS=..."
done
echo "==> Build và đẩy $* bản $VERSION ($PLATFORMS)"
docker buildx build --builder lht-release --platform "$PLATFORMS" --label "org.opencontainers.image.version=$VERSION" \
    "${TAGS[@]}" --push .
mkdir -p dist
for mode in gateway client; do
    sed "s#image: .*#image: $1:latest#" "deploy/compose.$mode.yml" > "dist/compose.$mode.yml"
done
echo "XONG. Compose để dán ở máy khác: $PWD/dist/compose.gateway.yml và compose.client.yml"
