#!/bin/sh
# Launcher inside the Flatpak (and for running from the source tree).
here="$(dirname "$(readlink -f "$0")")"
for d in /app/share/bibdesklinux "$here/.."; do
    if [ -d "$d/bibdesklinux" ]; then
        export PYTHONPATH="$d${PYTHONPATH:+:$PYTHONPATH}"
        break
    fi
done
exec python3 -m bibdesklinux "$@"
