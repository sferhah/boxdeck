"""What Apple TV needs changed, made in the copy build.sh builds from: prepare.py FVP_PACKAGE WORK_FOLDER

- fvp, the video library: its iPhone code also runs on Apple TV, but its package doesn't say so.
- media_kit, the second player, is left out: a package it needs (wakelock_plus) has nothing for Apple TV.
- the Apple TV halves of the other packages, by fluttertv.dev.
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


def app(folder: str) -> None:
    path = os.path.join(folder, "pubspec.yaml")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    text = re.sub(r"(?m)^  media_kit.*\n", "", text)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    change(path, ("\ndev_dependencies:\n", "".join("  %s: %s\n" % p for p in PACKAGES.items())
                  + "\ndependency_overrides:\n  fvp:\n    path: ../fvp\n\ndev_dependencies:\n"))
    players = os.path.join(folder, "lib", "players")
    os.remove(os.path.join(players, "media_kit_engine.dart"))
    change(os.path.join(players, "engine.dart"), ("import 'media_kit_engine.dart';\n", ""), ("    if (defaultTargetPlatform != TargetPlatform.linux) 'media_kit': 'media_kit',\n", ""),
           ("        'media_kit' => MediaKitEngine(),\n", ""))


if __name__ == "__main__":
    fvp(sys.argv[1], os.path.join(sys.argv[2], "fvp"))
    app(os.path.join(sys.argv[2], "app"))
