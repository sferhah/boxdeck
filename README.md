# Novaler 4K PRO tuner setup

Tools for the Novaler Multibox 4K PRO (openATV 8.1, at 192.168.52.184, SSH as root):

- **TunerSetup**, an Enigma2 plugin installed on the receiver: finds which satellite is on each
  DiSEqC switch port, applies the tuner setup, scans channels and checks favourites lists. It has a
  web page and a JSON API.
- The scripts used on 2026-12-21 before the plugin existed (kept for reference).

Run everything from this folder in PowerShell. Needs: `python -m pip install --user paramiko`

## Current result

Only tuner A is cabled, through a DiSEqC switch:

| Port | Satellite | Setting value |
|------|-----------|---------------|
| A | Nilesat 7°W | 3530 |
| B | nothing | 3601 |
| C | nothing | 3601 |
| D | Astra 19.2°E | 192 |

Tuner B is set to "not configured". OpenWebif "Zap before streaming" is on.

## TunerSetup plugin

Open **http://192.168.52.184/tunersetup/** (also on port 8099), or on the TV: Plugin Browser →
Tuner Setup (green: detect, yellow: apply, blue: scan, red: close or cancel the running job). The
TV screen also shows the page's address as a QR code, to open it on a phone or tablet.

The page has one screen per task, chosen from a menu on the left (behind the ☰ button on a phone):
Tuners and channels (the tuner setup with dish detection, and the channel scan), Favourites lists,
Export for IPTV apps, Softcam, Plugins, and a link to Watch channels. The address names the screen
(`/tunersetup/#plugins`), so a reload or a bookmark keeps it. A running job shows on every screen,
with a dot on its screen's menu entry.

1. **Detect dishes:** for every satellite tuner and port A–D it tunes transponders of common
   satellites until something locks, reads the network tables, then confirms the satellite by
   probing transponders only that satellite carries. Takes ~20 s per connected port and ~1 min per
   empty port. Proposes a setup (DiSEqC A/B/C/D, single LNB, or not connected).
2. **Apply:** writes the proposed setup live (no restart). Settings are backed up first to
   `/etc/enigma2/tunersetup-backup/`.
3. **Scan:** runs Enigma2's own scanner on the configured satellites (network scan on by default,
   existing channels kept unless asked).
4. **Favourites:** for each favourites list counts playable entries, dead entries (on a satellite
   you receive but no longer broadcast) and entries for satellites this box isn't set up for.
   "Remove dead" removes only the dead ones, after a backup.
5. **Softcam** (its own screen on the page): chooses which softcam runs for the whole receiver (the program that decrypts channels with the card in
   the receiver's card reader), from the start scripts `/etc/init.d/softcam.<name>` on the box. It
   works the openATV way: stops the running softcam, points the link `/etc/init.d/softcam` to the
   chosen script and starts it, so the choice also holds after a restart. A popup shows the three
   steps (stop, link, start), the progress and the scripts' output. **Abort** goes back to the
   previous softcam: the switch stops at its next step (a start under way is let finish, since
   killing it could leave no softcam), then the previous softcam is started again. A start script
   that keeps running (UltraCam's runs ultracam in the foreground) counts as started after 8 s if
   the link points to it. Refused while a recording, a job or a browser stream runs. The page also
   shows what actually runs, not just what the link says: the programs each start script launches
   (read from the script) matched against the box's processes. It warns when the chosen softcam
   isn't running, or when another softcam program runs next to it (two at once can black out
   channels); a switch adds the same warnings to its log. **Stop all** (after a confirmation)
   kills every softcam program running and any softcam start script still waiting on one, without
   changing the choice: the chosen softcam starts again at the next restart, or with **Start**
   (the Switch button's label when the chosen softcam isn't running). Refused while a job runs.
6. **Plugins** (its own screen on the page): the installed plugins (folders in
   `Plugins/Extensions` and `Plugins/SystemPlugins`), with title and description, opkg package and
   version (or "no package"), and size (all the package's files). Tick plugins and **Remove
   ticked**: a job backs each one up to `/home/root/tunersetup-backups/plugins` (`.tar.gz` and a
   JSON manifest), then removes it (`opkg remove`, or the folder if it has no package); nothing is
   removed if a backup fails. Ticking a plugin also ticks the ones that need it or share its
   package; packages without a plugin folder that need it go along (listed before removing). Not
   removable: this plugin, OpenWebif and WebInterface (this page), and any plugin the receiver's
   own software (`enigma2`) depends on (the default skin MyMetrixLite, teletext). The image's
   package groups (`packagegroup-oea-…`) are kept: removal skips their dependency check
   (`--force-depends`), so an image update may install the plugin again. Warnings for the
   softcam's panel, the skin in use's settings and system players. **Restore** unpacks a backup
   (a package comes back as files: opkg no longer lists it); **Delete** drops a backup. The TV's
   menus follow after **Restart the TV interface** (shown once something changed).

Live TV stops during detection and scans and comes back afterwards. Jobs refuse to start while a
recording is running. Detection needs the tuner free: stop streams first.

### API

All under `http://192.168.52.184/tunersetup/api/`, JSON in and out:

| Call | What it does |
|------|--------------|
| `GET status` | Tuners, current setup, running job |
| `GET satellites` | Satellites known to the receiver |
| `POST detect` | `{"tuners":[0,1], "ports":["A","D"], "apply":false}` all optional; starts a job |
| `GET detect` | Proposal from the last full detection |
| `POST apply` | `{"tuners":{"0":{...}}}`, or `{}` to apply the last detection |
| `POST scan` | `{"positions":[3530], "tuner":0, "network":true, "clear":false, "onlyfree":false}` |
| `GET job` | Progress, log and result of the current or last job |
| `POST cancel` | Stops the running job, hands the tuner back, restores live TV |
| `GET favourites` | Per list: playable, dead, other satellites, IPTV |
| `POST favourites/clean` | `{"files":["userbouquet.x.tv"]}` removes dead entries (backup kept) |
| `GET softcam` | The softcams installed, the active one (`"None"`: no softcam), the softcam programs running (`running`) and the active one's that aren't (`missing`) |
| `POST softcam` | `{"name":"oscam-emu"}` switches to that softcam; starts a job |
| `POST softcam/stop` | Kills every softcam program running (and leftover start scripts); keeps the choice. Returns `GET softcam` plus `stopped` and `scripts_ended` |
| `GET plugins` | The installed plugins (`needed`, `caution`, `needed_by`, `same_package`, `also_removes`, `groups`), the backups, `restart_needed` |
| `POST plugins/remove` | `{"ids":["Extensions/PermanentClock"]}` backs up, then removes; starts a job |
| `POST plugins/restore` | `{"backup":"NAME-YYYYMMDD-HHMMSS.tar.gz"}` unpacks a backup; starts a job |
| `POST plugins/backup/delete` | `{"backup":...}` deletes a backup |
| `POST restart` | Restarts the TV interface (Enigma2's own restart screen) |
| `GET bouquets` | TV favourites lists that have at least one receivable channel |
| `GET channels?bouquet=FILE` | Sections and channels of a list, with what's on now and next |
| `GET epg?ref=REF` | Name, now and next of one channel |
| `GET qualities` | Transcoded qualities for the Watch page (`/tunersetup/stream` also takes `q=raw`) |
| `GET export` | Lists to export, the saved ones, the quality flags, the playlist and guide base addresses |
| `POST export` | `{"bouquets":["userbouquet.x.tv"]}` saves the lists to export |

Errors come back as `{"error": "..."}` with HTTP 400 (bad input), 409 (busy) or 500.

### Watch in the browser

**http://192.168.52.184/tunersetup/watch** (or the "▶ Watch channels" link on the setup page):
three columns: the favourites lists, the chosen list's channels, then the player. Click a list,
then a channel, and it plays in the page. It works on a phone too (the player on top, the lists as a
row of tabs, then the channels). Up/down
arrows change channel. The page shows what's on now and next, and remembers the list, channel and
quality: opened again, it resumes the last channel by itself (muted if the browser won't allow
sound before a click; clicking the picture turns it on). The URL shows the list and channel
(`watch#list=7-0-w-fav-algeria&ch=berbere-tv&id=1f4.3e8.2.e080000`, `id` being
SID.TSID.ONID.namespace, or the whole service ref for IPTV entries); such a link opens that channel
directly (by `id`, else by name), and back/forward move between channels.
`watch#ref=SERVICEREF` plays a service that is in no list.

- `/tunersetup/stream?ref=REF&q=hd|sd|low` zaps the box, has its hardware encoder transcode to
  H.264/AAC (HD 1280x720 2.5 Mbit/s, SD 1024x576 1.2 Mbit/s, Low 640x360 0.6 Mbit/s), and relays
  the stream from port 8001. Browsers can't read port 8001 directly: it sends no CORS headers and
  is a different origin, so the plugin relays it through OpenWebif's port. The page plays it with
  mpegts.js 1.8.2 (Apache-2.0, `web/vendor/`).
- A channel starts in about 2–3 s. If the encoder produces nothing within 8 s, the stream answers
  504 and the page says the channel is probably encrypted. That's the case for the TNTSAT
  channels (France 2, M6, ARTE…): the box doesn't descramble them, even on TV. Canal+ channels
  such as CNEWS work.
- With one connected tuner, the box can show one transponder at a time: watching zaps it, so
  only one channel plays at once. Detection and scans refuse to start (409) while a stream is open.

### Export for IPTV apps

Section 4 of the setup page: tick favourites lists, then Save: it stores them in
`/etc/enigma2/tunersetup-export.json` (before any save: every TV list except "Last Scanned").
Below Save, tick one or more streams (Original, or transcoded HD/SD/Low): they are not saved on the
receiver, they only change the playlist address (the browser remembers them). The page shows the
two addresses with a copy icon; while the list ticks differ from what is saved, a **Cancel** button
next to Save ticks the saved lists again, and the copy icons are disabled, so a copied address
always matches what the receiver gives.
In the app on the other device (Apple TV…) enter:

- Playlist: `http://192.168.52.184/tunersetup/playlist.m3u?q=5`, the saved lists once per stream
  in `q`, one group per list and stream, named with the stream first (`raw - 7,0 W - Fav Algeria`,
  `low - 7,0 W - Fav Algeria`; all raw groups, then hd, sd, low), with logos from the receiver's
  picons (`/picon/…`) and `tvg-id`s matching the guide (the same channel has the same `tvg-id` in
  every stream).
- Guide: `http://192.168.52.184/tunersetup/epg.xml` (XMLTV for the saved lists, 7 days of whatever
  the receiver's EPG cache holds).

The receiver builds both on each request. `q` holds the streams as bit flags, added up: raw=1,
hd=2, sd=4, low=8 (5 = raw + sd, 15 = all four; `q=raw` alone still works; without `q`, raw
only). Changing the lists needs nothing in the app; changing the streams gives a new playlist
address to enter. With no list ticked, Save is disabled and both addresses read "Choose at least
one favourites list"; with no stream ticked, the playlist address reads "Choose at least one stream
quality". Both addresses also accept `bouquets=a.tv,b.tv` (list file names) to override the saved
lists. Streams kept in the settings file by earlier versions are ignored and dropped at the next
Save.

- The links are `/tunersetup/stream?ref=…&q=raw`, not port 8001 directly. The 8001 stream server
  only serves a channel a tuner can reach right now: with the box on a Nilesat channel, an Astra
  link on 8001 answers "200 OK" followed by "400 Bad Request". (OpenWebif's "Zap before
  streaming" doesn't apply to direct 8001 links.) The plugin switches the box to the channel
  first, then passes the stream on unchanged. A channel starts in about 1.5–2.5 s.
- "Original" is the broadcast as is (H.264 with MP2/AC3 sound, 1080i on many channels): IPTV
  apps built on VLC/ffmpeg play it. Choose a transcoded quality only for apps that can't.
- The guide only has programmes the receiver has seen: channels on transponders it has tuned
  recently, plus those whose transponders carry the guide for other channels. In December 2026
  that was about 80 of ~1,000 channels.

### Files

- `plugin/TunerSetup/`: the plugin. `plugin.py` (entry points, TV screen), `core.py` (jobs,
  apply, scan, favourites), `web.py` (API and page), `worker.py` (direct tuner access, runs as a
  separate process while Enigma2 has released the tuner), `watch.py` (channel lists, EPG,
  stream relay), `export.py` (M3U playlist and XMLTV guide), `softcam.py` (softcam choice), `qr.py` (QR codes, no library: byte mode, level M, versions 1-10), `plugins.py` (installed plugins, removal with backups), `web/index.html` (setup page),
  `web/watch.html` (Watch page).
- `deploy.ps1`: runs the test suite and the type check, uploads the plugin, syntax-checks it on the
  box, restarts the GUI. It stops before uploading if a test or the type check fails.
  `.\deploy.ps1 -NoRestart` skips the restart (changes then load at the next GUI restart).
- `mypy.ini`: the type check, `python -m mypy` (install once: `python -m pip install --user mypy`;
  it runs on the PC only, nothing extra goes on the box). Every function in the plugin has type
  hints and the check is strict. Enigma2's and Twisted's modules exist only on the box, so mypy
  treats them as untyped (`Any`).
- `tests/`: the test suite, `python tests/run.py` (Python's own unittest, no packages to install).
  `boxstubs.py` stands in for the receiver: fake `enigma`, `Components` and `twisted` modules, a fake
  EPG cache, and `FakeBox`, a temporary `/etc/enigma2` with real-format files (bouquets.tv,
  favourites lists, lamedb5) that the real Controller reads. Covers the EPG text repair, the
  export (quality flags, saved lists, playlist and its M3U writer, guide), the web routes and the
  Watch API. A file left open fails the run too.

The guide is built with ElementTree. The playlist has no library to build on (extended M3U is a
player convention with no escaping), so `export.M3UWriter` makes every value safe instead: encoding
repaired, line breaks and control characters removed, no double quote in attributes, no comma in
titles. `tests/test_m3u.py` checks that hostile names can't break the two-lines-per-entry structure.
- `tools/apitest.py`: `status`, `detect [tuner...]`, `apply`, `scan [orbital...]`, `favourites`.
- `tools/detect_ports.py 0 AD`: detects some ports and prints every candidate with its score.
- `tools/relaytest.py REF [seconds] [hd|sd|low]`: reads `/tunersetup/stream` and reports start
  time and bitrate.
- `tools/browsertest.py [URL] [seconds] [shot.png] [js]`: runs the Watch page in headless Edge
  and prints the player state every 3 s (`$env:BT_SIZE='390,844'` for a phone-sized window).
- `tools/syntax_check.py`: used by `deploy.ps1` (the box's Python has no `py_compile`).

To uninstall: `python sshrun.py "rm -rf /usr/lib/enigma2/python/Plugins/Extensions/TunerSetup; init 4; sleep 5; init 3"`.

### How the detection decides

- The worker sends DiSEqC 1.0 committed commands (`E0 10 38 Fx`) and tunes through the Linux DVB
  API, assuming a universal LNB (9750/10600 MHz, switch at 11700).
- The position a network announces is not trusted on its own: on 7°W one network announces 0°,
  and transponders such as 10971 H exist on both 7°W and 8°W. Candidates are the satellites
  within 1.5° of the announced position and of the satellite whose transponder locked; each is
  scored by probing transponders only it carries. Without a confirmed winner the port is reported
  "not confirmed" and the proposal leaves it empty.
- The signal strength reading is 0 whenever there is no lock on this tuner (avl62x1), so an
  empty port can't be skipped early.

## Earlier scripts (reference)

- `sshrun.py`: runs a command on the box, optionally uploading files first. Asks for the password.
- `rawtune.py` + `sdt_lib.py` + `runraw.sh`: first port test, with Enigma2 stopped.
- `final.sh`: writes the tuner settings above and checks the signal on CNEWS.
- `sdt.py`: prints the network ID and channel names of the transponder currently tuned.

## Notes

- Edit `/etc/enigma2/settings` and `lamedb5` by hand only while Enigma2 is stopped (`init 4`,
  then `init 3`): it rewrites them when it exits. The plugin changes them through Enigma2 instead.
- PowerShell 5.1 strips double quotes inside arguments passed to `python`: put remote commands
  with quotes in a `.sh` file and upload it with `--put`.
- An OpenWebif zap to a channel whose transponder doesn't lock leaves the signal reading of the
  previous transponder: the network ID from the SDT tells what is really tuned.
- Backups of the original settings: `/home/root/settings.before-tuner-test`,
  `/home/root/lamedb.before-tuner-test`, `/home/root/lamedb5.before-tuner-test`.
- Nilesat 7°W scan on 2026-12-21: 59 transponders, ~800 channels. The preset "7,0W - Fav Nilesat
  Mix" list: 80 of 120 entries play, 40 are no longer broadcast.
