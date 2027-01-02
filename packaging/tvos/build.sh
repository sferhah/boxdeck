#!/bin/bash
# Builds BoxDeck TV for Apple TV, on a Mac: packaging/tvos/build.sh (the simulator), or with what flutter-tvos takes: --release...
# Flutter has no Apple TV of its own: this needs flutter-tvos (https://github.com/fluttertv/flutter-tvos, not Flutter's), in
# ~/develop/flutter-tvos or where FLUTTER_TVOS says, Xcode with its tvOS platform, and CocoaPods.
# It works in a copy, ~/boxdeck-tvos-build: what only Apple TV needs must not reach the packages of the other systems.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
work=$HOME/boxdeck-tvos-build
export PATH=${FLUTTER_TVOS:-$HOME/develop/flutter-tvos}/bin:/opt/homebrew/bin:$PATH LANG=en_US.UTF-8
command -v flutter-tvos >/dev/null || { echo "flutter-tvos isn't there: see the first lines of this file"; exit 1; }
[ $# -gt 0 ] || set -- --simulator --debug

mkdir -p "$work"
# what the builds made stays, so the next one is faster
rsync -a --delete --exclude /build --exclude /.dart_tool --exclude /.flutter-plugins-dependencies --exclude '/tvos/Pods' --exclude '/tvos/Flutter/*' \
  --exclude '/tvos/Runner/GeneratedPluginRegistrant.*' --exclude /android --exclude /ios --exclude /windows --exclude /linux "$repo/app/" "$work/app/"
mkdir -p "$work/app/tvos/Flutter"
cp "$repo"/app/tvos/Flutter/*.xcconfig "$work/app/tvos/Flutter/"

packages=${PUB_CACHE:-$HOME/.pub-cache}/hosted/pub.dev
for name in fvp media_kit media_kit_video; do
  version=$(awk -v name="  $name:" '$0 == name {here = 1} here && /version:/ {gsub(/"/, "", $2); print $2; exit}' "$repo/app/pubspec.lock")
  [ -d "$packages/$name-$version" ] || flutter-tvos pub cache add "$name" --version "$version"
done
# VLC's library for Apple TV, VideoLAN's own (LGPL 2.1)
vlc=TVVLCKit-3.0-20260930-0854 sum=07892cae8e59e95a23f1fcf11692f802eae106312aa5ad9782faa2556b2d65d5
if [ ! -d "$work/vlc/$vlc" ]; then
  mkdir -p "$work/vlc"
  curl -fsSL -o "$work/vlc/kit.tar.xz" "https://download.videolan.org/cocoapods/prod/$vlc.tar.xz"
  echo "$sum  $work/vlc/kit.tar.xz" | shasum -a 256 -c -
  rm -rf "$work/vlc/part" && mkdir "$work/vlc/part"
  tar -xf "$work/vlc/kit.tar.xz" -C "$work/vlc/part"
  mv "$work/vlc/part" "$work/vlc/$vlc" && rm "$work/vlc/kit.tar.xz"
fi
rsync -a --delete --exclude TVVLCKit.xcframework --exclude /tvos/Sources/VlcCore/libvlc "$repo/packaging/tvos/players/" "$work/players/"
rsync -a --delete "$work/vlc/$vlc/TVVLCKit-binary/TVVLCKit.xcframework" "$work/players/tvos/"
mkdir -p "$work/players/tvos/Sources/VlcCore/libvlc"
rsync -a "$work/players/tvos/TVVLCKit.xcframework/tvos-arm64/TVVLCKit.framework/Headers/vlc" "$work/players/tvos/Sources/VlcCore/libvlc/"

python3 "$repo/packaging/tvos/prepare.py" "$packages" "$work"

cd "$work/app"
flutter-tvos build tvos "$@"
echo "Built: $work/app/build/tvos"
