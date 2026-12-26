# The protocol of BoxDeck TV, version 1

What a server must answer for the app [BoxDeck TV](../app/README.md) to watch its channels. It isn't tied to a kind of
receiver: BoxDeck's plugin for Enigma2 is one server, and [tools/testserver.py](../tools/testserver.py) is another, a
small one to read or to try an app with. The plugin's other calls (tuners, images, plugins...) aren't part of it.

- HTTP, on port **8099** (the app looks for servers of the home network there), or HTTPS, on port 8443. Another port works
  if it is typed. Everything is at the top of the address: `http://SERVER:8099/api/session`.
- JSON in UTF-8. A `POST` sends `Content-Type: application/json`, and its body may come in chunks
  (`Transfer-Encoding: chunked`, without a `Content-Length`): the app does so.
- An app ignores the fields it doesn't know. A field marked *optional* may be missing or `null`.
- A `ref` (a channel) and a `file` (a list) are any text the server likes, except that `iptv:` at the start has a
  meaning (see [IPTV](#iptv)). An app gives them back as they are, URL-encoded, and remembers them: they should stay the same from one day to the next.

## The smallest server

`GET api/session`, `api/qualities`, `api/bouquets`, `api/channels` and `/stream`. No login, `"capabilities": []`.

## Who asks

### `GET api/session`

Always answered, without a login. It is also how the app recognises a server: `login_needed` must be there.

```json
{"logged_in": false, "login_needed": false, "api_version": 1, "capabilities": ["epg", "logos"]}
```

- `login_needed`: this client must log in first.
- `user`: the name of who is logged in, for a user who only watches (below).
- `api_version`: goes up only when an app made for the one before would no longer work. Missing with BoxDeck 1.3.2 and older.
- `capabilities`: what the server has beyond the smallest one. Anything new is a word more here, not a new version. This
  answer is open to anyone: it shouldn't name the server's software or its version.

| Capability | What it adds |
|---|---|
| `epg` | `now` and `next` in `api/channels`, and `GET api/epg` |
| `iptv` | Channels whose `ref` starts with `iptv:` |
| `log` | `GET api/watch/log` (not listed for a user who only watches) |
| `logos` | `GET picon/FILE` |
| `transcoding` | Qualities other than `raw` |
| `users` | `POST api/login` with a `username` |

The app asks this first. If `api_version` is higher than its own, it says that it must be updated and asks nothing more. What isn't in
`capabilities` isn't asked for, nor shown. Without `capabilities`, it asks for everything, and does without what is refused.

### `POST api/login`

`{"password": "..."}` opens everything; `{"username": "kids", "password": "..."}` is a user who only watches, and is shown
what the server chose for them. The answer sets a cookie, sent back with each request afterwards:

- `boxdeck_session` for everything, `boxdeck_viewer` for a user. They are never taken for each other.
- 403: wrong password. 429: too many tries.

The app keeps the cookie for later starts, never the password, and doesn't read how long it lasts: the server decides. A user's should
last as long as it is used, so that nobody has to type a password again. It sends a password over plain HTTP only inside the home network.
A user's request whose login has ended gets 401, even from where no password is asked.

### `POST api/logout`

`{}`: ends this login.

## What there is to watch

### `GET api/bouquets`

The channel lists, in the order to show them.

```json
{"bouquets": [{"file": "news", "name": "News", "channels": 12, "iptv": 0}]}
```

`channels`: how many can be watched. `iptv`: how many of them are IPTV entries.

### `GET api/channels?bouquet=FILE`

```json
{"items": [
  {"type": "section", "name": "France"},
  {"type": "channel", "ref": "abc", "name": "One", "available": true, "number": 1, "sat": 192, "logo": "one.png",
   "now": {"begin": 1798300800, "duration": 1800, "title": "The news"}, "next": null}
]}
```

- `available`: `false` hides the channel. It must be `true` for the others.
- `number` (*optional*): its number on the remote.
- `sat` (*optional*): the satellite, in tenths of a degree going east: 192 is 19.2°E, 3530 is 7.0°W.
- `logo`: its file under `picon/`, or `null` for none. Always give it if you have the `logos` capability: when it is missing, the app guesses names.
- `now`, `next` (*optional*): `begin` in seconds since 1970 (UTC), `duration` in seconds.

The app asks again every 2 minutes, for what is on now.

### `GET api/epg?ref=REF`

`{"now": {...}, "next": {...}}`, each as above or `null`. Asked once a minute for the channel being watched.

### `GET api/qualities`

```json
{"qualities": [{"id": "hd", "label": "HD 720p"}], "original": true}
```

What `/stream` can convert to, the best first. `original`: whether the broadcast may be asked for as it is, `raw`, which isn't in the
list. A server that converts nothing answers `{"qualities": [], "original": true}`.

### `GET picon/FILE`

A channel's logo, a PNG. Without a login: apps fetch pictures apart.

## Watching

### `GET stream?ref=REF&q=QUALITY`

The channel, as MPEG-TS (`video/mp2t`), without an end. `q`: `raw` or an `id` of `api/qualities`.

- **Answer only once there is a picture**, or with the error that tells why there is none. This is what lets the app say
  more than "it doesn't work". After 25 seconds the app gives up.
- **Closing the connection ends it**: free the tuner at once. The app changes channel by closing one stream and asking for the next.
- A connection that brings nothing for 5 seconds is taken for dead, closed and asked for again. Send a few seconds at once
  at the start if you can: the picture comes sooner.
- If a stream that played ends, the app asks for it again, for as long as it takes.

| Code | What the app tells |
|---|---|
| 401 | A login is needed: asks for the password |
| 409 | The server is busy with something else |
| 423 | The tuner is used for another channel, and the server is set not to take it |
| 502 | No signal, or no tuner free |
| 504 | No picture: encrypted, or no signal |

Any other code is shown as a number. The body is ignored.

### IPTV

A channel whose `ref` is `iptv:ID` is watched at another address. First the app asks what it is:

`GET iptv/ID?kind=1` gives `{"kind": "hls"}`, `"ts"` (MPEG-TS) or `"file"` (anything else a player may open).

Then it opens `iptv/ID.m3u8`, `iptv/ID.ts` or `iptv/ID`. In an HLS playlist, each address must be **relative, without a slash at
the start** (`ID-1.ts`), and lead to the same server: the app fetches everything through a relay of its own.
The provider's address isn't told to the app: it can hold a login.

## Errors

An `api/` call that fails answers `{"error": "What happened"}`, a sentence that can be shown, with the HTTP code:
400 bad request, 401 log in first, 403 refused, 409 busy, 415 not JSON, 429 too many tries, 500 the server's own mistake.

### `GET api/watch/log`

`{"box": ["..."], "steps": ["..."]}`: lines of text for the app's log, about the server and the last channels watched. No address or login in them.

## What may change

`iptv:` makes the app know where a channel comes from, which is the server's business. A later version could give each channel its
stream's address in `api/channels`.

## Trying a server

`python tools/testserver.py` starts one with channels that work, that fail in each of these ways, and IPTV.
`tests/test_protocol.py` checks the answers of the plugin and of the test server against this page.
