#!/bin/bash
# Builds BoxDeck TV and installs it as a Flatpak for this user, without root. Needs, from Flathub (flatpak install --user):
# org.flatpak.Builder, org.freedesktop.Sdk//25.08, org.freedesktop.Platform//25.08, org.freedesktop.Sdk.Extension.llvm21//25.08.
# Run it in a copy of the repository. Flutter and the packages are kept in ~/boxdeck-build.
set -euo pipefail
FLUTTER=3.50.4
here=$(cd "$(dirname "$0")" && pwd)
repo=$(dirname "$(dirname "$here")")
work=$HOME/boxdeck-build
id=io.github.sferhah.boxdeck
mkdir -p "$work"
if [ ! -x "$work/flutter/bin/flutter" ]; then
  curl -fsSL --retry 3 -o "$work/flutter.tar.xz" "https://storage.googleapis.com/flutter_infra_release/releases/stable/linux/flutter_linux_$FLUTTER-stable.tar.xz"
  tar -xJf "$work/flutter.tar.xz" -C "$work"
  rm "$work/flutter.tar.xz"
fi
nice flatpak run --user --share=network --filesystem="$work" --filesystem="$repo" --env=PUB_CACHE="$work/pub" \
  --env=APP="$repo/app" --env=WORK="$work" --command=bash org.freedesktop.Sdk//25.08 -c '
    set -e
    export PATH=/usr/lib/sdk/llvm21/bin:$WORK/flutter/bin:$PATH
    export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$WORK/flutter"
    cd "$APP"
    flutter --disable-analytics >/dev/null
    flutter pub get --enforce-lockfile
    flutter build linux --release'
rm -rf "$work/package"
mkdir -p "$work/package/stage"
cp "$here/$id.yml" "$work/package/"
cp "$here/$id.desktop" "$here/$id.metainfo.xml" "$work/package/stage/"
cp "$repo/plugin/BoxDeck/web/icons/watch.svg" "$work/package/stage/icon.svg"
cp -a "$repo/app/build/linux/x64/release/bundle" "$work/package/stage/bundle"
cd "$work/package"
flatpak run --user org.flatpak.Builder --user --install --force-clean build "$id.yml"
echo "Installed: flatpak run $id"
