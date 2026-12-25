# BoxDeck app

Watches the receiver's channels without a browser: the same as BoxDeck's Watch page, and it reconnects by itself.
In progress: Windows first, then Android and iOS. The receiver needs the BoxDeck plugin.

- `lib/relay.dart`: fetches the stream for the player, on this device only: one quality of an IPTV channel, why a
  channel fails, and an end to connections that went silent.
- `lib/watch.dart`: what is watched, and keeping it playing. No screens.
- `lib/players/`: the video libraries behind one small interface: fvp (used) and media_kit (`--player=media_kit`).
- `lib/ui/`: the screens.

A click on a channel plays it; a second click shows it in full screen (Esc comes back).

    flutter test
    flutter run -d windows

To find out why a channel is slow or stops, press the log button beside the app's name, then "Copy log":
each step of the stream, the player library's own messages, the receiver's half, and the end of the last run if it crashed
(kept in `log.txt`, in the app's data folder). To try things: `--receiver=ADDRESS` (for this start only) and `--muted`.
