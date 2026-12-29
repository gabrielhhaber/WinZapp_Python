#!/bin/sh
set -eu

# Ensure AT-SPI2 remains enabled so Orca can inspect GTK widgets.
export NO_AT_BRIDGE="${NO_AT_BRIDGE:-0}"

# Ensure Chromium inside WPPConnect works without a setuid sandbox inside Flatpak.
export PUPPETEER_DISABLE_SANDBOX=1

# Prefer native Wayland when available, falling back cleanly to X11.
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -z "${GDK_BACKEND:-}" ]; then
  export GDK_BACKEND="wayland,x11"
fi

exec /app/share/winzapp/WinZapp "$@"
