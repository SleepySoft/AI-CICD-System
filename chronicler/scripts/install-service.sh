#!/usr/bin/env bash
# 将 Chronicler supervisor 注册为 systemd 服务（ADR-0020）。
# 用法：bash chronicler/scripts/install-service.sh [--user|--system]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
REPO="$(dirname "$ROOT")"
PYTHON="$ROOT/.venv/bin/python"
UNIT=chronicler.service

read_config() {
    if [[ -f "$REPO/.env" ]]; then
        awk -v key="$1" '$0 ~ "^[[:space:]]*" key "[[:space:]]*=" {
            sub(/^[^=]*=[[:space:]]*/, ""); sub(/[[:space:]]*$/, ""); print; exit
        }' "$REPO/.env"
    fi
}

scope="${CHRONICLER_SERVICE_SCOPE:-$(read_config CHRONICLER_SERVICE_SCOPE)}"
scope="${scope:-user}"
case "${1:-}" in
    --user|--system) scope="${1#--}"; shift ;;
esac
if (( $# )) || [[ "$scope" != user && "$scope" != system ]]; then
    echo "用法：bash chronicler/scripts/install-service.sh [--user|--system]" >&2
    exit 2
fi
if [[ ! -x "$PYTHON" ]]; then
    echo "找不到 Chronicler Python 环境：$PYTHON" >&2
    exit 1
fi

temp_dir="$(mktemp -d)"
trap 'rm -f "$temp_dir/$UNIT"; rmdir "$temp_dir"' EXIT
unit_path="$temp_dir/$UNIT"
workdir="${REPO//%/%%}"
executable="${PYTHON//%/%%}"
executable="${executable//\\/\\\\}"
executable="${executable//\"/\\\"}"

cat > "$unit_path" <<EOF
[Unit]
Description=Chronicler supervisor
EOF

target=default.target
if [[ "$scope" == system ]]; then
    service_user="${CHRONICLER_SERVICE_USER:-$(read_config CHRONICLER_SERVICE_USER)}"
    service_user="${service_user:-${SUDO_USER:-$(id -un)}}"
    if [[ ! "$service_user" =~ ^[a-zA-Z_][a-zA-Z0-9_.-]*$ ]] ||
       ! service_uid="$(id -u "$service_user")" || [[ "$service_uid" == 0 ]]; then
        echo "请通过 CHRONICLER_SERVICE_USER 指定现有的非 root 用户。" >&2
        exit 1
    fi
    if [[ "$(systemctl show docker.service -p LoadState --value)" == loaded ]]; then
        printf 'Wants=docker.service\nAfter=docker.service\n' >> "$unit_path"
    fi
    target=multi-user.target
fi

printf '\n[Service]\n' >> "$unit_path"
if [[ "$scope" == system ]]; then
    printf 'User=%s\nGroup=%s\n' "$service_user" "$(id -gn "$service_user")" >> "$unit_path"
    if getent group docker >/dev/null; then
        printf 'SupplementaryGroups=docker\n' >> "$unit_path"
    fi
fi

cat >> "$unit_path" <<EOF
WorkingDirectory=$workdir
Environment=PYTHONUNBUFFERED=1
ExecStart="$executable" -m chronicler serve
Restart=on-failure
RestartSec=5

[Install]
WantedBy=$target
EOF

if [[ "$scope" == system ]]; then
    systemd-analyze verify "$unit_path"
    admin=()
    if (( EUID != 0 )); then
        admin=(sudo)
    fi
    if systemctl --user is-active --quiet "$UNIT" ||
       [[ "$(systemctl --user is-enabled "$UNIT" 2>/dev/null || :)" == enabled ]]; then
        echo "用户服务仍在运行或已启用，请先执行 systemctl --user disable --now $UNIT。" >&2
        exit 1
    fi
    if ! cmp -s "$unit_path" "/etc/systemd/system/$UNIT"; then
        "${admin[@]}" install -m 0644 "$unit_path" "/etc/systemd/system/$UNIT"
    fi
    if [[ "$(systemctl show "$UNIT" -p Transient --value)" == yes ]]; then
        "${admin[@]}" systemctl stop "$UNIT"
    fi
    "${admin[@]}" systemctl daemon-reload
    "${admin[@]}" systemctl enable --now "$UNIT"
    echo "已注册为系统服务。查看状态：systemctl status $UNIT"
else
    if systemctl is-active --quiet "$UNIT" ||
       [[ "$(systemctl is-enabled "$UNIT" 2>/dev/null || :)" == enabled ]]; then
        echo "系统服务仍在运行或已启用，请继续使用系统服务以避免重复启动。" >&2
        exit 1
    fi
    unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
    install -d "$unit_dir"
    install -m 0644 "$unit_path" "$unit_dir/$UNIT"
    systemctl --user daemon-reload
    systemctl --user enable --now "$UNIT"
    echo "已注册为用户服务。查看状态：systemctl --user status $UNIT"
    echo "开机启动且无需登录：sudo loginctl enable-linger $(id -un)"
fi
