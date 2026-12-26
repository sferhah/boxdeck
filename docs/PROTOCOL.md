# The protocol of BoxDeck TV, version 1

What a server must answer for the app [BoxDeck TV](../app/README.md) to watch its channels. It isn't tied to a kind of
receiver: BoxDeck's plugin for Enigma2 is one server, and [tools/testserver.py](../tools/testserver.py) is another, a
small one to read or to try an app with. The plugin's other calls (tuners, images, plugins...) aren't part of it.

- HTTP, on port **8099** (the app looks for servers of the home network there), or HTTPS, on port 8443. Another port works
  if it is typed. Everything is at the top of the address: `http://SERVER:8099/api/session`.
- JSON in UTF-8. A `POST` sends `Content-Type: application/json`, and its body may come in chunks
  (`Transfer-Encoding: chunked`, without a `Content-Length`): the app does so.
- An app ignores the fields it doesn't know. A field marked *optional* may be missing or `null`.
- A `ref` (a channel) and a `file` (a list) are any text the server likes. An app gives them back as they are, URL-encoded, and
  remembers them: they should stay the same from one day to the next. It doesn't look inside: where a channel comes from is the
  server's business, which says what to show and what to open.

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
| `iptv` | Channels that come from the web |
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
{"bouquets": [{"file": "news", "name": "News", "channels": 12, "icon": "satellite"}]}
```

- `channels`: how many can be watched.
- `icon` (*optional*): `satellite` or `web`. An app draws it in its own way, and a plain television for a name it doesn't know;
  `satellite` when it is missing.

### `GET api/channels?bouquet=FILE`

```json
{"items": [
  {"type": "section", "name": "France"},
  {"type": "channel", "ref": "abc", "name": "One", "available": true, "number": 1, "logo": "one.png",
   "icon": "satellite", "badge": "19.2°E", "qualities": ["raw", "hd"], "stream": "stream?ref=abc", "kind": "ts",
   "now": {"begin": 1798300800, "duration": 1800, "title": "The news"}, "next": null}
]}
```

- `available`: `false` hides the channel, and nothing more is needed about it. It must be `true` for the others.
- `number` (*optional*): its number on the remote.
- `icon` (*optional*): as for a list.
- `badge` (*optional*): a word or two on where it comes from. Shown with the channel being watched, and in a list whose `icon` isn't the channel's.
- `qualities` (*optional*): what can be chosen for it, `raw` or an `id` of `api/qualities`. Empty: nothing to choose. Missing: all of them.
- `stream` (*optional*): what to open to watch it, see [Watching](#watching). `stream?ref=REF` when it is missing.
- `kind` (*optional*): what `stream` gives, `ts` (MPEG-TS), `hls` or `file` (anything else a player may open). `null` when only asking can tell, `ts` when it is missing.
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

A channel's `stream` is an address on this server, **relative and without a slash at the start**, percent-encoded. It is
never the address of somebody else's server: that can hold a login, and the app fetches everything from this one.

- If the channel has `qualities`, the app adds the chosen one: `q=raw` or `q=hd`, after a `?` or a `&`.
- If its `kind` is `null`, the app asks first: `GET STREAM?kind=1` gives `{"kind": "hls"}`, `"ts"` or `"file"`. Then it opens
  `STREAM.m3u8`, `STREAM.ts` or `STREAM`: a player looks at how an address ends.

In an HLS playlist, each address must be relative too (`ID-1.ts`), and lead to this server.

### `GET stream?ref=REF&q=QUALITY`

A channel without an end, as MPEG-TS (`video/mp2t`). What follows holds for any other address given as `stream` too.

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


## Errors

An `api/` call that fails answers `{"error": "What happened"}`, a sentence that can be shown, with the HTTP code:
400 bad request, 401 log in first, 403 refused, 409 busy, 415 not JSON, 429 too many tries, 500 the server's own mistake.

### `GET api/watch/log`

`{"box": ["..."], "steps": ["..."]}`: lines of text for the app's log, about the server and the last channels watched. No address or login in them.

## Older apps and servers

The apps and servers of before 2026-12-26 know none of `icon`, `badge`, `qualities` (of a channel), `stream` and `kind`.

- **A server that older apps may use** gives what they guess from, as BoxDeck does: a `ref` that starts with `iptv:` for a channel from the
  web, watched at `iptv/` and the rest of its `ref` after asking its kind; `iptv` in each list, how many of its channels are such; `sat` in
  the others, the satellite in tenths of a degree going east (192 is 19.2°E, 3530 is 7.0°W).
- **The app** guesses in the same way each of these fields that a server doesn't give.

## Trying a server

`python tools/testserver.py` starts one with channels that work, that fail in each of these ways, and IPTV.
`tests/test_protocol.py` checks the answers of the plugin and of the test server against this page.
