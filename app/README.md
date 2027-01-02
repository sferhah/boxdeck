# BoxDeck TV

The app of BoxDeck, the receiver's plugin, and of any server that answers as [docs/PROTOCOL.md](../docs/PROTOCOL.md) says. It watches the receiver's channels without a browser: the same as BoxDeck's Watch page, and it reconnects by itself.

**Windows:** [get it from the Microsoft Store](https://apps.microsoft.com/detail/9mtw3hd3dx8w) (free). A receiver needs the BoxDeck plugin.
**Linux** (Intel or AMD, 64-bit) and **Raspberry Pi** (4 or 5, 64-bit): [both files](https://github.com/sferhah/boxdeck/releases/tag/apptv-v1.0.2), with how to install them.
In progress: Android (7 or later) and Android TV / Google TV, then iOS.

- `lib/relay.dart`: fetches the stream for the player, on this device only: one quality of an IPTV channel, why a
  channel fails, and an end to connections that went silent.
- `lib/watch.dart`: what is watched, and keeping it playing. No screens.
- `lib/find.dart`: finds the receivers of the home network for the first screen, by asking each address (nothing to install or set).
- `lib/logins.dart`: who watches on which receiver; the logins, kept encrypted by the system, and the certificates the person trusts.
- `lib/updates.dart`: at each start, whether a newer version is published where this system's comes from: GitHub's releases on Linux, the Microsoft
  Store on Windows (asked through Windows: `windows/runner/store_update.cpp`). `--version=0.9.0` shows what an old app would say (Linux).
- `lib/players/`: the video libraries behind one small interface: fvp (used) and media_kit, which is mpv (`--player=media_kit`, to try it; not in the Linux build).
  How they compare: [below](#the-players-compared). On Android there are ExoPlayer and VLC too, on Apple TV AVPlayer and VLC.
- `lib/cutter.dart`: cuts a live channel into pieces with a list (HLS), for AVPlayer: [below](#avplayer).
- About fvp: media_kit chooses its decoder by itself, and a stuck graphics card isn't noticed with it; when it says that it can't show a picture at all, fvp takes over.
  On Windows, Linux and Android the graphics card (or the phone's own chip) decodes the video, and the processor when it can't: the log says
  which (`opening video decoder`). `--decoders=FFmpeg` uses the processor only, to compare.
  Some chips and graphics cards get stuck: the picture stops and the sound goes on. After 5 s without a new picture, or 10 s with less than a quarter
  of those the stream says it has (`tooFew` in `lib/watch.dart`; log: `only ... pictures a second`), the channel is started again with the
  processor, which then makes all pictures of that kind (`h264 1920x1080`) until the app is closed (log: `stuck on`). A stuck player can't be stopped: it is
  left behind, so the app doesn't wait for it. The pictures are counted in `android/app/src/main/cpp/pictures.c`, on Android and
  Windows only. Seen in the TV emulator, with 1080i channels in Original; not on Windows yet. After a change there, check in the log that a
  good channel keeps its decoder (`AMediaCodec`, `MFT`) and that its `pictures` go up.
  On Linux the sound goes through OpenAL: the library's own choice, PulseAudio, keeps 8 ms ahead and crackles (`--sound=PulseAudio`, to compare).
- `lib/ui/`: the screens.
- `lib/i18n.dart`, `lang/`: the texts, in the first of the device's languages that is there (one file each; the English text is the key). In
  the code, `tr('A whole sentence with {0}', [value])`. `python ../tools/i18n.py --app` says what is missing, and with `--export` or
  `--import` a sheet for Excel. A file whose `"name"` is empty isn't finished: it isn't used. Arabic mirrors the screens and the arrows.

A click on a channel plays it. On a computer the picture fills the window, as on a television, and the lists are over it: a second
click on the channel, a click on the picture or Esc puts them away; a click, Left or Enter brings them back. Without them, up and
down change the channel. A channel's number, typed at any time but in the search, plays it after a short pause, or with Enter; Esc forgets it. F or a double click is the full screen. Right says what is on. In a recording or a song it also selects the time bar: until it goes (5 s without a key, or Esc), Left and Right go back and forward, and Enter pauses. Space pauses at any time. The window has no bar
of its own: its buttons come over the picture with the mouse, and its top, or the lists' titles, move it. On a phone or a tablet, the second click is the full screen.
On a phone the lists come from the side (the title above the channels), and Back leaves the full screen. On Android, Back asks before it leaves the app. The first screen has two pages:
the servers (those used here, those found on the home network, and "Add a server" for an address typed, with its certificate to accept if no known authority vouches for it),
then the users of the one chosen, and "Add a user". A login without a user name is shown as "Everything". The first page is skipped when there is only one server; "Change" returns to it.
Each line has a button that logs out and forgets: a user, or a server with all its users. A server stays listed without any.
A server's addresses (at home, its name on the internet) are one line when it gives the same number at each (`id` in [the protocol](../docs/PROTOCOL.md)): where it has a login, the app uses the one at home
when it answers. Each address keeps a login of its own, never sent to another one, since anybody can give that number: the password is typed once for each. One that was only found
on the network joins the server once somebody got in there (`lib/logins.dart`; which address is used: `_choose()` in `lib/api.dart`). "Another user or server" opens the users of the server
used last. Back, or the arrow and Esc on a computer, returns to the page before (`lib/ui/connect_page.dart`). In the background the
app stops the stream, so the receiver's tuner is free; it starts again when the app comes back. The screen stays on while a channel plays, and a computer doesn't go to sleep.

**My favourites**, the first list once it has a channel: the star beside the channel's name on a phone; on a computer the star among the controls, B, or the one at
the end of a line under the mouse; on a television OK held down. Another time takes the channel out. They are kept on the device, for each user of each server, in the order they were
added, and never sent to the server. Opened, they show what the lists they come from say of them that day (programme, name, address); if the server doesn't answer, what was known before.

**The channel's speed** (`5.8 Mbit/s`) is beside its name in the bar over the picture: on a television, and full screen elsewhere. It is what really came through the relay in the last 5 seconds (30 for a playlist,
whose pieces come all at once), so it takes 2 seconds to appear (15 for a playlist), and starts again with each channel or quality. Not for what has an end, which comes as fast as it can.

**Recordings and songs**, among IPTV channels: what the server says has an end, by a file's size or a whole playlist (`hasEnd` in `lib/relay.dart`; the player gives live channels a length of a few seconds too). A bar shows where it is and goes to another place, if its server
allows that (`lib/ui/track.dart`); it runs from left to right in every language. Paused, in the background or after a cut connection, it goes on from the same place; at its end it stops. Paused for 30 s, its connection is closed (some providers allow one only), and made again when it goes on. A "length" of
a day or more is a live stream's whose server makes one up. To try them: channels 23 and 24 of `tools/testserver.py`.

On a television (the same package: it notices by itself; `--tv` shows these screens on a computer) everything works with the remote.
It starts in the lists, over the last channel's picture:

| Key | Full screen | In the lists |
|---|---|---|
| Up, down | Previous, next channel | Move |
| OK | Shows the channels | Plays the channel, once more: full screen; opens the list |
| OK held down | The channel is a favourite, or no longer | The highlighted channel, the same |
| Left | Shows the channels | From the channels to the lists, then to the settings' button |
| Right | What is on now | From the lists to the channels; there, plays the channel in full screen |
| CH+, CH- | Next, previous channel | A page up, down |
| 0 to 9 | The channel with that number, after a short pause or with OK; Back forgets it | The same |
| Right, in a recording or a song | Selects its time bar too. Until it goes (5 s without a key, or Back): left and right, 10 seconds back or forward, faster when held; OK pauses, and goes on | As above |
| Play/pause | Stops the channel (the receiver's tuner is free), then starts it again, live; so does OK once paused | The same |
| Back | Shows the channels | Twice: leaves the app (the receiver's tuner is free then) |

The quality, another user or server, and the log are in the settings: the button above the lists, left of them, then OK; Back, left or right leaves them. Up and down in the
lists never lead there, so nobody gets in by accident. On a computer or a phone they are under the lists.

"Privacy", in the same places, opens [PRIVACY.md](../PRIVACY.md) in the browser (`lib/ui/privacy.dart`); without a browser it shows the address, and on a television
a QR code with it (`python tools/make_privacy_code.py` writes the code, if the address ever changes). Google
wants it in the app too: never move or rename that file, published apps point to it.

With BoxDeck, a user is one of its IPTV profiles: they get its lists and qualities, and can only watch. Without a user, everything is
shown, and the password is root's, if the receiver asks for one. The app remembers the users and receivers it was used with, and the
same place changes between them. A user's login lasts as long as it is used (a year without ends it), root's 30 days; the password itself is never kept. Outside the home
network, type the receiver's internet name or address: no port is needed if the router forwards 8443 or 443, the app finds which. A certificate no known authority vouches for (BoxDeck's
own) must be accepted first: its fingerprint is on BoxDeck's Security screen.

### Interlaced channels

In 1080i, each picture mixes two moments: the odd lines of one, the even lines of the next. In Original quality, what moves (a news
ticker) has small teeth. `--deinterlace` corrects it, with FFmpeg's `yadif` filter; it is off without that argument, since it is costly.
That is fvp; media_kit corrects it by itself, at almost no cost (below). A receiver's HD is converted before, and showed no teeth in what was tried.

Measured on 2026-12-27 on Windows (Ryzen AI 9 HX 370, Radeon 890M), with 30 s of a 1080i channel, in processor cores used:

| Tried | Cores | Moving text |
|---|---|---|
| Without it (MFT or D3D11 decodes) | 0.1 to 0.3 | teeth |
| **`--deinterlace`**: `FFmpeg` decodes, `yadif=mode=send_frame` | 1.1 to 1.3 | clean |
| `D3D11:copy=1`, `yadif=mode=send_frame` | 1.9 | clean |
| `FFmpeg` or `D3D11:copy=1`, `yadif=mode=send_field` (50 pictures a second) | 2.2 to 2.9 | clean |
| `MFT:d3d=11:copy=1`, `yadif=mode=send_field` | 1.9 | teeth |
| `MFT:d3d=11` without `copy=1`, `yadif` | | black picture |
| `D3D12`, `deinterlace_d3d12` | | black picture |
| `bwdif_vulkan`, after `FFmpeg:hwcontext=vulkan` or `hwupload` | | the app crashes |

Not tried: `deinterlace_vaapi`, which could do it on the graphics card on Linux.

With media_kit, a small program of ours does it on the graphics card (`lib/players/interlaced.dart`, a "user shader" of mpv), once the stream's pictures say they
are interlaced (log: `mpv: interlaced, corrected`). 25 pictures a second; `--deinterlace=no` leaves the teeth, to compare. mpv's own corrections can't be used on Windows: the library
comes without FFmpeg's `yadif`, and the decoded pictures are copied out of the graphics card (`d3d11va-copy`), which `d3d11vpp` doesn't take.
Measured on 2027-01-01 on the same computer, with 9 s of a 1080i recording (H.264, 18 Mbit/s), on Windows only:

| Tried | Cores | Moving edges |
|---|---|---|
| fvp, nothing corrected | 0.17 | teeth |
| media_kit, `--deinterlace=no` | 0.20 | teeth |
| **media_kit** | 0.24 | clean |

The same day with a receiver's 1080i channels (QVC, HSE, sonnenklar.TV, Al Jazeera English, TRT World, Sky News Arabia, Al Arabiya, MBC Masr): all clean, 0.2 to 0.35 cores.
A channel joined before its first whole picture gives errors at first; mpv would then leave the graphics card for good after 3 (Al Arabiya, about every second time), so it is
given 150 (`vd-lavc-software-fallback`). Check in the log that `Using hardware decoding` comes.

On a phone or a television there are no arguments: `--dart-define=player=media_kit` chooses it when the app is built. Tried on 2027-01-01:

- Android (a television's and a phone's emulator): the sound plays, the picture stays black (`Could not create EGL context`, `Video: no video`). Since 2027-01-02 fvp takes over then.
- A real Android phone (Realme RMX3760, Android 15): it plays, decoded by the phone (`mediacodec-copy`), two channels in Original (1920x1080) in 3.6 and 3.9 s, for 1.1 to 1.2 processor cores. Through a VPN on the phone one stuttered, with damaged packets; without it, nothing. The pictures never
  say there that they are interlaced, so our correction stays off; the moving text showed no teeth all the same, most likely because the phone's decoder corrects it. Other phones may not.
- iPhone: a 1080i channel plays, but with its teeth, though the log says `corrected`: the library draws with the processor in a simulator, where mpv's shaders do nothing. A real iPhone
  draws with OpenGL, so the correction can only be tried there.

### The players compared

State of 2027-01-02. Android, phones and televisions alike, starts with ExoPlayer (the user's choice, that day), every other system with fvp; who has chosen a player keeps it. The user wants as many players as possible. "Not tried" means just that.
The player is chosen under the picture, in a row like the qualities' (on a television in the settings: OK goes to the next one), at once and for everybody on the device (`setPlayer()` in `lib/watch.dart`);
only those the system has are shown (`PlayerEngine.names`). `--player=` on a computer and `--dart-define=player=` when it is built come before and after that choice.
ExoPlayer (AndroidX Media3, Google's own) is on Android only. It is used directly, without a Flutter package: `lib/players/exo_engine.dart` and
`Exo.kt`. Android lets it read plain HTTP from `127.0.0.1` only (`network_security_config.xml`), which is where the app gives it every stream.

VLC (libVLC 3.7.8, LGPL 2.1; version 4 is a preview) is on Android and Apple TV (there VideoLAN's TVVLCKit 3.7.4), used directly: `lib/players/vlc_engine.dart`, `Vlc.kt` and `packaging/tvos/players/`.
AVPlayer, Apple's own, is on Apple TV only: `lib/players/av_engine.dart`. What these three have in common is in `native_engine.dart`, and on Android in `Players.kt`.

| | fvp (libmdk) | media_kit (mpv) | ExoPlayer | VLC |
|---|---|---|---|---|
| Systems | all | all, but left out of the Linux build | Android | Android, Apple TV |
| 1080i on Windows | teeth, or clean for 1.1 to 1.3 cores (`--deinterlace`) | clean for 0.24 cores, by itself | | |
| Processor on Windows, the same 1080i recording, not corrected | 0.17 cores | 0.20 cores | | |
| Real Android phone (Realme RMX3760), three channels in Original (1080i): start | 3.5 to 4.0 s | 3.5 to 4.3 s | 3.7 to 5.1 s (always tried first, so it waited for the tuner) | 2.8 to 3.5 s (12 starts) |
| The same: processor cores | 0.88 to 1.35 | 0.96 to 1.09 | **0.59 to 0.78** | 0.70 to 0.88 |
| The same three in FHD: start | 3.8 to 4.5 s | 5.5 to 6.8 s | 2.7 to 3.7 s | 2.5 to 2.8 s |
| The same: processor cores | 0.88 to 1.39 | 0.92 to 1.29 | 0.78 to 0.91 | **0.76 to 0.80** |
| Memory of the whole app there | 330 to 430 MB | 360 to 430 MB | 280 to 330 MB | 280 to 340 MB |
| A cut stream there: noticed, then back | 15 s, 0.9 s | 13 s, 1.0 s | 10 s, 0.8 s | 13 s, 1.7 s (the server cuts after 10 s, with some seconds sent ahead) |
| Android TV emulator | plays | can't draw: fvp takes over | plays; 1080i in Original ends with fvp | never draws, in FHD, with the chip or the processor ("buffer deadlock prevented", cause not found): fvp takes over after some 15 s |
| iPhone simulator, one start each | 3.6 s; teeth | 4.4 s; teeth (can't be corrected there) | | |
| Mac | in the app | not tried | | |
| Apple TV | simulator and a real one | simulator | | simulator |
| Real iPhone, real television or stick | not tried | not tried | not tried | not tried |
| Sound it can't play | none met | none met | none met: Dolby (AC-3, E-AC-3) and DTS, which many devices have no decoder for, go through fvp's FFmpeg | none met: it has decoders of its own; listened to by the user on the phone, fine (2027-01-02) |
| A stuck graphics card or chip | noticed on Windows and Android, the processor takes over | not noticed; only when it can't draw at all, and then fvp takes over | noticed as with fvp; if Android's own decoder on the processor is stuck too, fvp takes over until the app is closed (both seen in the television emulator) | noticed as with fvp, then the processor, then fvp (seen in the television emulator) |
| Failures (`tools/testserver.py`: cut, silent or refused streams, quick changes), recordings and songs | fine, on Windows and the phone | fine, on Windows and the phone | fine, in the TV emulator and on the phone | fine, on the phone |
| Its libraries: Windows; Android, 64-bit ARM | 15 MB; 10 MB | 28 MB; 12 MB (in the package) | next to nothing: a package that comes with fvp has it already | 22 MB for each kind of processor, packed (the package for both kinds of ARM: 166 MB, 112 before) |
| The library's age | kept up to date | mpv of 2023 | 1.9.2, the version that comes with fvp | 3.7.8, of its stable series |

- **fvp**: the most tried, on every system. 1080i in Original keeps its teeth on Windows, or costs a whole core.
- **media_kit**: clean 1080i at almost no cost on Windows. It doesn't notice a stuck chip. In the television emulator it can't draw at all: Android refuses the drawing context that mpv asks for (`EGL_BAD_ATTRIBUTE`), each time. mpv says so, and fvp takes over until the app is closed.
- **ExoPlayer**: the lightest on Android, with the device's own chip and its own correction of 1080i. For a picture it depends on that device: in the television emulator a real 1080i channel gave one picture with Android's decoder on the processor, and fvp plays it. That handover is not remembered: the next start tries ExoPlayer again, so such a device waits some 20 s for its first moving picture. For sound it has FFmpeg to fall back on.
- **VLC**: the quickest to start on the phone and nearly as light as ExoPlayer, with decoders of its own for everything else. It makes the package much larger, doesn't say how much it has received, nor how many pictures
  a second a live channel has, so only a picture that stops altogether is noticed.

<a id="avplayer"></a>**The players on Apple TV** (2027-01-02, in the simulator only, over a slow VPN; the computer's own processor does the work there, so its use says nothing of a real Apple TV). fvp is still the one it starts with.

| | fvp | media_kit | AVPlayer | VLC |
|---|---|---|---|---|
| AL24 News in Original (1080i, MP2 sound) | plays, 4.0 s | plays, 5.2 s | can't: fvp takes over, 4.3 s later | plays, 2.9 s |
| The same in FHD | not timed | 6.7 s | 4.5 to 5.3 s (other channels: up to 9.3 s) | 3.2 to 4.5 s |
| Streams that are cut, go silent or are refused | not tried again | noticed, and back | noticed, and back | noticed, and back |
| A recording and a song: length, another place, pause | not tried again | fine | fine | fine |
| A radio without an end | as elsewhere | as elsewhere | can't: fvp takes over (by the tests only, no real one tried) | as elsewhere |
| Its libraries in the package (simulator) | 15 MB | 37 MB | nothing: the system's | 82 MB (36 MB for a real Apple TV) |

Nobody has listened to the three new ones, and no real Apple TV has run them yet; with media_kit, 1080i can't be judged in the simulator, where it draws without the graphics card.

AVPlayer takes a live channel as HLS only, so the app cuts it into pieces of up to a second itself (`lib/cutter.dart`, served by `lib/relay.dart`). What it can't play goes to fvp until the app is closed (log: `not for this player`), as soon as the stream says so:
MP2 sound (Apple TV has no decoder for it, a Mac has one), MPEG-2 pictures, H.265 in MPEG-TS (Apple wants another kind of piece), an endless radio (it wants parts of a file). Interlaced pictures it leaves black without a word, on a Mac's real graphics card too: after ten pieces without a picture fvp takes over.
So it is for FHD and below; most satellite channels in Original are fvp's. Two things a receiver's converter sends had to be put right for it: each picture without the mark that says where it begins, and in three parts with the same time.
The list's address has no `.m3u8`: AVPlayer then takes a song for a playlist.

On Apple TV, VLC gives its pictures the decoder's size (1090 lines for 1080), stretched to fill it, and knows the stream's own size a moment later: they are shown with that one (`VlcCore.m`).

What VLC wants on Android (`Vlc.kt`): a second surface, for subtitles, though none are shown; without it, it copies each picture and never tells its size. Its own thread, since stopping can take long. The option `android-display`, or what the
processor makes has no size either. Such pictures come with rubbish below them (1090 lines for 1080), which the app cuts off (`_part`). Its Java half must be kept whole (`proguard-rules.pro`).

A receiver's converted stream begins with four or five packets of sound that don't say when they are to be heard. Media3 gives up the whole stream at the first one (`Unexpected IllegalStateException`), so they are
left out (`Timed` in `Exo.kt`). Try every quality after a change there, not Original alone.

Sound the device can't decode goes to the FFmpeg that fvp brings (`Sound.kt`, `src/main/cpp/sound.c`), so the package has no second one. The device's own decoder always comes first, and a channel that has both kinds
of sound keeps the usual one (Al Jazeera English on the phone: MP2, not AC-3). FFmpeg's version is checked when it is opened: after an update of fvp, if the log says `can't play` for `audio/ac3`, compare what
`sound.c` declares with the new headers and raise `MAJOR`. Tried with AC-3, E-AC-3 and DTS in the television emulator, and the decoder alone on the phone; no real channel with Dolby only yet.

A decoder on the processor makes its pictures wider than they are (320 in 384, 720 in 768), and Flutter shows them whole, with a strip of rubbish at the side: its `SurfaceProducer` cuts nothing off, and the decoder
doesn't say how wide they are. `Exo.kt` then moves to a `SurfaceTexture`, which Android cuts. Not for the chips: with Vulkan, Flutter copies each of its pictures and waits for it.

For later (the user's decision, 2027-01-02), once there is a real Android television or box to try it on: **auto frame rate**. Channels here have 25 or 50 pictures a second and many boxes show 60, so moving
text and football jerk a little. The app would ask the television for 50 Hz while it plays, and give back what it was when it is left. The screen can go black for a second or two at the change, so it has to be a
setting that can be turned off (a new text in every language). Asking on the player's surface does nothing, since Flutter draws the picture: it has to be asked of the window (`preferredDisplayModeId`), which
would serve all three players. First look at a news ticker there: if it is smooth, this isn't needed.

The teeth are only in Original: the other qualities are converted by the receiver, and showed none in what was tried.
What the app asks of a receiver: [docs/PROTOCOL.md](../docs/PROTOCOL.md). To try it without one: `python tools/testserver.py`,
then `--server=127.0.0.1` (that is how every kind of failure can be seen, without disturbing the TV).

    flutter test
    flutter run -d windows
    flutter build apk --release --target-platform android-arm,android-arm64

The Microsoft Store's package is `dist/BoxDeckTV.msix`, made in `app/` with `dart run msix:create` (the `msix` package; its settings
are in `pubspec.yaml`). Delete `build/windows/x64/runner/Release` first: everything in that folder goes in. It isn't signed, since the Store does that:
to try it here, unpack it with `makeappx unpack`, then `Add-AppxPackage -Register FOLDER\AppxManifest.xml` (Windows' developer mode). Each version sent
to the Store needs a higher number, in `pubspec.yaml` and `lib/trace.dart`.

Linux: `packaging/flatpak/build.sh`, run there in a copy of the repository, builds the app in Flatpak's SDK and installs it for that user, without
root (its first lines say what it needs). The media_kit player is left out there. X11 only, so through XWayland on a Wayland desktop.
The file to publish, from what it built, in `~/boxdeck-build`: `flatpak build-export repo package/build`, then
`flatpak build-bundle --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo repo BoxDeck-TV.flatpak io.github.sferhah.boxdeck.tv`.
It goes in a release of its own, `apptv-vX.Y.Z`, made with `gh release create ... --latest=false`: `install.sh` takes the plugin from the latest one.
The app finds a new version by that exact name and by the file's ending, `.flatpak`: keep both, and raise the version in `pubspec.yaml`, `lib/trace.dart` and the `.metainfo.xml` first.

Raspberry Pi (ARM, 64-bit): Flutter builds it only on such a computer, so GitHub does, with `.github/workflows/app-linux-arm64.yml`: start it by hand
(`gh workflow run app-linux-arm64.yml`), then take `BoxDeck-TV-arm64.flatpak` with `gh run download`. It also plays a made-up channel there, without a
keyring, and gives two pictures of it: look at them, then add the file to the same release.

Its page in the Store: `python tools/make_store_listing.py EXPORT.csv`, with the file of Partner Center's "Export listings". It fills it in with the texts of
`packaging/microsoft-store/listing.json`, takes the screenshots (made-up channels, no receiver) and makes `dist/store-listing`, for "Import folder".

Many television sticks are 32-bit (`android-arm`), even recent ones; phones are `android-arm64`.

Android needs its SDK in a folder without spaces that can be written to (`flutter config --android-sdk FOLDER`).

Google Play takes one bundle for phones and televisions, `build/app/outputs/bundle/release/app-release.aab`:

    flutter build appbundle --release --build-number=N

No `--target-platform` here: the player libraries bring their Intel files anyway, so Google Play would offer Chromebooks an app without its own code.
`N` must be higher at each upload, even for the same version (the first is 1). It is signed with the upload key of `boxdeck-android-key` in the
user's home folder (`boxdeck-upload.jks`, and `key.properties` with its password): never in the repository, and to be backed up. Without that folder
the debug key is used: good for trying, refused by Google Play.

Its page there: `python tools/make_play_listing.py` makes the icon, the two banners (`tv-banner.png` is for televisions) and the texts of `packaging/google-play/listing.json` in `dist/google-play`.
The screenshots come from the phone emulator (`-read-only`, so that nothing stays on it), with the release package for `android-x64` and the made-up
channels of `make_store_listing.serve()`, which the app finds at `10.0.2.2`. `adb shell wm size 1080x1920` first: Google refuses pictures more than
twice as long as wide. Use taps only: after a key, Android draws a green line around the app. No transparency in the PNG files.
Televisions have pictures of their own, taken in the TV emulator in the same way, at its 1920x1080, with the package for `android-arm` and the remote's keys.

iPhone and iPad (iOS 15 or later): built on a Mac only, with Xcode and CocoaPods (`media_kit` has no Swift package yet).

    flutter build ios --simulator --debug
    xcrun simctl install DEVICE build/ios/iphonesimulator/Runner.app

To try it in the simulator without a tap: `python3 tools/testserver.py` on the same Mac, then write the server, the list and the channel in the app's settings, while it is
closed: `xcrun simctl spawn DEVICE defaults write "$(xcrun simctl get_app_container DEVICE io.github.sferhah.boxdeck.tv data)/Library/Preferences/io.github.sferhah.boxdeck.tv"
flutter.places -array http://127.0.0.1:8099` (then `"flutter.list http://127.0.0.1:8099" -string works` and `"flutter.channel http://127.0.0.1:8099" -string one`). Its log is
`Library/Application Support/log.txt` in that same folder. `ios/Runner/AppDelegate.swift` keeps the screen on, and lets the sound be heard when the phone is set to silent.
iOS asks the person before the app may look for servers at home: the sentence is in `ios/Runner/Info.plist`, in English only so far.

The App Store's page: its texts are in `packaging/app-store/listing.json` (`ios`, `macos` and `tvos`: the descriptions). Apple refuses a page that names Android or another store. The pictures come from the
simulators, three each, with the made-up channels of `make_store_listing.serve()`: iPhone Pro Max (1320x2868), iPad Pro 13" on its side (2752x2064), Apple TV 4K (3840x2160). No transparency. The Mac's (2880x1800) were drawn by a copy of the app into a file, since a Mac allows no screenshot over SSH.

Mac (macOS 12 or later, Apple and Intel processors): built on a Mac only, with Xcode and CocoaPods. Not published.

    flutter build macos --release
    ditto "build/macos/Build/Products/Release/BoxDeck TV.app" "/Applications/BoxDeck TV.app"

Built like this it has no signature of Apple's: it opens on the Mac that built it, others refuse it at first. After each new build, that Mac may ask whether the app may
read its login in the keychain. The window keeps the Mac's own bar and buttons (`mac` in `lib/ui/window.dart`), and Command+F searches. The menu at the top is in English only.
The settings and the log (`Library/Application Support/io.github.sferhah.boxdeck.tv/log.txt`) are in `~/Library/Containers/io.github.sferhah.boxdeck.tv/Data`. To give it arguments:
`open -a "BoxDeck TV" --args --server=ADDRESS --muted`.

Apple TV (tvOS 15 or later): built on a Mac only, with [flutter-tvos](https://github.com/fluttertv/flutter-tvos), which isn't Flutter's own: Flutter doesn't build for
Apple TV, so each of its versions has to wait for theirs. It shows the television's screens. Tried in the simulator, and by the user on a real Apple TV (told on 2027-01-02): it works well, but in Original some colours sometimes turn green, cause not found yet.

    packaging/tvos/build.sh
    xcrun simctl install DEVICE ~/boxdeck-tvos-build/app/build/tvos/Debug-appletvsimulator/Runner.app

The script builds from a copy, and changes there what only Apple TV needs (`packaging/tvos/prepare.py`): fvp and media_kit, which have no Apple TV of their own
(mpv comes from [MPVKit](https://github.com/mpvkit/MPVKit), the LGPL one), and `packaging/tvos/players/`, our own package with AVPlayer and VLC (its library is fetched from VideoLAN and checked by its sum). The settings and
the log are found as on an iPhone. In the simulator, a computer's keyboard is taken for an American one. The keyboard on the screen opens with OK; there, a real keyboard's Enter means "done".

What Google asks of an app for televisions: [its list](https://developer.android.com/docs/quality-guidelines/tv-app-quality). For this app: play/pause works, nothing to
press is on the borders, the screen may sleep when nothing plays, and the libraries take 16 KB pages.

To find out why a channel is slow or stops, press the log button beside the app's name, then "Copy log":
each step of the stream, the player library's own messages, the server's half, and the end of the last run if it crashed
(kept in `log.txt`, in the app's data folder). To try things: `--server=ADDRESS` (or `"--server=ADDRESS USER"`) (for this start only) and `--muted`.
