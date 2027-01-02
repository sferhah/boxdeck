# BoxDeck

A plugin for Enigma2 satellite receivers, used from a web page (on a PC or a phone): it finds which
satellite is on each dish input, scans channels, checks favourites lists, logs the dish signal, plays
channels in the browser, works as a remote, serves IPTV apps, switches the softcam, removes plugins
with backups, and can be opened safely from outside the home.

![Watching a channel in the browser](docs/screenshots/watch.png)

<details>
<summary><b>More screenshots</b>: finding the dishes, the dish signal, IPTV profiles, the remote, on a phone</summary>

**Which satellite is on each dish input**

![The detection's result and the setup it proposes](docs/screenshots/tuners.png)

**The dish signal over a day, with a shower around noon**

![One signal chart per satellite](docs/screenshots/signal.png)

**A login for each IPTV app**

![The IPTV profiles](docs/screenshots/iptv.png)

**The remote, with what the TV shows**

![The remote control page](docs/screenshots/remote.png)

**On a phone**

<img src="docs/screenshots/phone.png" width="300" alt="The Watch page on a phone">

</details>

The screenshots show the real pages with made-up channels, names and readings, and a drawing as the
TV picture.

## BoxDeck TV, the app for Windows and Linux

It plays the receiver's channels on a PC without a browser, and reconnects by itself when the stream stops. It is free. The
receiver needs the BoxDeck plugin (see Install below), in its latest version. More about the app: [app/README.md](app/README.md).

**Windows:** [get BoxDeck TV from the Microsoft Store](https://apps.microsoft.com/detail/9mtw3hd3dx8w).

**Linux** (Intel or AMD, 64-bit): download [BoxDeck-TV.flatpak](https://github.com/sferhah/boxdeck/releases/download/apptv-v1.0.2/BoxDeck-TV.flatpak),
double-click it and press Install (tried on Zorin OS). If it doesn't open, install [Flatpak](https://flatpak.org/setup/) if your
system doesn't have it, then, in the folder where the file is:

```
flatpak install --user ./BoxDeck-TV.flatpak
```

It doesn't update itself, but says at its start when there is a new version to download (from 1.0.1 on). Tested on one computer so far, with Zorin OS
([known limits](https://github.com/sferhah/boxdeck/releases/tag/apptv-v1.0.2)).

**Raspberry Pi** (4 or 5, with a 64-bit system): the same, with [BoxDeck-TV-arm64.flatpak](https://github.com/sferhah/boxdeck/releases/download/apptv-v1.0.2/BoxDeck-TV-arm64.flatpak). It has only been tried on
an ARM server so far, not on a real Raspberry Pi: please open an issue saying how it goes.

## Install

On the receiver, over SSH or telnet, as root:

```
wget -qO- https://raw.githubusercontent.com/sferhah/boxdeck/main/install.sh | sh
```

[install.sh](install.sh) downloads the latest release, checks it and installs it with `opkg`; the same line updates BoxDeck
later. Then restart the TV interface and open `http://<the receiver's address>:8099/`.

Or by hand, without running a script from the internet:

1. Download `enigma2-plugin-extensions-boxdeck_…_all.ipk` from the
   [latest release](https://github.com/sferhah/boxdeck/releases/latest) to the receiver's `/tmp`.
2. On the receiver (SSH or telnet): `opkg update; opkg install /tmp/enigma2-plugin-extensions-boxdeck_*.ipk`
3. Restart the TV interface, then open `http://<the receiver's address>:8099/`. The address is also on
   the TV, with a QR code: Plugin Browser → BoxDeck.

To remove it: `opkg remove enigma2-plugin-extensions-boxdeck`, then restart the TV interface. Its
settings stay in `/etc/enigma2/boxdeck-*`.

**Tested only on the Novaler Multibox 4K PRO**, with openATV 8.1 (Python 3.14) and, from version 1.0.1,
OpenPLi 9.2 (Python 3.9; switching the softcam and the trusted certificate not tried there). On OpenPLi 10.1
(Python 3.12), dish detection, the channel scan and the Watch page were tried and work. It also works on OpenViX 6.9
(Python 3.14; softcam and HTTPS not tried there) and on teamBlue 8.0 (Python 3.14; softcam not tried;
channels can take 3 to 9 seconds to start on the Watch page there, against 3 to 5 on openATV). EGAMI 10.5
(Python 3.12) and PurE2 7.3 (Python 3.11) mostly work: EGAMI starts its softcams its own way, so the
softcam screen shows none there; on PurE2 the TV interface hung once, in the first start after
installing (cause unknown, not seen in 6 more restarts); the trusted certificate, scans, softcams and
removing plugins weren't tried on either. Other
receivers and images are untested: the softcam screen expects softcams started by
`/etc/init.d/softcam.*` scripts, and the Watch page's FHD, HD, SD and Low qualities need a receiver that can transcode. Please
[report](https://github.com/sferhah/boxdeck/issues) what works and what doesn't, with the receiver and
image.

## BoxDeck and OpenWebif

The overlap wasn't intended. I only wanted the tuners to be assigned automatically, without going
through the receiver's menus with the remote. The rest was added bit by bit, partly because several things in
[OpenWebif](https://github.com/oe-alliance/OpenWebif), the web interface most Enigma2 images come
with, didn't work well on my receiver, a Novaler Multibox 4K PRO:

- **Its on-screen remote** never worked for me.
- **Its M3U lists** can't be read by most of the IPTV apps I tried; BoxDeck's lists work in them. A likely
  reason: OpenWebif puts a line meant for VLC (`#EXTVLCOPT`) between each channel's name and its
  address, where many apps expect the address.
- **The addresses in those lists** ignore the port the list was asked on, and HTTPS in front of it (a reverse proxy):
  the links always were `http://` with port 8001, and the logos `http://` without a port. From outside the home,
  they fail unless those ports are open too. BoxDeck writes the address the app used: name, port and HTTPS.
- **The links in those lists** play only channels a tuner can reach at that moment. On this receiver with one
  dish cable and the TV on, only the TV's own channel played out of 6 tried; in standby all 6 did. BoxDeck
  switches the receiver to the channel first when no tuner can reach it, so all 6 played with the TV on
  (the TV then changes channel too).
- **Its TV guide** shows some accents wrongly (`ActualitÃ©s` for `Actualités`), when a broadcaster
  doesn't say how its text is encoded. BoxDeck repairs these.

Other receivers may not have these problems. The two run side by side, each on its own port, and
BoxDeck doesn't need OpenWebif. Compared here: BoxDeck as in this repository (the latest release can be a little behind) and
OpenWebif 2.4.1 as openATV 8.1 installs it, from its files; other versions and images may differ. For OpenWebif, ✅ means that it has the
feature, not that it was tried on this receiver.

✅ yes · ➖ partly · ❌ no

| | BoxDeck | OpenWebif |
|---|---|---|
| **TV** | | |
| Watch channels in the browser | ✅ | ✅ also recordings |
| Channel lists with what's on now and next | ✅ TV | ✅ TV and radio |
| TV guide: grid of all channels, search | ❌ | ✅ |
| Remote control with the TV's picture | ✅ | ➖ never worked here (see above) |
| Timers, AutoTimer | ❌ | ✅ |
| Recordings: play, rename, move, delete | ❌ | ✅ |
| Message on the TV, sleep timer, media player | ❌ | ✅ |
| **IPTV apps** | | |
| Channels as an M3U list | ✅ | ➖ not read by most apps I tried (see above) |
| TV guide as XMLTV | ✅ | ✅ |
| Xtream Codes login | ✅ | ❌ |
| A login for each app, with its own lists and quality | ✅ | ❌ |
| **Dish and channels** | | |
| Find which satellite is on each dish input, and set up the tuners | ✅ | ❌ |
| Channel scan | ✅ | ❌ |
| Dish signal | ✅ now, and charts over days | ➖ now only |
| Find and remove dead channels in favourites lists | ✅ | ❌ |
| Add an IPTV provider's channels (M3U, Xtream or Stalker portal), kept up to date | ✅ | ❌ |
| Arrange favourites lists: move, copy, rename, sort, remove, new lists | ✅ with undo, and a backup before each save | ✅ |
| Add channels to a favourites list from the whole channel list | ✅ several at once; also only those in none of your lists | ✅ |
| **Receiver** | | |
| Switch the softcam, and see which one really runs | ✅ | ❌ |
| Install and remove plugins | ✅ from the package lists or a file, checked first; backup and restore | ✅ |
| Install, update and remove any package | ❌ | ✅ |
| Start another image (multiboot) | ✅ | ✅ |
| Install and delete images (multiboot) | ✅ | ❌ |
| Restart, standby, wake up | ✅ | ✅ also power off |
| Enigma2's own settings | ❌ | ✅ |
| Terminal, scripts | ❌ | ✅ |
| **Security** | | |
| HTTPS | ✅ | ✅ |
| Trusted certificate | ✅ gets and renews it from Let's Encrypt | ➖ your own files |
| Login | ✅ always needed from outside the home, where you choose who may come in; optional inside | ➖ off or on, with exceptions you choose |
| Change root's password, add SSH keys | ✅ | ❌ |
| **The page** | | |
| Phones, light and dark | ✅ | ✅ |
| Languages | ➖ 19: English, Arabic, Czech, Dutch, French, German, Greek, Hungarian, Italian, Kabyle, Persian, Polish, Portuguese, Romanian, Russian, Slovak, Spanish, Turkish, Ukrainian | ✅ many |
| Where it runs | ➖ tested on one receiver (see above) | ✅ comes with many images |

Timers aren't planned here: OpenWebif already does them.

## Licence

BoxDeck is under the [MIT licence](LICENSE); `mpegts.js` and `hls.js`, which it includes, are under Apache-2.0
(`plugin/BoxDeck/web/vendor/`).

---

The rest of this page is the detailed documentation. In the addresses, `RECEIVER` stands for your
receiver's own address on the home network. Timings and sizes were measured on the Multibox 4K PRO.

This repository has:

- **BoxDeck**, an Enigma2 plugin installed on the receiver, with a web page and a JSON API: finds
  which satellite is on each DiSEqC switch port, applies the tuner setup, scans channels and checks
  favourites lists; it also logs the dish signal, serves IPTV profiles, switches the softcam,
  removes plugins with backups, plays channels in the browser and works as a remote.
- The tools to work on it, and a few scripts from before the plugin existed (kept for reference).

Using the plugin needs only the package above. To work on it, run the scripts from this folder in
PowerShell, after `python -m pip install --user paramiko`, and give your receiver's address first:
`$env:SSH_HOST = 'RECEIVER'` (for `deploy.ps1` and `sshrun.py`; most scripts in `tools/` have the
address written at their top).

## BoxDeck plugin

Open `http://RECEIVER:8099/`, the plugin's own port and its main address: it works
without OpenWebif, and the TV screen, its QR code and the IPTV profiles screen give it. Everything
is at the top of that port: the page, `/api/`, `/watch`, `/remote`, and the IPTV addresses (port
8099 only). OpenWebif gives plugins a folder on its port 80, so there it is
`http://RECEIVER/boxdeck/…`, which sends the browser to the same address at the top of port
8099 (`/boxdeck/watch` → `:8099/watch`; 307, query kept).
If another program has port 8099, port 80's `/boxdeck/` serves the plugin itself as the fallback:
the page there and the TV screen then say so, and show that address (IPTV apps don't work
meanwhile). Or on the TV: Plugin Browser →
BoxDeck (green: detect, yellow: apply, blue: scan, red: close or cancel the running job). The
TV screen also shows the page's address as a QR code, to open it on a phone or tablet. The page is
light or dark as the computer or phone is, or as chosen at the bottom of its menu (kept in that browser).
Its language works the same way (see [Languages](#languages)).

The page has one screen per task, chosen from a menu on the left (behind the ☰ button on a phone):
Tuners and channels (the tuner setup with dish detection, and the channel scan), Dish signal, Receiver usage, Favourites lists,
IPTV sources, IPTV profiles, Softcam, Plugins, Images (on receivers that hold several), Security, and links to Watch
channels and the Remote. The address names the screen
(`/#plugins`), so a reload or a bookmark keeps it. A running job shows in the
card it was started from, and at the top of the other screens, with a dot on its screen's menu entry.

1. **Detect dishes:** for every satellite tuner and port A–D it tunes transponders of common
   satellites until something locks, reads the network tables, then confirms the satellite by
   probing transponders only that satellite carries. Takes ~20 s per connected port and ~1 min per
   empty port. Then shows a preview: the proposed setup (DiSEqC A/B/C/D, single LNB, or not connected)
   beside the one in use. Nothing is changed.
2. **Apply** (offered if something would change): writes the proposed setup live (no restart). Settings are backed up first to
   `/etc/enigma2/boxdeck-backup/`.
3. **Scan:** runs Enigma2's own scanner on the configured satellites (network scan on by default,
   existing channels kept unless asked).
4. **Favourites lists** (`lists.py`), for TV and radio: the lists on one side, the chosen one's channels on the other. Lists can be
   made, renamed, moved, duplicated, hidden on the TV and deleted; channels moved (dragged by their handle, onto another list too,
   or to a position), copied, renamed, sorted between the titles and removed, several at once; titles added. "Add channels" searches all the channels the receiver's scans found, by name, provider or satellite, and can
   show only those in none of your lists (the TV's own "Last Scanned" doesn't count). Dead channels (on a satellite you
   receive but no longer broadcast) and duplicates are marked, and removed in one click.
   - A list that a plugin writes (Pluto TV's, say) is marked with that plugin's name, since it may come back or be written again. BoxDeck finds
     the start of its file name in the plugin's code: no plugin is named in BoxDeck.
   - Nothing is written before Save; Undo and Redo go back over every change since. A list changed meanwhile on the TV or elsewhere
     is never overwritten: Save then refuses, and writes nothing.
   - Before each save all the lists go into one file in `/etc/enigma2/boxdeck-backup/` that only root can read; the last 30 are kept. "Backups" brings back one
     list or all of them.
   - A hidden list isn't on the TV, the Watch page or the app; an IPTV profile that has it keeps it.
   - The lists of an IPTV source are written again every day: they can only be moved, hidden and copied from.
   - An IPTV entry's web address never reaches the page, since it can hold a login.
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
   ticked**: a job backs each one up to `/home/root/boxdeck-backups/plugins` (`.tar.gz` and a
   JSON manifest), then removes it (`opkg remove`, or the folder if it has no package); nothing is
   removed if a backup fails. Ticking a plugin also ticks the ones that need it or share its
   package; packages without a plugin folder that need it go along (listed before removing). Not
   removable: this plugin, OpenWebif and WebInterface (this page), and any plugin the receiver's
   own software (`enigma2`) depends on (the default skin MyMetrixLite, teletext). The image's
   package groups (`packagegroup-oea-…`) are kept: removal skips their dependency check
   (`--force-depends`), so an image update may install the plugin again. Warnings for the
   softcam's panel, the skin in use's settings and system players. **Restore** unpacks a backup
   (a package comes back as files: opkg no longer lists it), then deletes it: it is what is installed again. Removed plugins stay in the same list,
   with an icon to restore each and one to delete its backup for good; the buttons above the list show
   all, only the installed, only the removed, or new ones to install. The TV's
   menus follow after **Restart the TV interface** (shown once something changed).
   **Install new** lists the plugins (`enigma2-plugin-extensions-*` and `-systemplugins-*`) of the
   image's own package lists, read into `/tmp/boxdeck-opkg` (the image's copy stays as it is). opkg is
   first asked what it would do (`--noaction`): the plugin is refused, and nothing changed, if that would
   upgrade, replace or remove an installed package, or bring a kernel or another boot manager. Whether a plugin works well is up to
   its author; removing it here leaves the packages it brought along.
   A plugin can also come **from a file** (`.ipk`, 100 MB at most) sent from the browser. It asks for root's
   password, since a package's own scripts run as root. The same checks apply, what it needs comes from the
   image's package lists, and it may replace the version of itself already there (newer, older or the same), which is
   backed up first. Refused: packages that aren't plugins, OpenWebif and WebInterface, and files in `/boot`.
   BoxDeck itself can be updated this way.
7. **Images** (its own screen, shown only where it works): the systems a multiboot receiver holds, with
   their size and the room left. See [Images](#images).

Live TV stops during detection and scans and comes back afterwards. Jobs refuse to start while a
recording is running. Detection needs the tuner free: stop streams first.

### API

All under `http://RECEIVER:8099/api/` (or `https://…:8443/api/`), JSON in and out. POSTs
must send `Content-Type: application/json`. When a login is needed (see Security), scripts send
root's password with HTTP Basic (user `root`).
The part an app needs to watch channels is a protocol of its own, for other servers too: [docs/PROTOCOL.md](docs/PROTOCOL.md).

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
| `GET lists` | `?kind=tv` or `radio`: the favourites lists in order: file, name, channels, dead ones, hidden, whether an IPTV source writes it; and the `version` of their order |
| `GET lists/plugins` | The lists a plugin writes: `{"ready":true, "lists":{"userbouquet.x.tv":"The plugin's title"}}`; `ready` is false for the seconds it takes to read the plugins' code |
| `GET lists/channels` | `?kind=tv` or `radio`: every channel the receiver's scans found: `id`, name, satellite, provider, and `in`, the lists that have it (their places in `lists`) |
| `GET lists/open` | `?file=userbouquet.x.tv`: its entries in order (type, name, satellite, provider, `missing`: `dead` or `elsewhere`; `id` is the same for the same channel) and its `version` |
| `POST lists/save` | Every change at once, or none: `{"kind":"tv", "version":"…", "versions":{"userbouquet.x.tv":"…"}, "lists":[{"file":"userbouquet.x.tv", "hidden":false, "name":"New name", "entries":[["userbouquet.x.tv",3], ["userbouquet.y.tv",0,"Renamed"], "A title"]}, {"name":"New list", "entries":[]}], "deleted":[]}`. `lists` holds all of them in their new order; `name` and `entries` only where they change; an entry is a list's file and the place there, or `{"channel":"…"}`, an `id` of `lists/channels`. 409 if a list changed meanwhile |
| `GET lists/backups` | The backups, the newest first |
| `GET lists/backup` | `?id=…`: its lists that aren't the same now |
| `POST lists/restore` | `{"id":"…"}` brings all the lists back, with `"file"` that one alone; a backup is made first |
| `GET softcam` | The softcams installed, the active one (`"None"`: no softcam), the softcam programs running (`running`) and the active one's that aren't (`missing`) |
| `POST softcam` | `{"name":"oscam-emu"}` switches to that softcam; starts a job |
| `POST softcam/stop` | Kills every softcam program running (and leftover start scripts); keeps the choice. Returns `GET softcam` plus `stopped` and `scripts_ended` |
| `GET plugins` | The installed plugins (`needed`, `caution`, `needed_by`, `same_package`, `also_removes`, `groups`), the backups, `restart_needed` |
| `GET plugins/available` | The plugins of the image's package lists that aren't installed (`package`, `name`, `kind`, `version`, `size` of the download, `description`, `present`: a plugin folder of that name is already there, from elsewhere). Ask again while `busy` |
| `POST plugins/install` | `{"package":"enigma2-plugin-extensions-..."}` checks what it would change, then installs it; starts a job |
| `POST plugins/upload` | `{"size":bytes,"password":"root's"}` gives a `token`; then `POST /upload?token=...&at=OFFSET` with each piece (`application/octet-stream`), then `POST plugins/install` with `{"upload":token}` |
| `POST plugins/remove` | `{"ids":["Extensions/PermanentClock"]}` backs up, then removes; starts a job |
| `POST plugins/restore` | `{"backup":"NAME-YYYYMMDD-HHMMSS.tar.gz"}` unpacks a backup, then deletes it; starts a job |
| `POST plugins/backup/delete` | `{"backup":...}` deletes a backup |
| `POST power` | `{"do":"restart"}` restarts the whole receiver; `"standby"`, `"wake"` |
| `POST restart` | Restarts the TV interface (Enigma2's own restart screen) |
| `GET bouquets` | TV favourites lists that have at least one receivable channel. `numbers`: the first and last number of its channels, or null if each list is numbered from 1 |
| `GET watch/lists` | The same for the app: `id`, `name`, `channels`, `icon`, `numbers`; only their own for one who only watches. `GET watch/channels?list=ID` then |
| (any error) | `{"error": "…"}`, in the first language of `Accept-Language` that BoxDeck has. Its own pages ask for English, and translate it into the one chosen there |
| `GET watch/channels?bouquet=FILE` | Sections and channels of a list, with what's on now and next, and each one's logo (its address, `picon/…`, or null) |
| `GET watch/epg?ref=REF` | Name, now and next of one channel |
| `GET`/`POST settings` | `{"zap": "smart"}`, `"always"` or `"never"`: whether watching changes the TV's channel |
| `GET watch/log` | What the receiver did for the last channels watched, and what it is: for the Watch page's log |
| `GET watch/qualities` | Transcoded qualities for the Watch page (`/stream` also takes `q=raw`) |
| `GET profiles` | The IPTV profiles, the lists and qualities to choose from, the server address for the apps |
| `POST profiles` | `{"original":null, "username":"salon", "password":"…", "bouquets":["userbouquet.x.tv"], "qualities":["raw"]}` adds a profile (`original`: the username of one to change or rename). Returns all profiles |
| `POST profiles/delete` | `{"username":"salon"}` |
| `GET profiles/password` | A new random password (12 URL-safe characters) |
| `GET sources` | The IPTV sources: name, server, categories, last reading. Never an address or a login |
| `POST sources/read` | `{"kind":"m3u", "url":"…"}`, `{"kind":"xtream", "url":"http://server:port", "username":"…", "password":"…"}`, `{"kind":"stalker", "url":"http://server/c/", "mac":"00:1A:79:…"}` (and a username and password if the portal asks), or `{"id":"…"}` for one kept (with what changes): starts reading its categories, gives a `token` |
| `GET sources/read?token=…` | The categories and their number of channels, once `busy` is false |
| `POST sources` | `{"token":"…", "name":"…", "groups":["News"]}` (and `"guide_url"`, another TV guide's address, `""` for the provider's own) keeps the source and writes one favourites list per category |
| `POST sources/download` | `{"file":"userbouquet.x.tv", "as":"m3u", "password":"…"}` (root's; `"as":"list"` for Enigma2's own file): a list that isn't a source's, in base64 (`data`) |
| `POST sources/refresh`, `POST sources/delete` | `{"id":"…"}` reads it again now; removes it with its lists |
| `GET signal?hours=24` | The dish signal log (1 to 336 hours): the satellites and their reference transponders, the readings, standby/probing state |
| `GET usage` | What the receiver uses now (see [Receiver usage](#receiver-usage)). `processor` (`[busy, total]` of the whole, then of each core) and `network` (bytes) are counters: compare two readings, `time` seconds apart. What a receiver doesn't tell is null |
| `POST signal/probe` | Measures every satellite now (with the TV on, live TV stops for a few seconds) |
| `POST remote` | `{"key": "ok", "long": false}` presses a key of the Remote page (only the keys `remote.py` lists) |
| `POST login` | `{"password": "…"}` root's; sets the login cookie (30 days; a user's, a year after its last use). Open without a login |
| `GET session` | `{"logged_in", "login_needed", "api_version", "capabilities"}` for this browser (and `user`, for one who only watches). Open without a login. `api_version` (2) goes up only when an app made for the one before would no longer work. `capabilities`, what an app can count on: `epg` (`GET watch/epg`), `iptv` (`/iptv/`), `log` (`GET watch/log`, not for those who only watch), `logos` (`/picon/`), `transcoding` (qualities other than `raw`), `users` (`POST login` with a `username`). Without these two: BoxDeck 1.3.2 or older |
| `POST logout`, `POST logout/all` | Ends this browser's login, or every one |
| `GET security` | Where this client is (`client`, `inside`, `https`), `login_needed`, `logged_in`, `sessions`, `lan_login`, the HTTPS port (`tls`, with the certificate's `fingerprint`), `box_address` |
| `POST security` | `{"lan_login": true, "password": "…"}` asks for the password inside the home network too (the password logs this browser in at once); `{"lan_login": false}` stops. `{"outside": "viewers"}`, `"all"` or `"none"`: who may come in from outside the home network (see [Security](#security)) |
| `POST security/password` | `{"current": "…", "new": "…"}` changes the box's root password (at least 10 characters). `current` is always needed, except on a box without a password, which takes its first one from inside the home network only |
| `POST security/keys` | `{"add": "ssh-ed25519 AAAA… name", "password": "…"}` or `{"remove": "SHA256:…", "password": "…"}`: the SSH keys (`GET security`'s `ssh_keys`). The root password is always needed. With `"images": true`, on the receiver's other systems too; `{"install": "SHA256:…", "password": "…"}` copies a key already here to them. `images` in the answer tells what was done on each |
| `GET images` | The systems the receiver holds: `supported`, `slots` (`id`, `name`, `state`, `size`, `running`, `next`, `locked`: why it can't be changed), `free`. Those that change something need `"password"` (root's) |
| `GET images/catalog` | Images to download for this receiver; ask again while `busy` |
| `GET images/page`, `POST images/page` | The images a web page links to (`url`, `images` with `maker`, `name`, `backup`, `hidden`: how many more name no model of this receiver); `{"url":"https://..."}` chooses the page. Ask again while `busy`; needs no root password |
| `POST images/keep` | `{"id":"linuxrootfs1"}`: the running system, started for a try, no longer goes back |
| `POST images/start` | `{"id":"linuxrootfs1","back":true}` restarts the receiver into it; `back`: return at its next restart, or without network |
| `POST images/remove` | `{"id":...,"confirm":"its name"}` deletes it; starts a job |
| `POST images/install` | `{"id":...,"confirm":"name of the one replaced","url":"https://...","keys":true,"boxdeck":true,"root_password":true,"certificate":true}`, or `"upload":token` for `url`; starts a job |
| `POST images/upload` | `{"size":bytes}` gives a `token`; then `POST /upload?token=...&at=OFFSET` with each piece (`application/octet-stream`) |
| `GET security/images` | The receiver's other systems (multiboot): `id`, `name`, and the fingerprints of their `keys` |
| `POST security/certificate` | `{"name": "myhome.example.org", "check": "port"}` (or `"check": "duckdns", "token": "…"`) asks Let's Encrypt for a trusted certificate, in the background: `GET security`'s `certificate` tells how it goes (`busy`, `error`, `name`, `expires`). `{"name": ""}` stops using it. With `"test": true`, a rehearsal on Let's Encrypt's test service: nothing is kept (`tested`). `{"images": true, "password": "…"}` copies the certificate in use to the receiver's other systems |

Errors come back as `{"error": "..."}` with HTTP 400 (bad input), 401 (log in first: `"login": true`),
403 (outside over plain HTTP, wrong password, or another site's page), 409 (busy), 415 (not JSON),
429 (locked out) or 500.

### Security

The rule (`auth.py`): from **outside the home network** (a public address: only a router port
forward lets one in), a **login** is always needed, and only over **HTTPS on port
8443**, so a password never crosses the internet in clear. The Security screen chooses who may come in from there:

- **Nobody**: every address is refused, those for IPTV apps and the logos too.
- **IPTV profiles only** (the default): they watch, with BoxDeck TV or an IPTV app. The pages are closed, and root's
  password is refused without being looked at, so nobody can guess it. A login made at home doesn't work there either.
- **IPTV profiles and root**: the pages too, with the box's **root password**.

After an update from a version without this choice, root is no longer let in from outside: choose the third one, from
inside the home network, to have it back.

**Inside** (any private address: the home network and a VPN into it) no password
is needed, unless the Security screen's "Ask for the root password inside the home network too" is
ticked. IPTV addresses keep their profile logins either way; channel logos and icons stay open.

- Outside access: on the router, forward TCP port 8443 (external) to the receiver's port 8443, then
  open `https://<home's internet address or DDNS name>:8443/` (in BoxDeck TV or an IPTV app, or in a browser if root is let in). Forward only to that port of the box: OpenWebif (80) and
  BoxDeck's plain port (8099) ask no password inside the home network, FTP (21) and telnet (23)
  send the root password unencrypted, and SSH (22), though encrypted, would let anyone try to
  guess the root password. The
  certificate is BoxDeck's own (EC P-256, 10 years, made on first start in
  `/etc/enigma2/boxdeck-tls.*`): browsers warn on the first visit; the Security screen shows its
  SHA-256 fingerprint to check against.
- Trusted certificate (`acme.py`, no other program needed): on the Security screen, give the home's
  internet name and press "Get the certificate"; browsers then open that name without a warning.
  Let's Encrypt checks that the name is yours, at each renewal too, in the way chosen there:
  - **Port 443**: forward external TCP port 443 to the receiver's port 8443 and keep it (ACME's
    tls-alpn-01; Let's Encrypt allows no other port for it, and port 80 stays closed). The address is
    then `https://<name>/`.
  - **DuckDNS**: for a duckdns.org name that already leads to your home, with its account's token
    (ACME's dns-01). 443 stays free for something else: any outside port can be forwarded to the
    box's 8443. The token is kept in `/etc/enigma2/boxdeck-duckdns.token` (root only) and never sent
    back to the page; it can change every name of the account, so an account of its own is safer.
    BoxDeck doesn't update the name's address.

  The certificate is renewed in the last third of its life; a failure keeps the current one, is shown
  on the screen and is tried again 12 hours later. By any other name or address, BoxDeck's own
  certificate is used. The name appears in public certificate lists. Files:
  `/etc/enigma2/boxdeck-acme.pem` and `boxdeck-acme.key` (root only).
  On a receiver with several systems (images), each has its own: the screen can install this one on the
  others (`certs.py`; with the root password), and each then renews it by itself while it runs.
- Logging in (the login page, `/login`) gives a cookie for 30 days (HttpOnly, SameSite=Strict,
  Secure over HTTPS). Logins are kept in `/etc/enigma2/boxdeck-sessions.json` (hashed; root only),
  so they survive TV interface restarts, and end when the root password changes. 5 wrong passwords
  from one address lock it out for 15 minutes. The password is checked against `/etc/shadow`
  (SHA-512 crypt, written in `auth.py` since the box's Python has no `crypt` module).
  The icon beside the name, at the top of the menu, says whether this browser is logged in, and logs it out, or every browser.
- Users who only watch (`viewers.py`): an IPTV profile's name and password also open BoxDeck TV, its app (`app/`). Such a
  user gets the profile's lists and qualities, the guide and the streams; every other address of the page and API
  refuses them, even inside the home network. They are not accounts of the box: no SSH. From outside, HTTPS only,
  like root. The login lasts as long as it is used (it ends after a year without), and ends when the profile is deleted or gets another name or password
  (`/etc/enigma2/boxdeck-viewers.json`, hashed). `POST login` with `{"username": "…", "password": "…"}` gives it.
  The lists are what the user is shown, not a lock on the other channels.
- The Security screen can change the root password, which SSH, FTP and telnet use too. It always asks
  for the current one, even inside. New boxes often have none: the screen then says so and lets you
  set the first one, from inside the home network only. Changing it ends every other login. A lost
  password can't be recovered from BoxDeck.
- SSH keys (`sshkeys.py`): the Security screen lists, adds and removes the keys that open SSH and SFTP
  as root without the password (`~root/.ssh/authorized_keys`: ed25519, ECDSA, RSA from 2048 bits).
  Adding or removing one always asks for the root password. Changing that password doesn't remove
  keys. SSH should still not be forwarded on the router.
  On a receiver with several systems (images) in folders of one partition (`rootsubdir=linuxrootfsN` in
  `/proc/cmdline`), a key can be installed on all of them, or removed from all: the partition is mounted
  a second time for a moment. Systems with a partition each aren't offered.
- Other sites' pages can't use the API through your browser: POSTs must be JSON (a form can't send
  that cross-site) and a foreign `Origin` is refused. Without a login, the box must be addressed by
  its IP or a local name (no dot, `.local`, `.lan`…): a public name needs the password, which
  stops DNS rebinding.
- On port 80 (OpenWebif's `/boxdeck/` fallback) the same rule applies.

### Images

An image is a whole system (openATV, OpenPLi...) with its own settings, channels and plugins. BoxDeck
handles one kind of multiboot: every system in a folder of one partition (`rootsubdir=linuxrootfsN` in
`/proc/cmdline`), each kernel (a U-Boot `uImage`) in a partition of its own, and `STARTUP`,
`STARTUP_LINUX_1`... files on the boot partition. On other receivers the screen isn't shown. Every change
asks for the root password; deleting a system also asks for its name.

- **Restart into it**: checks that its kernel is intact, then copies its `STARTUP_LINUX_N` over `STARTUP`
  and restarts the receiver. By default a small script (`return.sh`, `/etc/init.d/boxdeck-return` there)
  is put in it: its next restart comes back to the image you left, and it comes back by itself after 5
  minutes without reaching the router. Untick it to stay there; `touch /etc/boxdeck-stay` in that image
  stops the automatic restart. Once in that image, **Keep this system** (on its line) removes the script and
  makes it the one that starts from now on; nothing restarts.
- The running image has **Restart** (the whole receiver, into the image set to start next) and **Standby**
  or **Wake up**. BoxDeck keeps working in standby. Deep standby isn't offered: nothing on the network could
  start the receiver again.
- **Remove**: deletes its folder. Its kernel stays in its partition, unused.
- **Install** or **Replace**: an official image (from openATV's and OpenPLi's own sites, by the names the
  installed images give the receiver: the newest build of each version), a web page that links to images
  (your receiver maker's downloads, say: its address is remembered on the receiver, and backups of
  somebody's configured receiver are marked), a `.zip` of your computer, or an address. **System** shortens
  either list to openATV, OpenPLi, OpenViX... The whole file is read
  first: checksums, the receiver it is made for, its kernel, that no file would land outside its folder,
  and the room it needs. If there is room for both, the new system is unpacked beside the old one, which
  is deleted only then. The kernel is written last and read back. The page can put BoxDeck, this
  system's root password (its hash), its SSH keys and its HTTPS certificate in the new one. It can be cancelled until something is deleted.
- The running image and the next one to start can't be removed or replaced. Nor can one whose kernel
  partition isn't exactly the one its `STARTUP_LINUX_N` reads. A removal or installation cut short (a
  power cut) leaves the place marked "Unfinished": it can't be started, only installed again or removed.
- A new image starts with its own first settings. Without "Use this image's root password in it", it keeps
  its own: often none, or, in somebody's backup, one that others know.

### Remote

`http://RECEIVER:8099/remote` (the "Remote" link on the setup page, in its own
tab): a remote control, with what the TV shows beside it (picture and menus), refreshed every 4 s while
the tab is visible and after each key: the menus first, then sharper menus and the picture once the keys pause. Holding a button gives its long press; the PC keyboard
works too (arrows, Enter, Esc, digits, +/−, Page Up/Down, M, I, E, R G Y B).

- Keys go into Enigma2 the way the real remote's do: `eActionMap.keyPressed()` with the box's remote
  name, such as `dreambox advanced remote control (native)` (read from `/proc/bus/input/devices`; the
  keymap binds keys per remote), and the Linux key codes. Press, release, and for a long press the
  long flag in between.
- `/screen` is a JPEG of the TV, made by `grab` (about 1.6 s on this box, whatever the size: reading the TV's
  picture is what takes long). The page asks for its two halves instead and lays one over the other:
  `/screen?part=menus`, the menus alone as a see-through PNG (0.6 s), and `/screen?part=video`, the
  picture alone (1.2 s). Once the keys pause, `/screen?part=sharp` gives the menus at their full size, for small texts (0.9 s). One grab of each at a time (browsers asking meanwhile share it). A channel the box can't decode shows the openATV logo
  behind, as on the TV.

### Watch in the browser

`http://RECEIVER:8099/watch` (or the "Watch channels" link on the setup page, which opens it in its own tab and goes back
to that tab on the next click):
three columns: the favourites lists, the chosen list's channels, then the player. Click a list,
then a channel, and it plays in the page. It works on a phone too (the player on top, the lists as a
row of tabs, then the channels). Up/down
arrows change channel, and so does its number, typed as on a remote: it shows on the picture, and the channel starts after a
short pause, or with Enter (Esc forgets it). The page shows what's on now and next, and remembers the list, channel and
quality: opened again, it resumes the last channel by itself (muted if the browser won't allow
sound before a click; clicking the picture turns it on). The URL shows the list and channel
(`watch#list=7-0-w-fav-algeria&ch=berbere-tv&id=1f4.3e8.2.e080000`, `id` being
SID.TSID.ONID.namespace, or `iptv:` and BoxDeck's own id for IPTV entries); such a link opens that channel
directly (by `id`, else by name), and back/forward move between channels.
`watch#ref=SERVICEREF` plays a service that is in no list.

- `/stream?ref=REF&q=fhd|hd|sd|low` zaps the box, has its hardware encoder transcode to
  H.264/AAC (FHD 1920x1080 6 Mbit/s, HD 1280x720 2.5 Mbit/s, SD 1024x576 1.2 Mbit/s, Low 640x360 0.6 Mbit/s), and relays
  the stream from port 8001. Browsers can't read port 8001 directly: it sends no CORS headers and
  is a different origin, so the plugin relays it through its own port. The page plays it with
  mpegts.js 1.8.2 (Apache-2.0, `web/vendor/`), with a patch to choose the channel in a stream as broadcast, and two for Safari/WebKit (described at
  the top of the file; keep them when updating the library, and raise the `?v=` number in
  `watch.html`, since browsers cache the file a day). iPhone Safari stopped after ~4 s with
  "Media failed to decode": the box's encoder sends a different SPS from its 2nd keyframe on
  (same decoding fields, but its VUI block dropped), and mpegts.js passes in-band SPS/PPS on
  to the decoder. On Safari they are now left out (the init segment's SPS stays in force), and
  AAC is declared as plain AAC (`mp4a.40.2`) instead of HE-AAC, as on Android. "Log on the Watch page" in the menu shows the player's log
  under the picture, then what the receiver did (`watchlog.py`), with a Copy button: for browsers that can't be inspected
  from a PC, and receivers we don't have.
- FHD was measured on 2027-01-01 on this kind of receiver (Hi3798MV200): in real time from 720p50 and 1080i channels, two streams at once too,
  about 25 to 29 pictures a second whatever `framerate` asks for, as in HD. HD stays the default. Other receivers' encoders may not reach it: untested.
- **The four qualities are BoxDeck's own** (`QUALITIES` in `watch.py`), since the stream server knows none by name. It takes separate values only, with each
  request: `?bitrate=...?width=...?height=...?vcodec=...`. Without `bitrate` it sends the channel as broadcast; anything else left out gets a fixed value (720x576,
  25 pictures a second, H.264, AAC), not what is set on the receiver. Each request overwrites the encoder's values in `/proc/stb/encoder/N`.
  (The names were looked up in openATV 8.1's Enigma2 on 2027-01-01, the rest in openATV's source, `lib/dvb/streamserver.cpp`.)
  The numbers the qualities have in IPTV links (`QUALITY_CODE` in `xtream.py`) are BoxDeck's too: never change one, the apps' favourites hold them.
- openATV has presets of its own, in its "Transcoding Settings" plugin. They are for what OpenWebif streams: BoxDeck neither reads nor changes them.
  One is chosen for each encoder, and the stream server doesn't know them either: OpenWebif writes their values in the address. All are H.264, 25 pictures a second:

  | openATV's preset | Size | Mbit/s | The same in BoxDeck |
  |---|---|---|---|
  | Very Low | 720x576 | 0.8 | |
  | Low | 720x576 | 1.2 | |
  | Medium (its default) | 1280x720 | 2 | |
  | High | 1280x720 | 2.5 | HD |
  | Higher | 1920x1080 | 4 | |
  | Best | 1920x1080 | 6 | FHD |
  | Maximum | 1920x1080 | 8 | |

- A channel starts in about 2–3 s. If the encoder produces nothing within 8 s, the stream answers
  504 and the page says the channel is probably encrypted. That's the case for the TNTSAT
  channels (France 2, M6, ARTE…): the box doesn't descramble them, even on TV. Canal+ channels
  such as CNEWS work.
- A stream counts as playing only once picture data arrives in clear (`lacks()` in `watchlog.py`), so a channel of which only the sound is
  decrypted isn't shown as playing; a radio channel, which lists no picture, plays. Without one, BoxDeck looks whether the TV itself is on that channel with a
  picture (`_tv_shows()`: its decoder knows the picture's size, and doesn't on a channel that stays encrypted). If so, the answer is 424 instead of 504, and says that
  the TV shows the channel but its stream probably stays encrypted: seen on 2026-12-27, when the softcam gave its keys for the TV but late or never for
  streams. This only detects it: the TV is never switched because of it, so of a channel the TV isn't on, nothing is said about the TV:
  the answer is 428 then, and suggests "Always zap" (a channel can be decrypted for its stream only once the TV is on it: M6, that day).
  A missing sound is only told in the log.
- "In clear" is only what the stream says: the softcam's relay marks all it decrypted so, with the wrong key too (two 4K channels on 2027-01-02). So at least one
  picture must also begin as MPEG wants it (`00 00 01`), or it counts as no picture. With a 4K channel the first 96 kB can hold no beginning: up to
  512 kB are then waited for, and sent as they are if there is still none. Such a channel sends its list of contents about once a second, in several packets:
  without it, the largest part of the stream is taken for the video. Only the start of a stream is looked at, not a key that goes wrong later.
- A converted stream can have a picture but none of the sound it lists (HSE HD on 2027-01-01, for two minutes, cause not found; not since). Players then wait
  for ever. After 3 s BoxDeck asks the encoder once more; if that gives no sound either, it takes the sound out of the stream's list (`watchlog.Mute`), so the
  picture plays alone, in the apps too, and the page says so.
- Over HTTPS, a browser that left while the receiver was waiting for a slow line wasn't noticed: its stream went on for nobody, kept the tuner, and the
  next channel said "Someone else is watching" (2027-01-01, changing channels and qualities fast from outside). Twisted never closes such a connection:
  `core.left_unnoticed()` is asked at each piece sent, and closes it. IPTV streams ask it too.
- An open Watch page has one stream at a time (`core.only_stream()`): it sends a random number of its own and a count with each request (`X-Viewer`), and
  the receiver ends what the same page opened before. BoxDeck TV sends it too
  (`Viewer` in `app/lib/api.dart`, since 2027-01-01: after 1.0.3); IPTV apps don't.
  Why a random number, and not something that exists already (decided 2027-01-01):
  - The login's cookie is different on each device, but at home there is often none (a login is optional there), and a browser's tabs share it: a channel
    opened in one would end the other's. It doesn't say either which of two requests is the newer one, so the count would be needed anyway.
  - The account or the address: two televisions can have the same.
  - The IMEI: Android (since 10) and iPhones don't give it to apps, and computers, most televisions and web pages have none. The systems' other identifiers
    differ from one to the next, and last: a server could follow a device with them. This number is never saved, and is gone when the page or the app closes.
  - What it can't do: an app that crashed has a new number when it starts again, so the stream it left ends only once the receiver sees its connection closed.
- "Original" (`q=raw`) is there too, as broadcast: up to 15 Mbit/s, and a note under the picture recommends the BoxDeck TV app for it. Chrome and
  Edge play progressive H.264 with MP2 sound (ZDF HD); not MPEG-2 video, nor the 1080i channels tried on 2026-12-26 (HSE HD, Al Jazeera English HD, Berbere TV:
  pairing their fields in the player and skipping the first pictures didn't help). The page then says so, and names Firefox, which
  played Original where Edge failed, and the app. A channel with AC-3 sound only (TF1) is silent, in Firefox and Edge alike. Such a stream names every channel of its frequency: the
  page tells the player which one (`programNumber`).
- A receiver without an encoder can't give FHD, HD, SD or Low: openATV's stream server answers "409 Conflict" then, as when its encoder is taken.
  BoxDeck looks for an encoder (`encoders()` in `watchlog.py`) only to say which it is (501: none found; 503: busy).
- Qualities are hidden (`offered()` in `watch.py`) only where the receiver itself says it can't give them, never because BoxDeck finds no
  encoder: a receiver can have a kind it doesn't know (a GTMedia GTX did). Links that ask for a hidden one still work as before.
  - All but Original: `/usr/lib/enigma.info` has both `transcoding=False` and `multitranscoding=False`, and no encoder is found. Both lines count:
    the Multibox 4K PRO and the GTX convert, with `transcoding=False` and `multitranscoding=True`.
  - FHD: the driver lists its sizes (`/proc/stb/encoder/0/display_format_choices`), without 1080p.
  - Where only Original is left, the Watch page says why. It knows it from `capabilities` in `GET session` (no `transcoding`), not from the list: an IPTV
    profile can be allowed Original only.
  - Read on 2027-01-01 in images, not tried on these receivers: openATV 8.1 for the Zgemma H17 Combo and Twin (the first rule; a tester's H17 refused to
    convert), OpenPLi 10.0 for the Vu+ Ultimo 4K and GigaBlue Quad 4K (`480p 576p 720p`).
- Channels on openATV's stream relay list (`/etc/enigma2/whitelist_streamrelay`) are decrypted by the softcam's stream relay, not by
  the receiver's stream server, which gives them still encrypted. BoxDeck takes them from the relay (`softcam_relay()` in `watch.py`), in every
  quality, for the page, the app and IPTV apps. If the relay doesn't answer, or gives no picture, the stream server is asked as for the other channels
  (so a channel that can't be decrypted at all takes up to 16 s to say so).
- The TV keeps its channel when a tuner can receive the other one beside it: a free tuner, or a channel on
  the same transponder. Enigma2 itself is asked (`isPlayable`). Otherwise the TV is switched to the channel: with one
  connected tuner, the box receives one transponder at a time. If another viewer's stream keeps the tuner that would be needed, the
  TV isn't switched either: it would lose its picture for nothing. The answer is 429 then, and says so. If a stream beside the TV's channel gives no
  picture, the TV keeps its channel all the same, and the answer (428) suggests "Always zap". That is "Smart zap", the default. "TV while watching" on the Tuners screen
  also offers "Always zap" (the TV follows) and "Never zap" (a channel no tuner can receive beside the TV's is
  refused, with 423). If the image itself fails to switch the TV, the channel is streamed beside the TV's when a tuner can receive it, and
  the reason is in the Watch page's log. Detection and scans refuse to start (409) while a stream is open.

- **Channel numbers** are the receiver's: on from one list to the next, or from 1 in each list if the
  receiver is set to alternative numbering. The search box takes a number too. A number typed on the page or in the app is
  looked for in the list shown, then in the list that has it, which opens (with alternative numbering, only in the list shown).
- **IPTV entries** of the favourites lists (a web address instead of a satellite channel) are listed and
  play too, in the page and in IPTV apps (`iptv.py`). The receiver passes the stream on as it is: no tuner, no
  encoder, and the TV keeps its channel. An "IPTV" badge marks these channels, and the lists that hold nothing else; beside the
  name of a satellite channel being watched is its satellite's position. An entry's address, which can hold a login, never leaves the receiver:
  the page gets BoxDeck's own (`/iptv/ID.m3u8`), also for everything an HLS playlist names. Only the
  lists' own entries are fetched, and an address from the internet can't lead to a device at home.
  - The browser must be able to play the stream: HLS plays by itself in Safari and recent Chrome and
    Edge; Firefox plays it with hls.js 1.7.5 (Apache-2.0, `web/vendor/`), loaded only where it is needed.
  - Some entries hold a code instead of a web address (Pluto TV's `pluto://`...): BoxDeck asks the receiver's plugins for the address
    each time the channel is played, as Enigma2 itself does (`WHERE_PLAYSERVICE`), whichever plugin it is. Without such a plugin, or
    on an image without that feature, these entries aren't shown.
  - Left out too: other addresses that aren't web ones, and those that are a satellite channel after all (the receiver's own ports 8001, 8002, 9999 and 17999).

### IPTV profiles (Xtream login)

The "IPTV profiles" screen of the page. A profile is a login for an IPTV app's **Xtream Codes**
option (most apps have one): a username, a password, the favourites lists it gets and the streams
(Original, or transcoded FHD/HD/SD/Low). In the app enter the server `http://RECEIVER:8099` (the
plugin's own port, which the page shows; these addresses are not on port 80), the username and the
password; the app then reads,
at the top of the server:

- `player_api.php?username=…&password=…`: the account (`auth: 0` for a wrong login), then with
  `action=`: `get_live_categories` (one per list; with several streams, one per list and stream,
  "Fav Algeria (SD)"), `get_live_streams[&category_id=]` (name, logo from the receiver's picons,
  `epg_channel_id` matching the guide), `get_short_epg&stream_id=[&limit=]` and
  `get_simple_data_table&stream_id=` (titles and descriptions in base64, as the apps expect).
  Films and series: empty lists.
- `xmltv.php?username=…&password=…`: the XMLTV guide for the profile's lists (7 days of whatever the
  receiver's EPG cache holds).
- `live/USERNAME/PASSWORD/STREAM_ID.ts`: a channel, through the plugin's relay (see below).
- `get.php?username=…&password=…&type=m3u_plus&output=ts`: the same channels as an M3U playlist,
  for apps without the Xtream login (the page's **M3U** button shows it and the guide address).

The plugin serves these four on its own port 8099 only (not through OpenWebif), with
`/picon/NAME.png` for the logos (only files the picon folders list: the one chosen in openATV's settings, `/usr/share/enigma2/picon`, then
those Enigma2 found on USB sticks and disks, `_picon_dirs()` in `export.py`; network drives only if chosen).
Profiles are saved in `/etc/enigma2/boxdeck-profiles.json`, with a number for each channel and
list, given the first time they're seen and kept: stream id = channel number × 10 + stream (raw 1,
hd 2, sd 3, low 4, fhd 5), so the app's favourites survive changes to the lists. A channel in two lists
keeps one stream id. Usernames are unique whatever their case (some apps don't tell it apart);
usernames and passwords are letters, digits, `.`, `-`, `_` (they go into URL paths).

Profiles keep each device's lists tidy; they don't restrict anything: the password is in every
stream link, so it must not be a real password (the page offers a random one).
- The stream links go through the plugin, not port 8001 directly. The 8001 stream server
  only serves a channel a tuner can reach right now: with the box on a Nilesat channel, an Astra
  link on 8001 answers "200 OK" followed by "400 Bad Request". (OpenWebif's "Zap before
  streaming" doesn't apply to direct 8001 links.) The plugin switches the box to the channel
  first if no tuner can reach it, then passes the stream on unchanged. A channel starts in about 1.5–2.5 s.
- "Original" is the broadcast as is (H.264 with MP2/AC3 sound, 1080i on many channels): IPTV
  apps built on VLC/ffmpeg play it. Choose a transcoded quality only for apps that can't.
- The guide only has programmes the receiver has seen: channels on transponders it has tuned
  recently, plus those whose transponders carry the guide for other channels. In December 2026
  that was about 80 of ~1,000 channels.

### IPTV sources

The "IPTV sources" screen of the page brings the channels of an IPTV provider onto the receiver (`sources.py`; the
"IPTV profiles" above go the other way). Give a playlist's address (M3U), an Xtream login, or a Stalker portal with the MAC address it knows, press
"Read the categories", tick those you want: each becomes a favourites list ("My provider | Sport"), on the TV, on the Watch page, in the app and in the profiles. Enigma2 shows
and plays them by itself: no other plugin is needed.

- Only live channels: films and series are left out. At most 10,000 channels per source.
- The lists are read again every day (a failure leaves them as they were, and is tried again three hours later), or with "Read
  again". A category that disappears at the provider keeps its list, and the page says so.
- **TV guide** (`guide.py`): the provider's own XMLTV guide (named in the playlist's first line, `x-tvg-url` or `url-tvg`, or the
  Xtream login's) is read with the lists and put into Enigma2's guide. So it is everywhere: the TV's menus, the Watch page, the app
  and the profiles. Another guide's address can be given for the source instead. Channels are matched by the provider's id for them
  (`tvg-id`), else by name, whatever the quality ("TF1 HD" is "TF1"). Four days are kept, two above 1,500 channels, one above
  4,000. A guide that can't be read changes nothing in the lists; it is tried again the next day.
- BoxDeck only writes and removes its own lists (`userbouquet.boxdeck_…`). New ones go to the end, so the other channels keep their
  numbers. `bouquets.tv` is saved in `/etc/enigma2/boxdeck-backup` before each change. A list deleted on the TV or in OpenWebif
  isn't made again.
- The address and the login are kept in `/etc/enigma2/boxdeck-sources.json`, readable by root only, and never sent back to
  the page. Enigma2 needs each channel's full address in the list's file, though, often with the login in it.
- **Stalker portals** (Ministra; `stalker.py`): the provider knows the receiver by a MAC address (some want a username and a password
  too). Such a portal gives no fixed address for a channel, only a link good for a moment. So the lists hold an address of BoxDeck's
  own (`http://127.0.0.1:8099/stalker/…`), which answers the receiver alone: it asks the portal for a link each time the channel is
  opened, and sends the player there. These channels therefore need BoxDeck running. The portal's guide is used (30 hours to four
  days, by the number of channels). The MAC address is treated as a password: never shown again, never logged, and kept in
  `boxdeck-sources.json`; the channels' portal codes are in `boxdeck-stalker-….json`, readable by root only. A portal keeps one session per
  MAC address: another box or app with the same one ends BoxDeck's, which then starts a new one. While a channel plays (TV, Watch
  page, app or profile), BoxDeck tells the portal so every 90 seconds, or as often as it asks, as real boxes do. If the portal sends BoxDeck to
  another server, the MAC address doesn't follow: the page names that server, for you to give as the new address. Tried with a made-up
  portal (`tools/stalker_portal.py`), not with a real one yet.
- **Portals already entered in the EStalker plugin** are listed at the bottom of the screen, each with an "Import" button: it reads
  the categories with the MAC address you choose (by its place in the plugin's file, `e-portals.txt`: none is shown), and the portal
  becomes a source like the others. The plugin's file is only read.
- **Xtream logins already entered in the XStreamity plugin** (`playlists.txt`) are listed below them, with the same button: the page
  gets each one's name and server, never the login.

Below, the same screen has the **IPTV lists already on the receiver** (from its image, a plugin or made by hand). Each can be
downloaded, after root's password since an address can hold a login: as M3U, with the channels' own addresses, for an app that plays
them without the receiver; or as Enigma2's own file (`.tv`), exactly as it is. Lists whose channels
hold a code for a plugin instead of an address (Pluto TV's, see "Watch in the browser") aren't there: an IPTV profile's M3U has
them, through BoxDeck.

### Dish signal log

The "Dish signal" screen of the page: one chart per satellite over 24 hours, 3 days or 14 days, a
summary (latest, lowest, median, readings without signal) and every reading in a table. It is meant
to show what rain does to each dish, and whether a cut outlasts the rain (water in a connector, the
switch).

- **While watching** (TV on): every minute, the plugin reads Enigma2's own figures for the channel
  on screen (quality %, SNR dB, lock). Different channels have different levels, so this line jumps
  when the channel changes.
- **In standby**: every 10 minutes, the worker tunes each satellite in turn on the same reference
  transponder (the Ku one with the most channels in lamedb, on the port the tuner setup uses), reads
  the SNR and strength 5 times (median), then reads the SDT. A reading counts only if the network
  ID (TSID/ONID) is the expected one. This is the line to compare day to day.
- No reading starts while a stream, a detection or a scan runs, during a recording or 5 minutes
  before one. Leaving standby or starting a stream stops a reading at once.
- "Measure now" takes a standby-type reading at any time (with the TV on, the picture stops for
  10–20 s and comes back on the same channel).
- A note above the graphs always says it: with the TV on, only the satellite of the channel being watched is read, so
  another's graph can be almost empty.
- Saved in `/home/root/boxdeck-signal.jsonl` (one line per reading, written every 10 minutes,
  14 days kept).

### Receiver usage

The "Receiver usage" screen shows, every 2 seconds, the processor's use (the whole and each core), the memory, the
temperature, the network and the disks, with a graph of the last 5 minutes. Below are the TV's channel and the streams BoxDeck
is sending: the channel, who watches (a user's name, or the device's address), the tuner it takes (when that is certain), what the receiver converts it to, and the bitrate
really sent. A dashed line on the graphs marks the moment a stream starts or ends: start one in another tab or in
BoxDeck TV, and see what it costs. The receiver measures only while this screen is open.

- What a receiver doesn't tell is left out. The graphics chip's use isn't shown: it draws the menus only, and the driver of the
  receiver this was tried on always says 0. Nor is whether its video converter is taken by something else than BoxDeck.
- Streams taken straight from the receiver (port 8001, OpenWebif) aren't in the list, but count in the figures.

### Languages

English, Arabic, Czech, Dutch, French, German, Greek, Hungarian, Italian, Kabyle, Persian, Polish, Portuguese (Portugal's),
Romanian, Russian, Slovak, Spanish, Turkish and Ukrainian (Arabic and Persian are laid out from right to left). Only Arabic, French, German and
Kabyle were checked by a speaker; the others were made with AI: corrections are welcome. The pages follow the browser's
language, or the one chosen at the bottom of the menu (kept in that browser); the TV screen follows the
receiver's. Dates, numbers and file sizes are written the browser's own way for that language (its country
included: `1,5 MB` in Spain, `1.5 MB` in Mexico). A job's log, the channel names and the plugins' own descriptions stay as they are.

To add a language or correct one:

No code to write: a language is one file, and the menu offers the files there are.

1. `python tools/i18n.py --new sv` writes `plugin/BoxDeck/lang/sv.json`: every English text, with an empty
   place for its translation. `{0}`, `{1}`… stand for values and tags such as `<b>` stay; their order may
   change, except in the TV screen's texts. A text left empty shows in English.
2. Fill in `"name"` at the top with the language's own name (`Svenska`) when it is ready: that puts it in
   the menu.
3. `python tools/i18n.py` lists what is missing, no longer used, or has other values than the English.
   The test suite checks the same, so a text changed in the code can't be forgotten in a language.

To translate in Excel, or to see the languages side by side:

- `python tools/i18n.py --export texts.csv` writes one row per text and one column per language. Add a code to
  start a new one: `--export texts.csv sv`.
- `python tools/i18n.py --import texts.csv` brings the sheet back into `lang/` (save it as "CSV UTF-8"; commas or
  semicolons). It says what changed, and writes nothing if something is wrong, such as a lost `{0}`.

### Files

- `plugin/BoxDeck/`: the plugin. `plugin.py` (entry points, TV screen), `core.py` (jobs,
  apply, scan, favourites), `web.py` (API and page), `worker.py` (direct tuner access, runs as a
  separate process while Enigma2 has released the tuner), `watch.py` (channel lists, EPG,
  stream relay), `export.py` (lists, logos, M3U writer, XMLTV guide), `xtream.py` (IPTV profiles and the Xtream API), `sources.py` (an IPTV provider's channels as favourites lists), `lists.py` (the favourites lists: changes, backups), `signallog.py` (dish signal log), `usage.py` (what the receiver uses now), `remote.py` (remote keys, TV picture), `auth.py` (who may use the page and API: logins, HTTPS certificate), `acme.py` (trusted certificate from Let's Encrypt), `sshkeys.py` (SSH keys), `images.py` and `slots.py` (the receiver's systems: the screen's side, and the work itself, a separate process for the slow part), `return.sh` (put in a system started for a try), `softcam.py` (softcam choice), `qr.py` (QR codes, no library: byte mode, level M, versions 1-10), `plugins.py` (installed plugins, removal with backups), `feed.py` (installing plugins, from the package lists or a file), `ipk.py` (what a package holds), `uploads.py` (files sent by the browser), `web/index.html` (setup page),
  `web/watch.html` (Watch page), `web/remote.html` (Remote page), `lang/` (the translations), `i18n.py` and
  `web/i18n.js` (which use them, on the TV screen and in the pages).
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
  export (lists, M3U writer, guide), the IPTV profiles and Xtream addresses, the web routes
  and the Watch API. A file left open fails the run too.

The guide is built with ElementTree. The playlist has no library to build on (extended M3U is a
player convention with no escaping), so `export.M3UWriter` makes every value safe instead: encoding
repaired, line breaks and control characters removed, no double quote in attributes, no comma in
titles. `tests/test_m3u.py` checks that hostile names can't break the two-lines-per-entry structure.
- `tools/apitest.py`: `status`, `detect [tuner...]`, `apply`, `scan [orbital...]`, `lists`.
- `tools/detect_ports.py 0 AD`: detects some ports and prints every candidate with its score.
- `tools/relaytest.py REF [seconds] [fhd|hd|sd|low]`: reads `:8099/stream` and reports start
  time and bitrate.
- `tools/browsertest.py [URL] [seconds] [shot.png] [js]`: runs the Watch page in headless Edge
  and prints the player state every 3 s (`$env:BT_SIZE='390,844'` for a phone-sized window).
- `tools/testserver.py`: a server for BoxDeck TV without a receiver, with made-up channels that work or fail in each
  way (`docs/PROTOCOL.md`); Python only. `tools/testserver-iis/`: the same in C#, to host in IIS (its README).
- `tools/stalker_portal.py`: a made-up Stalker (Ministra) portal whose channels play, to try reading one without a provider:
  expired tokens, refused MACs, odd addresses and other faults, chosen at its start or while it runs (`--help`); Python only.
- `tools/syntax_check.py`: used by `deploy.ps1` (the box's Python has no `py_compile`).
- `tools/make_ipk.py`: builds the package, `dist/enigma2-plugin-extensions-boxdeck_VERSION_all.ipk`
  (the version is `VERSION` in `core.py`), with Python only.
- `packaging/oe-alliance/`: the recipe with which the images built from
  [oe-alliance-core](https://github.com/oe-alliance/oe-alliance-core) (openATV, OpenViX, OpenHDF…) can offer BoxDeck
  in their own plugin list. It builds the branch `release`, which only moves when a version is published.
  `packaging/openpli/`: the same for [OpenPLi](https://github.com/OpenPLi/openpli-oe-core).
- `tools/make_screenshots.py`: makes this page's screenshots (`docs/screenshots/`) from the real pages
  with made-up data, in headless Edge; no receiver needed.
- `tools/i18n.py`: finds the texts to translate and checks the languages (see Languages).
- `tools/make_icons.py`: draws the icons (SVG in the script) and renders the PNGs with headless
  Edge: `plugin.png` for the TV's Plugin Browser (150x60, the size the pDreamy-FHD skin's tiles
  show), and in `web/icons/` the page's, Watch's and Remote's icons for the browser tab (SVG) and
  phone home screens (512x512 PNG, also used by iOS's "Add to Home Screen"), with a web app
  manifest each. Pinned on a phone, the three get their own icon and name (BoxDeck, Watch, Remote).

### How the detection decides

- The worker sends DiSEqC 1.0 committed commands (`E0 10 38 Fx`) and tunes through the Linux DVB
  API, assuming a universal LNB (9750/10600 MHz, switch at 11700).
- The position a network announces is not trusted on its own: on 7°W one network announces 0°,
  and transponders such as 10971 H exist on both 7°W and 8°W. Candidates are the satellites
  within 1.5° of the announced position and of the satellite whose transponder locked; each is
  scored by probing transponders only it carries. The one with the most evidence wins (the announced
  position counts as one more lock, and decides between equals), not the best ratio; when the first
  two are close, more transponders are probed for both. With an old satellites.xml, a wrong
  satellite can have a single transponder to try and score 1 out of 1. Without a confirmed winner the port is
  reported "not confirmed" and the proposal leaves it empty.
- The signal strength reading is 0 whenever there is no lock on this tuner (avl62x1), so an
  empty port can't be skipped early.

## Earlier scripts (reference)

- `sshrun.py`: runs a command on the box, optionally uploading files first. Logs in with your SSH key, or asks for the password.
- `rawtune.py` + `sdt_lib.py` + `runraw.sh`: first port test, with Enigma2 stopped.
- `final.sh`: writes one receiver's tuner settings and checks the signal on CNEWS.
- `sdt.py`: prints the network ID and channel names of the transponder currently tuned.

## Notes

- Edit `/etc/enigma2/settings` and `lamedb5` by hand only while Enigma2 is stopped (`init 4`,
  then `init 3`): it rewrites them when it exits. The plugin changes them through Enigma2 instead.
- PowerShell 5.1 strips double quotes inside arguments passed to `python`: put remote commands
  with quotes in a `.sh` file and upload it with `--put`.
- An OpenWebif zap to a channel whose transponder doesn't lock leaves the signal reading of the
  previous transponder: the network ID from the SDT tells what is really tuned.
