#!/bin/sh
# Installs or updates BoxDeck on an Enigma2 receiver, from its latest release on GitHub:
#   wget -qO- https://raw.githubusercontent.com/sferhah/boxdeck/main/install.sh | sh
# It downloads the package, checks it, and gives it to opkg. It doesn't restart the TV interface.

REPO=sferhah/boxdeck

fail() { echo "BoxDeck: $1" >&2; exit 1; }

fetch() {  # address, file
  if command -v curl >/dev/null 2>&1; then curl -fsSL -o "$2" "$1"; else wget -q -O "$2" "$1"; fi
}

# All in a function called on the last line: a download cut short runs nothing
main() {
  [ "$(id -u)" = 0 ] || fail "run this as root"
  command -v opkg >/dev/null 2>&1 || fail "this system has no opkg: BoxDeck needs an Enigma2 image that uses it"
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null || fail "this image needs Python 3.9 or newer"

  dir=$(mktemp -d /tmp/boxdeck-install.XXXXXX) || fail "can't write to /tmp"
  trap 'rm -rf "$dir"' EXIT

  fetch "https://api.github.com/repos/$REPO/releases/latest" "$dir/release" || fail "can't reach GitHub (is the receiver's clock right?)"
  tr ',' '\n' < "$dir/release" > "$dir/lines"
  url=$(sed -n 's/.*"browser_download_url": *"\(https:[^"]*_all\.ipk\)".*/\1/p' "$dir/lines" | head -n 1)
  sum=$(sed -n 's/.*"digest": *"sha256:\([0-9a-f]*\)".*/\1/p' "$dir/lines" | head -n 1)
  [ -n "$url" ] && [ -n "$sum" ] || fail "no package found in the latest release"

  ipk="$dir/${url##*/}"
  new=${ipk%_all.ipk}; new=${new##*_}
  if [ "$(opkg status enigma2-plugin-extensions-boxdeck 2>/dev/null | sed -n 's/^Version: //p')" = "$new" ]; then
    echo "BoxDeck $new is already installed, and it is the newest version"
    return 0
  fi
  echo "Downloading ${url##*/}"
  fetch "$url" "$ipk" || fail "the download failed"
  [ "$(sha256sum "$ipk" | cut -d ' ' -f 1)" = "$sum" ] || fail "the download is damaged: try again"

  opkg update >/dev/null 2>&1 || echo "The image's package lists could not all be refreshed; trying anyway"
  opkg install "$ipk" || fail "opkg could not install it (see above)"
}

main
