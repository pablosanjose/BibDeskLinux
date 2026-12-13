#!/bin/bash
# Build the Flatpak with only the GNOME runtime (no SDK, no flatpak-builder: the
# app is Python, nothing is compiled), and install it for this user.
#
#   flatpak/build.sh            build and install
#   flatpak/build.sh --bundle   also write BibDeskLinux.flatpak (a single-file bundle)
set -euo pipefail
APP=io.github.pablosanjose.BibDeskLinux
RUNTIME=org.gnome.Platform
VERSION=49
src="$(cd "$(dirname "$0")/.." && pwd)"
work="${BUILD_DIR:-$src/.flatpak-build}"
rm -rf "$work/app"
mkdir -p "$work"
flatpak info "$RUNTIME//$VERSION" >/dev/null || { echo "Install the runtime first: flatpak install flathub $RUNTIME//$VERSION"; exit 1; }
flatpak build-init "$work/app" "$APP" "$RUNTIME" "$RUNTIME" "$VERSION"
f="$work/app/files"
install -Dm755 "$src/flatpak/bibdesklinux.sh" "$f/bin/bibdesklinux"
mkdir -p "$f/share/bibdesklinux"
cp -r "$src/bibdesklinux" "$f/share/bibdesklinux/"
find "$f/share/bibdesklinux" -name __pycache__ -prune -exec rm -rf {} +
install -Dm644 "$src/data/$APP.desktop" -t "$f/share/applications"
install -Dm644 "$src/data/$APP.metainfo.xml" -t "$f/share/metainfo"
install -Dm644 "$src/data/$APP.svg" -t "$f/share/icons/hicolor/scalable/apps"
flatpak build "$work/app" python3 -m compileall -q /app/share/bibdesklinux
flatpak build-finish "$work/app" --command=bibdesklinux \
    --share=ipc --socket=wayland --socket=fallback-x11 --device=dri \
    --filesystem=home --share=network
flatpak build-export "$work/repo" "$work/app"
flatpak --user remote-add --if-not-exists --no-gpg-verify bibdesklinux-local "$work/repo"
if flatpak --user info "$APP" >/dev/null 2>&1; then
    flatpak --user update -y --noninteractive "$APP"
else
    flatpak --user install -y --noninteractive bibdesklinux-local "$APP"
fi
if [ "${1:-}" = "--bundle" ]; then
    flatpak build-bundle "$work/repo" "$src/BibDeskLinux.flatpak" "$APP"
    echo "Bundle: $src/BibDeskLinux.flatpak"
fi
echo "Installed. Run: flatpak run $APP   (or find BibDesk Linux in the app grid)"
