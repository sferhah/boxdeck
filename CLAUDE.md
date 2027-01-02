# BoxDeck

Tools for the Novaler Multibox 4K PRO receiver (openATV 8.1, 192.168.52.184, SSH as root with the
user's SSH key, which `sshrun.py` finds by itself since 2026-12-23; the root password was changed that
day and isn't known here: don't ask for it). Main piece: the BoxDeck Enigma2 plugin in
`plugin/BoxDeck/`, deployed with `deploy.ps1`. See README.md for what it does and the API. It was
called TunerSetup until 2026-12-22, when the user chose the name BoxDeck (it does far more than
tuners now); `/etc/enigma2/tunersetup-export.json` on the box is a leftover of an old version.

## Working on it

- Python on the box is 3.14 without `py_compile`; `deploy.ps1` syntax-checks with
  `tools/syntax_check.py`, then restarts the GUI (~30 s).
- Tests: `python tests/run.py` (stdlib unittest, no packages needed). `tests/boxstubs.py` fakes the
  receiver's modules (enigma, Components, twisted) and builds a temporary /etc/enigma2
  (`FakeBox`) that the real Controller reads. `deploy.ps1` runs the suite first and stops if it
  fails; a file left open also fails it. Add or update tests with every change.
- Types: every plugin function has type hints, checked by `python -m mypy` (strict, `mypy.ini`; the
  PC only). `deploy.ps1` runs it after the tests and stops on any error. Type new code too.
- Test every change on the real box, confirming satellites by network ID (SDT/NIT), never by the
  signal reading alone.
- The user doesn't want third-party Enigma2 plugins used or suggested; build on our own code.
- Overlap with OpenWebif wasn't the aim (the user only wanted the tuners assigned without the remote; the
  README says so) but it is welcome: where both do the same thing (watching, channel lists and
  EPG, export, softcam), the user finds the plugin's version much better (decided 2026-12-22).
  Don't argue against overlap; build what the user asks to the plugin's standard. Each new action
  falls under the login rule (see Security below).
  Timers aren't wanted either (the box has no storage for recordings).
- The code is on GitHub (https://github.com/sferhah/boxdeck, **public**; named novaler-setup until
  2026-12-23): commit and push each change once it's tested on the box, so it can be reverted. Never commit the password or
  other secrets. `.gitattributes` keeps LF endings, since the files run on the Linux box.
- BoxDeck is meant to be shared (decided 2026-12-23, MIT licence): nothing in `plugin/` may name this
  receiver or its address (a test checks it). `python tools/make_ipk.py` builds the package for a
  GitHub release; raise `VERSION` in `core.py` for each one.
- `install.sh` (2026-12-24, README "Install"): people run it from `main` as root, so a push publishes it at once; try it on
  the box before. It takes the `.ipk` of GitHub's latest release and its checksum: attach exactly one file to a release.
- The images' own lists (2026-12-24): `packaging/oe-alliance/` has the recipe for oe-alliance-core (openATV, OpenViX,
  OpenHDF, OpenBH, OpenSPA, OpenDroid, teamBlue). It builds the branch `release`: after publishing a version, move it with
  `git push origin "vX.Y.Z^{commit}:refs/heads/release"`, and never push anything else there. A new import may need a package in the
  recipe (`tests/test_recipe.py` says so); once they have the recipe, a change to it must also be sent to them
  (oe-alliance merged it on 2026-12-24). `packaging/openpli/` is the same for OpenPLi (branch `scarthgap`; the revision is in their
  `reporefs.conf`, and their release branches fix it to one commit, so a stable OpenPLi may need a request per version).
  BoxDeck 1.3.0 was tried on OpenPLi 9.2 on 2026-12-24: satellite, HLS and web radio play; Pluto TV's entries aren't shown there.
  On the box there, `test_i18n` takes 100 s: it isn't stuck.
- README screenshots come from `tools/make_screenshots.py` (made-up data, no receiver): run it again
  when a page's look changes, and never use pictures of the real box (channel lists, names, keys).
- Images other than openATV: OpenPLi 9.2 (the box's slot 1) has Python 3.9, Twisted 21.2 and
  cryptography 3.3. Every plugin file starts with `from __future__ import annotations` (a test checks
  it). Never use `reactor.callLater`: on OpenPLi it can fire late or never; use `core.Later`. The test
  suite also runs on the box itself, with its own Python: copy `plugin tests tools packaging docs deploy.ps1 install.sh README.md LICENSE`
  to a folder in /tmp there and run `python3 tests/run.py`. EGAMI 10.5 (slot 3) has Python 3.12 without
  `unittest` (take it from its feed's python3-unittest package into /tmp), no SFTP server (`sshrun.py`
  copes), a satellites.xml of 2024, and softcams in `/usr/emu_scripts/EGcam_*.sh`, not `softcam.*`.
  PurE2 7.3 (slot 4): Python 3.11 without `unittest` (its feed is dead: take it from CPython's source), a
  list of 2024 too, no softcam running. Its TV interface hung once (100 % CPU, no tuner open) in the
  first start after installing BoxDeck; not reproduced.
  Test the detection from zero (`POST apply` with `"configMode": "nothing"` first): satellites already
  set are probed first, which hides mistakes.
- OpenViX 6.9 (was in slot 4 on 2026-12-23, a receiver maker's "backup" the user installed from the Images
  screen): Python 3.14 with `unittest`, all fine. Its first start crashed once (signal 7): the plugin
  SubExtractorLite empties its own loaded `.so` when its version is old, not BoxDeck. Its root password
  was the backup's own; since 2026-12-23 it is the same as openATV's (`slots.copy_password`).
- teamBlue 8.0 (slot 4 since 2026-12-23, replacing OpenViX; Novaler's "backup", installed by the user with
  the buttons): Python 3.14 with `unittest`, all fine. The Watch page starts channels in 3-9 s, irregularly
  (3-5 s on openATV), though BoxDeck gets the stream in 2-4 s: cause not found.
- Images screen (2026-12-23, `images.py`, `slots.py`, README "Images"): only the multiboot kind of this
  box, since only that can be tested. `slots.py` runs on its own and imports nothing of Enigma2. Never
  weaken its checks before a deletion or a kernel write; test with `tests/test_images.py` first. A new
  image needs ~200 MB (OpenPLi) to ~400 MB (openATV). The receiver maker's list, for "A web page with
  Enigma2 images" (typed on the page, never in `plugin/`): https://www.novaler.com/downloads/enigma2/multibox-4k-pro-ultra-hd
- Installing plugins (`feed.py`, 2026-12-23): from the image's own opkg lists only. Never weaken `plan()`: real
  plugins there would have brought a kernel, a boot manager, or a newer `libc6`. The dry run's wording was
  checked with opkg 0.4.4 (OpenPLi), 0.6.3 (EGAMI), 0.9.0 (teamBlue) and 0.10.0 (openATV). No "update everything".
  From a file (2026-12-24, `install_file()`, `ipk.py`, `uploads.py`): root's password always, since a package's scripts run
  as root; it may replace only its own package, backed up first.
- Receiver usage screen (`usage.py`, 2026-12-29, README "Receiver usage"): the receiver sends counters, the page works out the use. Tried on
  this box and not shown: the GPU (its driver says 0 % even with a menu moving) and whether an encoder is taken (no open file, no setting changes).
  A stream's tuner is worked out (`tuners_of()`): `eStreamServer.getConnectedClientDetails()` answers `{}` here. Tried with tuner A alone.
- Favourites lists (`lists.py`, 2026-12-29, README "Favourites lists"; the user first wanted this left to OpenWebif, then asked for "a complete favourites manager"):
  the page keeps the whole draft, `lists.save()` writes all of it or nothing. Never weaken its version checks, nor write before `_back_up()`. The page names an entry by
  its list and place, never by its reference (an IPTV address can hold a login). The TV shows `#DESCRIPTION` before the name in the reference; flag 512 in
  `bouquets.tv` hides a list (both tried on the box). To try it: a copy of the box's lists, not the lists themselves. Adding channels by search (2026-12-31): the page gets
  every channel at once (`lists.channels()`) and searches by itself, so "in none of my lists" counts its unsaved changes. Left out: alternatives, parental lock. Copy nothing from OpenWebif's editor (CC BY-NC-SA) or NextWebif.
- Languages (2026-12-23, README "Languages"): the English text is the key. In the pages write T`Remove ${n} channels`
  (whole sentences, never glued pieces; no variable named `T`), `tr()` around what the receiver answers, `data-t` on
  an element whose text has tags in it, `isolate()` around a name shown on its own (Arabic),
  `fmtNumber()`/`fmtSize()` for numbers and sizes, `LOCALE` for dates (never `toFixed` + a unit). In `plugin.py`: `_()`.
  After changing any text, run `python tools/i18n.py` and complete every language of `lang/`: a test fails otherwise
  (`$env:BOXDECK_WAITING='kab'` lets Kabyle wait, to try a change on the box; not for a release). Spanish, Italian,
  Polish, Dutch, Turkish and Russian (asked for on 2026-12-24), Hungarian, Portuguese (Portugal's), Greek, Czech and Slovak
  (2026-12-28), Persian, Romanian and Ukrainian (2026-12-29) are written by Claude, checked by nobody yet. French, German
  and Arabic are written by Claude and checked by the user; Kabyle (`kab`) comes from the user (first version
  2026-12-24, made with Gemini), never from Claude: give them the new texts to translate.
  The menu lists the files of `lang/` whose `"name"` is filled in (`i18n.names()`, `/lang/list`): an unfinished one stays out.
  `--export`/`--import` make a CSV for Excel, for contributors; the JSON files stay the source (one per
  language, so contributors don't clash). The user no longer uses it (2026-12-29): give them new texts in the chat, they paste
  the translation back. Never import their old sheets: that puts the old texts back.
  Logs, developer errors and the Watch page's debug panel stay in English.
- A question before an action uses the page's own window: `if (!await askFirst(question, button, danger)) return;`, never the
  browser's `confirm()`/`alert()`/`prompt()` (user's request, 2026-12-24; a test checks it). An action that needs root's
  password asks for it in the same window, never in a field on the page: `if (!await withPassword(question, button, danger,
  async password => { ... })) return;` (it asks again after a wrong one).
- IPTV sources (`sources.py`, 2026-12-25, README "IPTV sources"): a provider's M3U or Xtream login as favourites lists. It may only
  ever write or remove its own `userbouquet.boxdeck_*` files (the others can only be downloaded, as M3U or
  as they are, after root's password: the user wants no editing or viewing of addresses there, decided 2026-12-25); a source's address and login are never sent back or logged, nor sent to another
  server than theirs. Files are written on the main loop, never in the reading thread. To try it: iptv-org's public lists
  (`https://iptv-org.github.io/iptv/countries/fr.m3u`), and BoxDeck's own Xtream server at `127.0.0.1:8099`.
  Films and series are out (decided 2026-12-26: Jellyfin does that). Their TV guide (`guide.py`, 2026-12-26): Enigma2 finds a channel's programmes by
  its DVB numbers only, so each imported channel gets made-up ones from its address (`guide.numbers()`): changing them loses the guide and the channel's id.
  To try it: `https://i.mjh.nz/au/all/raw-tv.m3u8` names its own guide; iptv-org's fr list with `https://xmltvfr.fr/xmltv/xmltv_tnt.xml`.
  Stalker portals (`stalker.py`, asked for on 2026-12-27): their links expire, so the lists hold `http://127.0.0.1:8099/stalker/<source>/<channel>`,
  which answers the receiver alone and redirects to a new link. The MAC counts as a login: never sent back or logged. Never change
  `stalker.own_address()`: the guide and the channels' ids come from it. To try it: `tools/stalker_portal.py`, a made-up portal checked by
  `tests/test_stalker_portal.py`. Its requests come from Kodi's client; its answers' finer points are from memory: not tried on a real portal yet.
  Portals entered in the EStalker plugin can be imported (`stalker.known()`, user's request 2026-12-27): its `e-portals.txt` is only ever read, and the page gets
  each portal's server and how many MACs it has, never a MAC or a full address. The box's real ones: never contact them to test. The same for XStreamity's logins (`sources.logins()`,
  `playlists.txt`, empty on this box): never the username or password to the page.
- The app is named BoxDeck TV (2026-12-26; BoxDeck is the plugin). Its settings folder on Windows keeps the old name on purpose. Its identifier is `io.github.sferhah.boxdeck.tv` on Android, Linux and, later, Apple (user, 2026-12-29; it was `io.github.sferhah.boxdeck` before: a different app for Google Play and Flatpak, so installed again and logged in again). Windows has the Store's own.
- The app (`app/`, 2026-12-24, Flutter; its README): the Watch page as a native app, since IPTV apps don't reconnect and hide
  errors. Windows first, then Android, iOS. Watching only. Two player libraries, fvp and media_kit; the user wants only fvp
  tested until the look is good. Flutter is in `develop\flutter` in the user's home folder (not on PATH). `flutter test` and `dart analyze`
  before each commit. Android (2026-12-25): its SDK is `develop\android-sdk` in the user's home folder (Visual Studio's own can't be
  written to); tried in the emulator only so far. The application ID `io.github.sferhah.boxdeck.tv` can't change once published, and publishing
  needs a signing key of its own. `flutter create` cuts `pubspec.lock` short: restore it. `testWidgets` fakes the network of its whole file: tests that need it go in `app_test.dart`.
  Android TV / Google TV (2026-12-25): the same package, with its own screen (`ui/tv_page.dart`, `tv` in `ui/window.dart`); every action must work with
  arrows, OK and Back only. Tried in Google's TV emulator (32-bit ARM package, as many sticks), not on a real television yet.
  Google Play: a new app since the identifier changed (the old one, public on 2026-12-29, was unpublished on 2026-12-30). 1.0.3 build 3, for phones, tablets and televisions, was sent for
  review on 2026-12-30; Google's answer isn't known yet. The next upload needs build number 4 or more.
  iPhone and iPad (2026-12-29, `app/ios/`, `io.github.sferhah.boxdeck.tv`): built on the user's Mac mini (`ssh macmini`); tried in the simulators only, with `tools/testserver.py`: no sound there, no
  real iPhone, no login, no receiver's channels yet. Still to do: the local network question in every language (Kabyle from the user), signing.
  Apple TV (2026-12-30, `app/tvos/`): built on the Mac mini by `packaging/tvos/build.sh`, with the unofficial flutter-tvos, in a copy: never put what only Apple TV needs in `app/pubspec.yaml`.
  `appleTv` in `ui/window.dart`. Tried by Claude in the simulator only, with `tools/testserver.py` and the receiver's channels. The user tried a real Apple TV (told on 2027-01-02): works well, but in Original some colours sometimes turn green, cause not found.
  media_kit, AVPlayer and VLC are there too since 2027-01-02 (the user's request; fvp stays the default): `packaging/tvos/players/`, `lib/cutter.dart`, `app/README.md` ("The players on Apple TV"). Simulator only: no real Apple TV, and nobody has listened. AVPlayer is for FHD and below: 1080i and MP2 sound go to fvp.
  Mac (2026-12-30, `app/macos/`): built on the Mac mini and installed there in Applications, without a signature of Apple's. Its logins are in the Mac's older keychain, which gives them one at a time only (`logins.dart`).
  On an Intel Mac the video library once never came back from being stopped (2026-12-31; not seen again on the Mac mini, 140 stops): it is stopped on another thread there too, and
  left behind after 2 s. An app that leaves one behind can't quit in the usual way: `_endIfStuck()` in `ui/window.dart`.
  Linux (2026-12-27): built and installed as a Flatpak on the user's Zorin (`ssh zorin`, X11, no root) by `packaging/flatpak/build.sh`; tried there with
  `tools/testserver.py` and the receiver's channels. Its sound goes through OpenAL: the library's own PulseAudio output crackles (`FvpEngine.sound`). Flathub refuses manifests written with AI: the one there is for our own builds, never to be sent to them.
  Published on GitHub since 2026-12-27 (`apptv-v1.0.2` on 2026-12-28; the Microsoft Store has 1.0.3 since 2026-12-29; the Raspberry Pi's file, ARM 64-bit, is in the same release, built and tried on GitHub's ARM machine only: the user has no Raspberry Pi): always `--latest=false` for the app, or `install.sh` no longer finds the plugin (app/README.md, "Linux").
  At each start the app looks for a newer version where its system's is published (`lib/updates.dart`, user's request 2026-12-27): never rename `apptv-vX.Y.Z` or `.flatpak`.
  Its texts (2026-12-26): `tr()` of `lib/i18n.dart`, files in `app/lang/`, checked by `tests/test_i18n.py`; `python tools/i18n.py --app`. Written by Claude (French,
  German and Arabic for the user to check); Kabyle comes from the user (2026-12-26); a file whose `"name"` is empty waits, unused. Sides are always start and end
  (`EdgeInsetsDirectional`...), since Arabic and Persian mirror everything.
  Its favourites (2026-12-31, README "My favourites"): kept on the device, per user and server (the user's choice: at home the server often doesn't know who watches), never sent. On a television OK held down, so OK alone acts when it is let go.
  Recordings and songs (2027-01-01, README "Recordings and songs"): only the server's word makes one (`relay.hasEnd`), never the player's length, which live channels have too. A key's first press does the same whatever
  plays (the user's request: muscle memory): right selects the time bar, and only then the arrows jump and OK pauses (`TrackKeys`). Paused for 30 s, its connection is closed (user). Jumps ask for the exact place: the library's
  default runs some MP4 to their end. Tried on Windows only, with short files; not on a phone or a television yet.
  Still to do: the login (outside use).
  The second player, media_kit (mpv), since 2027-01-01 (the user asked for it that day): `--player=media_kit`; fvp stays the default outside Android. It corrects 1080i on the graphics card with a program of
  ours (`lib/players/interlaced.dart`; `app/README.md`, "Interlaced channels"). Works on Windows, with `tools/testserver.py` and eight of the receiver's 1080i channels.
  In simulators (`--dart-define=player=media_kit`): on Android mpv can't draw at all, and fvp takes over (2027-01-02); on iPhone it plays, but 1080i can't be corrected there. On the user's real Android phone it plays, 1080i without teeth (our correction stays off there: the pictures don't say they are interlaced). No real iPhone, television or Mac yet:
  don't make it the default on a system before it has shown a picture on a real one.
  Its mpv is of 2023 and ignores an option it doesn't know without a word: look for the name in `libmpv-2.dll`.
  The third, ExoPlayer, Android only (2027-01-01; the user wants "as many players as possible"): `Exo.kt` and `lib/players/exo_engine.dart`, `--dart-define=player=exoplayer`. Lighter than mpv on the user's phone. Dolby and DTS go through fvp's own FFmpeg (`Sound.kt`, `sound.c`), which is checked by its version: look at it after each update of fvp.
  The fourth, VLC, Android and Apple TV (2027-01-02, the user's request): `Vlc.kt` and `lib/players/vlc_engine.dart`; four players compared on the user's phone that day, in `app/README.md`. It adds 22 MB to the package for each kind of processor. In the television emulator it never draws and fvp takes over; no real television yet.
  The player is chosen in the app since the same day, in a row under the qualities (the user's request); their names aren't translated.
  Android, televisions included, starts with ExoPlayer since that day (the user's choice, before any real television was tried), the others with fvp (`app/README.md`, "The players compared": keep that table up to date). media_kit is left out of the Linux build today.
- The app's protocol (`docs/PROTOCOL.md`, 2026-12-26): what any server must answer for the app, Enigma2 or not. A change to what the app
  asks or the plugin answers there goes in it, in `tools/testserver.py` (made-up channels, no receiver), in `tools/testserver-iis/` (the same in C#, 2026-12-26: the user hosts it in IIS
  for the stores' reviewers; its video must stay byte for byte the Python one's) and in `tests/test_protocol.py`, which checks all three. The app is in the Microsoft Store since 2026-12-27 (version 1.0.0), but it has no real users yet: they count as beta users, told to update (user, 2026-12-27), so no change is held back for 1.0.0 or 1.0.1.
  Each side gives its API version and the oldest it accepts from the other (`api_version_min`; `Abilities.oldest` in the app), API numbers and never releases (2026-12-28): the newer one decides. No code for plugins that give no `api_version` (1.3.2 and older: it says to update). Version 2 (2026-12-28): what the app asks is under `api/watch/`, but for `session`, `login`, `logout`, shared with the pages; anything else under `api/` is the plugin's own.
  A server's addresses are one entry in the app since 2026-12-31 (`id` in `api/session`; the plugin keeps it in `/etc/enigma2/boxdeck-id`, so each image of the box has its own). Never let a login go to
  another address because it gives the right number, nor add an address that was only found: anyone can give that number (promised to the user).
  The server says what to show and open (`icon`, `badge`, `qualities`, `stream`, `kind`; the user's choice, 2026-12-26): the app never looks inside a `ref`.
  The app is to be as agnostic as possible (user, 2026-12-26): no word of Enigma2, tuners, root or SSH in it, "server" and not "receiver", the server's own
  sentences for errors, any cookie name. The text font stays each system's own (decided that day). It sends the device's languages (`Accept-Language`): `i18n.answer()`
  translates the plugin's errors; the plugin's pages must send `en` with each `fetch`, since `tr()` translates there.
- Icons (Plugin Browser, browser tabs, phone home screens) are drawn in `tools/make_icons.py`:
  change them there and run it again, never edit the PNGs.

## This receiver

- Only tuner A is cabled, through a DiSEqC switch: port A Nilesat 7°W (setting 3530), port D Astra
  19.2°E (192), B and C nothing (3601). Tuner B is "not configured". OpenWebif's "Zap before
  streaming" is on.
- It numbers each list from 1 (alternative numbering, seen 2026-12-26), so a channel number typed on `/watch` or in the app stays in the list shown;
  the jump to another list can only be tried with `tools/testserver.py`, or by changing that setting.
- Its softcam's stream relay runs (port 17999), with 82 Astra channels on its list. To try `watch.softcam_relay()`: Sky Sport News
  (`1:0:19:6C:C:85:C00000:0:0:0:`), 99 % encrypted from port 8001. Not steady: RTL HD was black on the TV
  once and played minutes later; NITRO HD once gave nothing from the relay and played from 8001 (2026-12-26). Sky Sport Bundesliga UHD: nothing from either.
- Backups of the original settings on the box: `/home/root/settings.before-tuner-test`,
  `lamedb.before-tuner-test`, `lamedb5.before-tuner-test` (same folder).
- Nilesat scan on 2026-12-21: 59 transponders, ~800 channels. The preset "7,0W - Fav Nilesat Mix"
  list: 80 of 120 entries play, 40 are no longer broadcast.
- README.md is for everyone: write `RECEIVER` there, never this box's address; its facts go here.

## Security

Who may come in from outside is a setting since 2026-12-29 (the user's request, `outside` in `auth.py`): nobody, IPTV profiles
only (the default, their choice), or IPTV profiles and root. Never check root's password where root may not come in.
Built on 2026-12-23 to the user's rule (`plugin/BoxDeck/auth.py`, README "Security"): from outside
the home network (a public address) a login is mandatory, over HTTPS only (port 8443, the
router forwards external TCP 8443 to it; the user's DDNS name is in the router, not here). Inside
(any private address, the user's VPN 10.6.0.x included) it is optional, off by default (Security
screen). IPTV addresses keep their profile logins; logos and icons stay open. API POSTs must be
JSON with no foreign Origin (CSRF); without a login the Host must be an IP or local name (DNS
rebinding). Since 2026-12-25 IPTV profiles are also users of the app who can only watch (the user's request,
`viewers.py`): a cookie of their own, never root's, and only what `viewers.MAY` lists. Their login
lasts as long as it is used (2026-12-26: the user's parents are old and won't type a password again); root's stays 30 days. Keep this rule for every new page or action: it goes through `guard()` in `web.py`
unless it is in `OPEN_PATHS`. Testing "outside" for real needs the VPN off (over the VPN the
public address is reached through the tunnel, as inside).

Trusted certificate (`acme.py`): the user chose BoxDeck asking Let's Encrypt itself over a proxy
(they use Caddy on another machine). The user is fine with external 443
forwarded to 8443 for Let's Encrypt's check, but wants people installing the plugin to have a choice
(443 may be in use): hence the DuckDNS check. The name is typed
on the Security screen and kept only on the box: never put it in the repo. Try changes with
`"test": true` first (Let's Encrypt limits real requests).

Still to discuss with the user:
- OpenWebif on port 80 has its own auth setting (`auth`), off: inside the home network it is open
  (its own remote, streams, settings). It isn't forwarded, so not reachable from outside.
- The box's other open services: telnet 23 and FTP 21 send the root password in clear, Samba 445,
  NFS 2049, unidentified 8080/9999/17999/8383/4004/4323. None is forwarded.