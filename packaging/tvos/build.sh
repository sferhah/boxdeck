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

version=$(awk '/^  fvp:/ {here = 1} here && /version:/ {gsub(/"/, "", $2); print $2; exit}' "$repo/app/pubspec.lock")
cache=${PUB_CACHE:-$HOME/.pub-cache}/hosted/pub.dev/fvp-$version
[ -d "$cache" ] || flutter-tvos pub cache add fvp --version "$version"
python3 "$repo/packaging/tvos/prepare.py" "$cache" "$work"

cd "$work/app"
flutter-tvos build tvos "$@"
echo "Built: $work/app/build/tvos"
