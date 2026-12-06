#!/bin/sh
# Rip Station (NAS) start-up: makes sure Python is there, records what it found, then runs the app.
mkdir -p /app/data
{
  echo "== start $(date)"
  if ! command -v python3 >/dev/null 2>&1; then
    if command -v apk >/dev/null 2>&1; then apk add --no-cache python3 tzdata
    elif command -v apt-get >/dev/null 2>&1; then apt-get update && apt-get install -y --no-install-recommends python3 tzdata
    fi
  fi
  python3 --version
  ls -la /dev/sr* /dev/sg* 2>&1
  for p in /opt/makemkv/bin/makemkvcon /usr/bin/makemkvcon /usr/local/bin/makemkvcon; do [ -x "$p" ] && echo "found $p"; done
  command -v makemkvcon
  id
  ls -ld /media/movies /media/tv /media/home /app
} > /app/data/start.log 2>&1
# Extra readers for family discs (Video CDs, music CDs, odd disc formats). Installed in the background so the
# app starts right away; they are only needed when such a disc goes in.
(
  if command -v apk >/dev/null 2>&1; then
    for pkg in libcdio-tools libcdio-paranoia cdparanoia flac 7zip; do
      apk info -e "$pkg" >/dev/null 2>&1 || apk add --no-cache "$pkg" || echo "could not install $pkg"
    done
  fi
  # Apple TV versions of 4K discs: ffmpeg + MKVToolNix from Alpine, dovi_tool from Alpine's edge/community repository
  if command -v apk >/dev/null 2>&1; then
    for pkg in ffmpeg mkvtoolnix; do
      apk info -e "$pkg" >/dev/null 2>&1 || apk add --no-cache "$pkg" || echo "could not install $pkg"
    done
    command -v dovi_tool >/dev/null 2>&1 || apk add --no-cache dovi-tool --repository=https://dl-cdn.alpinelinux.org/alpine/edge/community || echo "could not install dovi-tool"
  fi
  echo "== tools $(date)"
  for t in cd-read cd-paranoia cdparanoia flac 7z ffmpeg mkvmerge dovi_tool; do printf '%s: ' "$t"; command -v "$t" || echo missing; done
) >> /app/data/start.log 2>&1 &
exec python3 -u /app/ripstation.py
