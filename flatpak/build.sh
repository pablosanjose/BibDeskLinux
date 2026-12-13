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
# pypdfium2 renders the PDF previews (the GNOME runtime has no Poppler): a wheel
# with PDFium built in, unpacked next to the app's package. Keep in step with the manifest.
PDFIUM_VERSION=5.15.2
case "$(uname -m)" in
    x86_64) whl_sha=dc31aea5b0fb9fefc9b537a65f4113980b2c40798445736a7e6565bc85161e37
            whl_url=https://files.pythonhosted.org/packages/c8/e5/2e668bc1bc6fe22f9006694b5571a2dd2c9b874d6a21d16ee839c8f7f6ea/pypdfium2-$PDFIUM_VERSION-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl ;;
    aarch64) whl_sha=dd46e93c0c3a73f6cea8489baff6d77a5d0759dd53fbbce0aeb49c91830176fc
             whl_url=https://files.pythonhosted.org/packages/03/1f/7a18e64c50049dce8512239bcdb9f8469d0a0c352dd42ae85b6b01d143f8/pypdfium2-$PDFIUM_VERSION-py3-none-manylinux_2_17_aarch64.manylinux2014_aarch64.whl ;;
    *) whl_url= ;;
esac
if [ -n "$whl_url" ]; then
    whl="$work/$(basename "$whl_url")"
    [ -f "$whl" ] || curl -fsSL -o "$whl" "$whl_url"
    echo "$whl_sha  $whl" | sha256sum -c --quiet
    python3 -m zipfile -e "$whl" "$f/share/bibdesklinux"
else
    echo "No pypdfium2 wheel for $(uname -m): PDF previews will be off."
fi
install -Dm644 "$src/data/$APP.desktop" -t "$f/share/applications"
install -Dm644 "$src/data/$APP.metainfo.xml" -t "$f/share/metainfo"
install -Dm644 "$src/data/$APP.svg" -t "$f/share/icons/hicolor/scalable/apps"
# D-Bus activation (the scripting interface): Flatpak exports this file, rewriting its Exec
install -Dm644 "$src/data/$APP.service" -t "$f/share/dbus-1/services"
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
# the session bus reads service files at start: make it see this one now
dbus-send --session --type=method_call --dest=org.freedesktop.DBus /org/freedesktop/DBus \
    org.freedesktop.DBus.ReloadConfig 2>/dev/null || true
echo "Installed. Run: flatpak run $APP   (or find BibDesk Linux in the app grid)"
