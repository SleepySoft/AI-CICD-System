#!/bin/sh
set -eu

active=/tmp/chronicler-routes.conf
desired=/managed/routes.conf
previous=/tmp/chronicler-routes.previous
attempt=/tmp/chronicler-routes.attempt
rejected=/tmp/chronicler-routes.rejected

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
        if ! nginx -t || ! nginx -s reload; then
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
    if ! nginx -t; then
        : > "$active"
        sha256sum "$attempt" | cut -d ' ' -f 1 > "$rejected"
    fi
fi
watch_routes &
exec nginx -g 'daemon off;'
