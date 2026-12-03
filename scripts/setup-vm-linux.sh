#!/usr/bin/env bash
# 为 virtual-machines 组件准备 Ubuntu/KVM 宿主。可重复执行，不覆盖既有基础镜像或 SSH key。
set -euo pipefail

cd "$(dirname "$0")/.."
REPO_ROOT=$(pwd)
RUN_USER=$(id -un)
DEFAULT_DATA_ROOT="$(dirname "$REPO_ROOT")/$(basename "$REPO_ROOT")-data"
DATA_ROOT=${DATA_ROOT:-$DEFAULT_DATA_ROOT}
DATA_ROOT=$(realpath -m "$DATA_ROOT")
if [[ "$DATA_ROOT" == "$REPO_ROOT" || "$DATA_ROOT" == "$REPO_ROOT/"* || "$REPO_ROOT" == "$DATA_ROOT/"* ]]; then
  echo "DATA_ROOT 必须与部署目录完全分离：$DATA_ROOT（部署目录 $REPO_ROOT）" >&2
  exit 2
fi
DEFAULT_SECRETS_ROOT="$(dirname "$REPO_ROOT")/$(basename "$REPO_ROOT")-secrets"
SECRETS_ROOT=${CHRONICLER_SECRETS_DIR:-$DEFAULT_SECRETS_ROOT}
SECRETS_ROOT=$(realpath -m "$SECRETS_ROOT")
if [[ "$SECRETS_ROOT" == "$REPO_ROOT" || "$SECRETS_ROOT" == "$REPO_ROOT/"* || "$REPO_ROOT" == "$SECRETS_ROOT/"* ]]; then
  echo "CHRONICLER_SECRETS_DIR 必须与部署目录完全分离：$SECRETS_ROOT（部署目录 $REPO_ROOT）" >&2
  exit 2
fi
IMAGE=noble-server-cloudimg-amd64.img
IMAGE_URL="https://cloud-images.ubuntu.com/noble/current/$IMAGE"
SUMS_URL=https://cloud-images.ubuntu.com/noble/current/SHA256SUMS
VM_ROOT=/var/lib/libvirt/images/chronicler
BASE_IMAGE="$VM_ROOT/$IMAGE"
STORAGE_ROOT="$VM_ROOT/runs"
KEY_ROOT="$SECRETS_ROOT/virtual-machines"
KEY_FILE="$KEY_ROOT/id_ed25519"

sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  qemu-kvm libvirt-daemon-system libvirt-clients virtinst cloud-image-utils ovmf \
  curl ca-certificates acl
sudo usermod -aG kvm,libvirt "$RUN_USER"
sudo systemctl enable --now libvirtd
sudo virsh net-start default >/dev/null 2>&1 || true
sudo virsh net-autostart default >/dev/null
sudo install -d -o "$RUN_USER" -g libvirt -m 2770 "$VM_ROOT" "$STORAGE_ROOT"
sudo setfacl -m u:libvirt-qemu:rx "$VM_ROOT"
sudo setfacl -m u:libvirt-qemu:rwx,d:u:libvirt-qemu:rwx "$STORAGE_ROOT"

if [[ ! -f "$BASE_IMAGE" ]]; then
  TMP_DIR=$(mktemp -d)
  trap 'rm -rf -- "$TMP_DIR"' EXIT
  curl -fsSL "$IMAGE_URL" -o "$TMP_DIR/$IMAGE"
  curl -fsSL "$SUMS_URL" -o "$TMP_DIR/SHA256SUMS"
  (
    cd "$TMP_DIR"
    grep -E "[ *]${IMAGE}$" SHA256SUMS | sha256sum -c -
  )
  sudo install -o "$RUN_USER" -g libvirt -m 0660 "$TMP_DIR/$IMAGE" "$BASE_IMAGE"
fi
sudo setfacl -m u:libvirt-qemu:r,u:"$RUN_USER":rw "$BASE_IMAGE"

install -d -m 0700 "$KEY_ROOT"
if [[ ! -f "$KEY_FILE" ]]; then
  ssh-keygen -q -t ed25519 -N '' -C chronicler-vm -f "$KEY_FILE"
fi
chmod 0600 "$KEY_FILE"
chmod 0644 "$KEY_FILE.pub"

cat <<EOF
Linux/KVM 基础环境已准备。重新登录以取得 kvm/libvirt 组权限，然后在 Chronicler 配置中使用：
VM_LIBVIRT_URI=qemu:///system
VM_STORAGE_ROOT=$STORAGE_ROOT
VM_BASE_IMAGE=$BASE_IMAGE
VM_SSH_PUBLIC_KEY_PATH=$KEY_FILE.pub
VM_NETWORK=default

Jenkins SSH 私钥凭据使用：$KEY_FILE
验证：python chronicler/components/virtual-machines/hooks/vm.py probe
EOF
