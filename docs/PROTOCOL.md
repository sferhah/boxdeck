# The protocol of BoxDeck TV, version 2

What a server must answer for the app [BoxDeck TV](../app/README.md) to watch its channels. It isn't tied to a kind of
receiver: BoxDeck's plugin for Enigma2 is one server, and [tools/testserver.py](../tools/testserver.py) is another, a
small one to read or to try an app with. Its part of the API is `api/session`, `api/login`,
`api/logout` and what is under `api/watch/`: the plugin's other calls (tuners, images, plugins...) aren't in it.

- HTTP, on port **8099** (the app looks for servers of the home network there), or HTTPS, on port 8443. For a name or
  address of the internet typed without a port, the app asks ports 8443 and 443 at once (`GET api/session`, without a login) and uses the
  one where a server answers; it looks again when that one is lost. Another port works if it is typed. Everything is at the top of the address: `http://SERVER:8099/api/session`. A server can also be in a folder
  of a web site: `https://SERVER/FOLDER` is typed, on the web's own port (443, or 80 for HTTP) unless another is given, and
  everything is under it (`https://SERVER/FOLDER/api/session`). The app asks for nothing outside it.
- JSON in UTF-8. A `POST` sends `Content-Type: application/json`, and its body may come in chunks
  (`Transfer-Encoding: chunked`, without a `Content-Length`): the app does so.
- An app ignores the fields it doesn't know. A field marked *optional* may be missing or `null`.
- Each request has an `Accept-Language` header, the languages of the person watching (`fr-FR, ar;q=0.9`): the sentences for
  people (errors) should be in the first one that the server has.
- A `ref` (a channel) and an `id` (a list) are any text the server likes. An app gives them back as they are, URL-encoded, and
  remembers them, for the last channel and the person's favourites: they should stay the same from one day to the next. It doesn't look inside: where a channel comes from is the
  server's business, which says what to show and what to open.

## The smallest server

`GET api/session`, `api/watch/qualities`, `api/watch/lists`, `api/watch/channels` and `/stream`. No login, `"capabilities": []`.

## Who asks

### `GET api/session`

Always answered, without a login. It is also how the app recognises a server: `login_needed` must be there.

```json
{"logged_in": false, "login_needed": false, "id": "0f8c1d5e7a2b4936c1e0d7f45a9b3c28", "api_version": 2, "api_version_min": 2, "capabilities": ["epg", "logos"]}
```

- `login_needed`: this client must log in first.
- `user`: the name of who is logged in, for a user who only watches (below).
- `id` (*optional*): a number of the server's own, any text without a space: the same at each of its addresses and from one start to the next, and no other
  server's. The app shows the addresses that give the same one as one server, and uses the home network's when it answers and has a login (or asks for none). Without it (or `null`),
  each address is a server of its own. Anyone can read it and give it as theirs, so it proves nothing: the app keeps a login for each address, and never sends it to
  another one. It should be random, and say nothing of the server. A server that can't keep one gives none.
- `api_version`: the version of this protocol that the server speaks. It goes up when what is described here changes in a way that an
  app or a server must know. Version 2 put the lists, channels, programmes and qualities under `api/watch/`. BoxDeck 1.6.0 speaks
  version 1, and 1.3.2 and older don't give any: the app says that they must be updated.
- `api_version_min` (optional): the oldest version an app may be made for to use this server. Without it, the same as `api_version`.
- `capabilities`: what the server has beyond the smallest one. Anything new is a word more here, not a new version. This
  answer is open to anyone: it shouldn't name the server's software or its version.

| Capability | What it adds |
|---|---|
| `epg` | `now` and `next` in `api/watch/channels`, and `GET api/watch/epg` |
| `iptv` | Channels that come from the web |
| `log` | `GET api/watch/log` (not listed for a user who only watches) |
| `logos` | `logo` in `api/watch/channels` |
| `transcoding` | Qualities other than `raw` |
| `users` | `POST api/login` with a `username` |

The app asks this first. It has two numbers of its own: the version it was made for, and the oldest it accepts from a server. If its
version is below `api_version_min`, it says that the app must be updated; if `api_version` is below the oldest it accepts, that the server must
be. Either way it asks nothing more. So the newer of the two decides, since it is the one that knows the other. (The app's versions 1.0.0
and 1.0.1 want exactly `api_version` 1. `api/session` stays where it is, so that they can say it.)

What isn't in `capabilities` isn't asked for, nor shown.

### `POST api/login`

`{"password": "..."}` opens everything; `{"username": "kids", "password": "..."}` is a user who only watches, and is shown
what the server chose for them. The answer sets a cookie, or several, of any name: the app
sends back what it was given with each request afterwards.

- For a user, the answer must name them: `{"logged_in": true, "user": "kids"}`. Without that, the app logs out again: the server took
  the password for everything.
- 403: wrong password, or a login that isn't accepted from where the client is (the sentence says which). 429: too many tries.

The app keeps the cookie for later starts, never the password, and doesn't read how long it lasts: the server decides. A user's should
last as long as it is used, so that nobody has to type a password again. It sends a password over plain HTTP only inside the home network.
A user's request whose login has ended gets 401, even from where no password is asked.

### `POST api/logout`

`{}`: ends this login.

## What there is to watch

### `GET api/watch/lists`

The channel lists, in the order to show them.

```json
{"lists": [{"id": "news", "name": "News", "channels": 12, "icon": "satellite", "numbers": [1, 12]}]}
```

- `channels`: how many can be watched.
- `icon` (*optional*): `satellite`, `cable`, `antenna` (terrestrial), `web`, or `radio` (stations without a picture, wherever they
  come from). An app draws it in its own way, and a plain television for a name it doesn't know, or none.
- `numbers` (*optional*): the first and the last `number` of its channels, if a number names one channel only, whatever the list.
  Somebody who types a number that isn't in the list shown gets the list that has it. `null` or none: only the list shown is looked at.

### `GET api/watch/channels?list=ID`

```json
{"items": [
  {"type": "section", "name": "France"},
  {"type": "channel", "ref": "abc", "name": "One", "available": true, "number": 1, "logo": "logos/one.png",
   "icon": "satellite", "badge": "19.2°E", "qualities": ["raw", "hd"], "stream": "stream?ref=abc", "kind": "ts",
   "now": {"begin": 1798300800, "duration": 1800, "title": "The news"}, "next": null}
]}
```

- `available`: `false` hides the channel, and nothing more is needed about it. It must be `true` for the others.
- `number` (*optional*): its number on the remote.
- `icon` (*optional*): as for a list.
- `badge` (*optional*): a word or two on where it comes from. Shown with the channel being watched, and in a list whose `icon` isn't the channel's.
- `qualities` (*optional*): what can be chosen for it, `raw` or an `id` of `api/watch/qualities`. None: nothing to choose.
- `stream`: what to open to watch it, see [Watching](#watching).
- `kind` (*optional*): what `stream` gives, `ts` (MPEG-TS), `hls` or `file` (anything else a player may open). `null` when only asking can tell.
- `logo` (*optional*): the address of its picture, a PNG: on this server, written as `stream` is, or a whole one (`https://...`). It is asked
  for without a login: apps fetch pictures apart. After a 404 it isn't asked for again.
- `now`, `next` (*optional*): `begin` in seconds since 1970 (UTC), `duration` in seconds.

The app asks again every 2 minutes, for what is on now.

### `GET api/watch/epg?ref=REF`

`{"now": {...}, "next": {...}}`, each as above or `null`. Asked once a minute for the channel being watched.

### `GET api/watch/qualities`

```json
{"qualities": [{"id": "hd", "label": "HD 720p"}], "original": true}
```

What `/stream` can convert to, the best first: the app starts with that one, until the person chooses. `original`: whether the broadcast may be asked for as it is, `raw`, which isn't in the
list. A server that converts nothing answers `{"qualities": [], "original": true}`.

## Watching

A channel's `stream` is an address on this server, **relative and without a slash at the start**, percent-encoded. It is
never the address of somebody else's server: that can hold a login, and the app fetches everything from this one.

- If the channel has `qualities`, the app adds the chosen one: `q=raw` or `q=hd`, after a `?` or a `&`.
- If its `kind` is `null`, the app asks first: `GET STREAM?kind=1` gives `{"kind": "hls"}`, `"ts"` or `"file"`. Then it opens
  `STREAM.m3u8`, `STREAM.ts` or `STREAM`: a player looks at how an address ends.

**What has an end** (a recording, a song) is told from a live channel by its `Content-Length`, or by the end of its playlist: the app then shows where it is, and keeps the
place when it is paused or its connection is cut. As `file`, give that length, and answer `Range: bytes=N-` with 206 and `Content-Range`
(or say `Accept-Ranges: bytes`): without that, nobody can go to another place in it. As `hls`, the playlist has all the pieces and ends
with `#EXT-X-ENDLIST`.

In an HLS playlist, each address must be relative too (`ID-1.ts`), and lead to this server.

### `GET stream?ref=REF&q=QUALITY`

A channel without an end, as MPEG-TS (`video/mp2t`). What follows holds for any other address given as `stream` too.

- **Answer only once there is a picture**, or with the error that tells why there is none. This is what lets the app say
  more than "it doesn't work". After 25 seconds the app gives up.
- **Closing the connection ends it**: free the tuner at once. The app changes channel by closing one stream and asking for the next.
- **The header `X-Viewer`** (optional for both sides) is for when you didn't see it close, as happens on a slow line: 32 hexadecimal digits,
  a dash and a count, as in `3f0c…9a-12`. The digits are made at random at each start of the app; the count rises with each channel opened. A request with a
  higher or the same count ends what the same digits opened before; one with a lower count was overtaken on its way: close it without opening
  anything. It comes with the request for a stream, its `kind=1` and a playlist, never with a playlist's pieces or another place of a file.
  Don't use the login, the account or the address in its place: there may be no login, and two televisions can have the same account or address.
  The number isn't kept by the app and identifies nobody: don't keep it either, beyond the streams it is for.
- A connection that brings nothing for 5 seconds is taken for dead, closed and asked for again. Send a few seconds at once
  at the start if you can: the picture comes sooner.
- If a stream that played ends, the app asks for it again, for as long as it takes.

An error is any code from 400, with **the reason as a sentence** in `text/plain` (UTF-8, 400 characters at most): "No picture: this
channel is encrypted". The app shows it as it is, since only the server knows. Without one, it shows the code. 401 is apart: the
app asks for the password.

## Errors

An `api/` call that fails answers `{"error": "What happened"}`, a sentence that can be shown, with the HTTP code:
400 bad request, 401 log in first, 403 refused, 409 busy, 415 not JSON, 429 too many tries, 500 the server's own mistake.

### `GET api/watch/log`

`{"box": ["..."], "steps": ["..."]}`: lines of text for the app's log, about the server and the last channels watched. No address or login in them.

## Trying a server

`python tools/testserver.py` starts one with channels that work, that fail in each of these ways, and IPTV.
[tools/testserver-iis](../tools/testserver-iis/README.md) is the same one in C#, to host in IIS.
`tests/test_protocol.py` checks the answers of the plugin and of both test servers against this page.
