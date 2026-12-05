#!/bin/sh
set -eu

active=/tmp/chronicler-routes.conf
desired=/managed/routes.conf
previous=/tmp/chronicler-routes.previous
attempt=/tmp/chronicler-routes.attempt
rejected=/tmp/chronicler-routes.rejected

if [ "${LAN_SSO_REQUIRED:-false}" = true ] && [ "${LAN_SCHEME:-http}" != https ]; then
    echo 'Gateway SSO requires HTTPS' >&2
    exit 1
fi

config=/etc/nginx/nginx.conf
case "${LAN_SCHEME:-http}" in
    http) ;;
    https)
        sed -e 's|listen 8080;|listen 8080 ssl; ssl_certificate /gateway/tls/cert.pem; ssl_certificate_key /gateway/tls/key.pem;|' \
            "$config" > /tmp/chronicler-nginx-tls.conf
        config=/tmp/chronicler-nginx-tls.conf
        ;;
    *) echo 'Invalid LAN_SCHEME' >&2; exit 1 ;;
esac

: > "$active"
: > "$attempt"

watch_routes() {
    while sleep 2; do
        if [ ! -f "$desired" ] || cmp -s "$desired" "$attempt"; then
            continue
        fi
        cp "$desired" "$attempt"
        cp "$active" "$previous"
        cp "$attempt" "$active"
        if ! nginx -c "$config" -t || ! nginx -c "$config" -s reload; then
            cp "$previous" "$active"
            sha256sum "$attempt" | cut -d ' ' -f 1 > "$rejected"
            echo "Managed route configuration rejected" >&2
        else
            : > "$rejected"
        fi
    done
}

# Check an existing snapshot before Nginx opens its listener.
if [ -f "$desired" ]; then
    cp "$desired" "$attempt"
    cp "$attempt" "$active"
    if ! nginx -c "$config" -t; then
        : > "$active"
        sha256sum "$attempt" | cut -d ' ' -f 1 > "$rejected"
    fi
fi
watch_routes &
exec nginx -c "$config" -g 'daemon off;'
