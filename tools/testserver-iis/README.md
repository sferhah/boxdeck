# The test server, for IIS

`tools/testserver.py` in C# (ASP.NET Core 11): a server for BoxDeck TV without a receiver, with made-up channels, that can
stay on the internet, for example for those who review the app for a store. Same answers and same pictures
([docs/PROTOCOL.md](../../docs/PROTOCOL.md)), which `tests/test_protocol.py` checks. What it has more:

- With users and no `Password`, a login is asked for, and nobody is given everything.
- Limits: wrong passwords, streams at once.

## Try it here

```
dotnet run --project tools/testserver-iis --urls http://127.0.0.1:8099
```

## In IIS

1. On the server, install the **.NET 11 Hosting Bundle** (IIS must be there first; otherwise repair the bundle afterwards).
2. Build it, and copy the folder `dist/testserver` to the server:

   ```
   dotnet publish tools/testserver-iis -c Release -o dist/testserver
   ```

3. Beside `TestServer.dll` there, write `appsettings.Production.json`. It is never part of what is published, so an update
   doesn't touch it:

   ```json
   {"TestServer": {"Users": {"review": "A PASSWORD OF ITS OWN"}}}
   ```

4. In IIS Manager, add a site of its own with that folder, or an **application** under a site that is there already (alias
   `boxdeck-test`, say: `https://SERVER/boxdeck-test` is then the address to type in the app). It needs an **HTTPS** binding
   and a certificate that browsers trust: the app sends no password over plain HTTP outside the home network. A site of its
   own on port 443 is typed with its port, `https://SERVER:443`.
5. Its application pool: *.NET CLR version* "No Managed Code", *Start Mode* "AlwaysRunning", *Idle Time-out* 0, *Regular Time
   Interval* (recycling) 0, *Maximum Worker Processes* 1. The logins are kept in memory: each restart asks for the password again.

To update it: stop the pool, copy the files, start the pool.

## Settings

In `TestServer`, in `appsettings.Production.json`:

| Setting | |
|---|---|
| `Users` | `{"name": "password"}`: they are shown the first list only, the channels that work |
| `Password` | Opens everything, the channels that fail too |
| `Id` | Its number, the same at each of its addresses ([docs/PROTOCOL.md](../../docs/PROTOCOL.md)). None: each address is a server of its own |
| `Without` | What it can't do, such as `"epg,transcoding"` |
| `Tries` | Passwords a visitor may try in 15 minutes (10); a right one starts the count again |
| `Streams`, `StreamsEach` | Streams at once, for all (30) and for one visitor (6) |
| `Proxy` | The IP address of the reverse proxy in front of it, if there is one. Without it, all visitors look like one, and share its limits |

Neither `Users` nor `Password`: everything is open to anyone.
