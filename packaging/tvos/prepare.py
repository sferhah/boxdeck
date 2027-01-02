"""What Apple TV needs changed, made in the copy build.sh builds from: prepare.py PACKAGES WORK_FOLDER (PACKAGES: where pub keeps them)

- fvp, the video library: its iPhone code also runs on Apple TV, but its package doesn't say so.
- media_kit, the second player: its iPhone code as well, with MPVKit's mpv (LGPL), since its own isn't built for Apple TV. What keeps
  the screen on (wakelock_plus) is left out: it has nothing for Apple TV, and the app does that itself.
- the Apple TV halves of the other packages, by fluttertv.dev.
- boxdeck_players (the folder players beside this file): AVPlayer and VLC, which only Apple TV has.
Each change stops with an error if the text it expects has changed: a new version of fvp is to be looked at again."""
import os
import re
import shutil
import sys

PACKAGES = {"flutter_secure_storage_tvos": "0.0.3", "package_info_plus_tvos": "0.0.2", "path_provider_tvos": "0.0.3",
            "shared_preferences_tvos": "0.0.3"}


def change(path: str, *pairs: tuple[str, str]) -> None:
    with open(path, encoding="utf-8") as f:
        text = f.read()
    for old, new in pairs:
        if text.count(old) != 1:
            sys.exit("%s: expected once, found %d times: %s" % (path, text.count(old), old))
        text = text.replace(old, new)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def fvp(source: str, to: str) -> None:
    shutil.rmtree(to, ignore_errors=True)
    os.makedirs(to)
    shutil.copytree(os.path.join(source, "lib"), os.path.join(to, "lib"))
    shutil.copytree(os.path.join(source, "darwin", "fvp"), os.path.join(to, "tvos"), ignore=shutil.ignore_patterns(".*"))
    for name in ("LICENSE", "README.md", "CHANGELOG.md", "pubspec.yaml"):
        shutil.copy(os.path.join(source, name), to)
    for name in ("lib.dart", "extensions.dart"):
        change(os.path.join(to, "lib", "src", name), ("      case 'ios':\n", "      case 'ios':\n      case 'tvos':\n"))
    change(os.path.join(to, "tvos", "Package.swift"), (".when(platforms: [.iOS])", ".when(platforms: [.iOS, .tvOS])"),
           ("    platforms: [\n", "    platforms: [\n        .tvOS(\"15.0\"),\n"))
    # its own thread tells of each picture, and this engine stops the app unless the main one does
    change(os.path.join(to, "tvos", "Sources", "fvp", "FvpPlugin.mm"),
           ("        setRenderCallback([this, texReg](void* opaque){",
            "        const auto texId = texId_;\n        setRenderCallback([this, texReg, texId](void* opaque){"),
           ("            [texReg textureFrameAvailable:texId_];",
            "            dispatch_async(dispatch_get_main_queue(), ^{ [texReg textureFrameAvailable:texId]; });"))
    path = os.path.join(to, "pubspec.yaml")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    text, n = re.subn(r"(?m)^    platforms:\n(?:      .*\n)+", "    platforms:\n      tvos:\n        pluginClass: FvpPlugin\n", text)
    if n != 1:
        sys.exit("fvp's pubspec.yaml: no list of platforms")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


MPVKIT = "1.1.1"
MEDIA_KIT_PACKAGE = """// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "media_kit_video",
    platforms: [.tvOS("15.0")],
    products: [.library(name: "media-kit-video", type: .dynamic, targets: ["media_kit_video"])],
    dependencies: [
        .package(name: "FlutterFramework", path: "../FlutterFramework"),
        .package(url: "https://github.com/mpvkit/MPVKit.git", exact: "%s"),
    ],
    targets: [
        .target(name: "media_kit_video", dependencies: [
            .product(name: "FlutterFramework", package: "FlutterFramework"),
            .product(name: "MPVKit", package: "MPVKit"),
        ]),
    ]
)
""" % MPVKIT
NO_WAKELOCK = """/// Nothing keeps the screen on here: the app does.
class Wakelock {
  void enable() {}
  void disable() {}
}
"""


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def media_kit(source: str, to: str) -> None:
    shutil.rmtree(to, ignore_errors=True)
    shutil.copytree(source, to)
    # the library is inside the other package's: it is built into it
    change(os.path.join(to, "lib", "src", "player", "native", "core", "native_library.dart"),
           ("      'android': [\n", "      'tvos': [\n        'media-kit-video.framework/media-kit-video',\n      ],\n      'android': [\n"),
           ("            'android':\n", "            'tvos': 'Cannot find media-kit-video.framework.',\n            'android':\n"))
    for path in (("media_kit.dart",), ("player", "player.dart")):
        change(os.path.join(to, "lib", "src", *path), ("UniversalPlatform.isIOS", "!UniversalPlatform.isWeb"))
    change(os.path.join(to, "lib", "src", "player", "native", "utils", "temp_file.dart"), ("Platform.isIOS", "!Platform.isAndroid"))


def media_kit_video(source: str, to: str) -> None:
    shutil.rmtree(to, ignore_errors=True)
    os.makedirs(to)
    shutil.copytree(os.path.join(source, "lib"), os.path.join(to, "lib"))
    for name in ("LICENSE", "README.md", "CHANGELOG.md", "pubspec.yaml"):
        shutil.copy(os.path.join(source, name), to)
    swift = os.path.join(to, "tvos", "Sources", "media_kit_video")
    shutil.copytree(os.path.join(source, "ios", "Classes", "plugin"), swift)
    for folder, _, names in os.walk(swift):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, encoding="utf-8") as f:
                text = f.read()
            write(path, "import CoreVideo\nimport Foundation\nimport Libmpv\nimport OpenGLES\n" + text)
    write(os.path.join(to, "tvos", "Package.swift"), MEDIA_KIT_PACKAGE)
    write(os.path.join(to, "lib", "src", "utils", "wakelock.dart"), NO_WAKELOCK)
    change(os.path.join(to, "lib", "src", "video_controller", "native_video_controller", "real.dart"), ("Platform.isIOS;", "Platform.operatingSystem == 'tvos';"))
    path = os.path.join(to, "pubspec.yaml")
    change(path, ("  wakelock_plus: ^1.1.6\n", ""))
    with open(path, encoding="utf-8") as f:
        text = f.read()
    text, n = re.subn(r"(?m)^    platforms:\n(?:      .*\n?)+", "    platforms:\n      tvos:\n        pluginClass: MediaKitVideoPlugin\n", text)
    if n != 1:
        sys.exit("media_kit_video's pubspec.yaml: no list of platforms")
    write(path, text)


def app(folder: str) -> None:
    path = os.path.join(folder, "pubspec.yaml")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    text = re.sub(r"(?m)^  media_kit_libs.*\n", "", text)  # mpv itself, for the other systems
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    change(path, ("\ndev_dependencies:\n", "".join("  %s: %s\n" % p for p in PACKAGES.items())
                  + "  boxdeck_players:\n    path: ../players\n\ndependency_overrides:\n" + "".join("  %s:\n    path: ../%s\n" % (p, p) for p in ("fvp", "media_kit", "media_kit_video")) + "\ndev_dependencies:\n"))


if __name__ == "__main__":
    packages, work = sys.argv[1:]
    with open(os.path.join(work, "app", "pubspec.lock"), encoding="utf-8") as f:
        lock = f.read()
    for name, make in (("fvp", fvp), ("media_kit", media_kit), ("media_kit_video", media_kit_video)):
        version = re.search(r'(?ms)^  %s:\n.*?^    version: "([^"]+)"' % name, lock)
        if not version:
            sys.exit("pubspec.lock: no " + name)
        source = os.path.join(packages, "%s-%s" % (name, version[1]))
        if not os.path.isdir(source):
            sys.exit("%s isn't there: flutter-tvos pub cache add %s --version %s" % (source, name, version[1]))
        make(source, os.path.join(work, name))
    app(os.path.join(work, "app"))
