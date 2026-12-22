# novaler-setup

Tools for the Novaler Multibox 4K PRO receiver (openATV 8.1, 192.168.52.184, SSH as root with a
password the user gives; never store it). Main piece: the TunerSetup Enigma2 plugin in
`plugin/TunerSetup/`, deployed with `deploy.ps1`. See README.md for what it does and the API.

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
- Overlap with OpenWebif is intended: where both do the same thing (watching, channel lists and
  EPG, export, softcam), the user finds the plugin's version much better (decided 2026-12-22).
  Don't argue against overlap; build what the user asks to the plugin's standard. Each new action
  adds to the unauthenticated API (see the security to-do below). Editing bouquets stays in
  OpenWebif's bouquet editor (old-looking but it works): the user doesn't want it rebuilt.
  Timers aren't wanted either (the box has no storage for recordings).
- The code is on GitHub (https://github.com/sferhah/novaler-setup, **public**): commit and push
  each change once it's tested on the box, so it can be reverted. Never commit the password or
  other secrets. `.gitattributes` keeps LF endings, since the files run on the Linux box.

## To do

- **A proper icon for the plugin** (asked 2026-12-22). The TV's Plugin Browser shows a generic
  "PLUGIN" tile, since there is no `plugin.png`: `Plugins()` in `plugin.py` already uses one if it
  exists. Check the size the browser's tiles use (the other plugins' icons), add the file to
  `deploy.ps1`'s list, and screenshot the Plugin Browser to confirm.

## To do at the end: security

Deferred on 2026-12-21 at the user's request. Do these before calling the project finished:

- **Remove the port 8099 listener** (`register()` in `plugin/TunerSetup/web.py`, `_Wrapper`
  class). It was added as a fallback in case OpenWebif didn't load the plugin, but the OpenWebif
  route `/tunersetup/` works. Port 8099 has no authentication and bypasses OpenWebif's password
  even when that is on. Also drop the "(or port 8099)" text in `plugin.py` and the README.
- **The API has no authentication of its own.** Through OpenWebif it follows OpenWebif's setting,
  which is currently off: anyone on the LAN can run detection/scans, apply a tuner setup, remove
  favourites entries, switch or stop the softcam (runs a start script as root, chosen from the ones
  in /etc/init.d only), remove plugins or restore their backups (opkg remove / tar as root, only
  plugins the list shows), or restart the TV interface. Discuss with the user: enable OpenWebif
  HTTP authentication (check VLC streams/playlists still work), and whether POST endpoints need
  extra protection (e.g. CSRF: any web page in the user's browser could POST to the box).
- **The playlist and streams are open too** (`/tunersetup/playlist.m3u`, `epg.xml`, `stream`). If
  auth is added, check the user's Apple TV IPTV app can send it (e.g. `http://user:pass@…` in the
  playlist links), or keep these read-only paths open on the LAN on purpose.
