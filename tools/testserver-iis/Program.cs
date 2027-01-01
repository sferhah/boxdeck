// tools/testserver.py in C#, to host in IIS: a server for BoxDeck TV without a receiver (docs/PROTOCOL.md), with
// made-up channels. See README.md here.
using System.Diagnostics;
using System.Net;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using BoxDeck.TestServer;
using Microsoft.AspNetCore.HttpOverrides;

var builder = WebApplication.CreateBuilder(args);
builder.WebHost.ConfigureKestrel(k => k.AddServerHeader = false);
builder.Services.AddSingleton<Server>();
var proxy = builder.Configuration["TestServer:Proxy"];
var app = builder.Build();
if (!string.IsNullOrEmpty(proxy))
{
    // Only that machine is believed when it says who the visitor is
    var forwarded = new ForwardedHeadersOptions { ForwardedHeaders = ForwardedHeaders.XForwardedFor | ForwardedHeaders.XForwardedProto };
    forwarded.KnownProxies.Clear();
    forwarded.KnownIPNetworks.Clear();
    forwarded.KnownProxies.Add(IPAddress.Parse(proxy));
    app.UseForwardedHeaders(forwarded);
}
app.Run(app.Services.GetRequiredService<Server>().Answer);
app.Run();

/// <summary>Does: "play", or "end" or "silence" after 10 s; or the HTTP error it answers.</summary>
sealed record Channel(int Number, string Ref, string Name, string Does = "play", int? Sat = null)
{
    /// <summary>What an app shows of it, and where it opens it.</summary>
    public void Show(JsonObject item, IEnumerable<string> qualities)
    {
        var web = Ref.StartsWith("iptv:");
        var known = !Ref.StartsWith("iptv:hls"); // a server that knows what it sends says so
        var file = Ref.StartsWith("iptv:file");
        item["icon"] = web ? "web" : "satellite";
        item["badge"] = web ? "IPTV" : Sat is not int sat ? null : FormattableString.Invariant($"{(sat <= 1800 ? sat : 3600 - sat) / 10.0:0.0}°{(sat <= 1800 ? "E" : "W")}");
        item["qualities"] = new JsonArray([.. (web ? [] : qualities).Select(q => JsonValue.Create(q))]);
        item["stream"] = web ? $"iptv/{Ref[5..]}{(known && !file ? ".ts" : "")}" : "stream?ref=" + Uri.EscapeDataString(Ref);
        item["kind"] = file ? "file" : known ? "ts" : null;
    }
}

sealed record ChannelList(string Id, string Name, Channel[] Channels);

sealed class Refused(int code, string why) : Exception(why)
{
    public int Code => code;
}

sealed partial class Server
{
    const int ApiVersion = 2, ApiVersionMin = 2; // the second: the oldest an app may be made for
    const int Ahead = 3; // seconds of stream sent at once, then as time passes
    const int Piece = 2; // seconds in a piece of an HLS stream
    const int Lasts = 60; // seconds of what has an end
    const int Rate = 8000; // of its sound, a byte each
    const int MostBody = 1 << 16;
    const string Cookie = "testserver_login"; // any name: the app sends back what it was given
    static readonly string[] Capabilities = ["epg", "iptv", "log", "logos", "transcoding", "users"];
    static readonly (string Id, string Label)[] Qualities = [("hd", "HD 720p"), ("low", "Low 360p")]; // the picture is the same
    static readonly JsonSerializerOptions Written = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    static readonly ChannelList[] Lists =
    [
        new("works", "Channels that work",
        [
            new(1, "one", "Test One", Sat: 192),
            new(2, "a ref/with & every? kind=of #sign:é", "Test Two", Sat: 3530),
            new(3, "three", "Test Three"),
        ]),
        new("fails", "Channels that fail",
        [
            new(11, "ends", "Ends after 10 s", "end"),
            new(12, "silent", "Goes silent after 10 s", "silence"),
            new(13, "busy", "Busy (409)", "409"),
            new(14, "elsewhere", "Never zap (423)", "423"),
            new(15, "nosignal", "No signal (502)", "502"),
            new(16, "encrypted", "Encrypted (504)", "504"),
        ]),
        new("iptv", "IPTV",
        [
            new(21, "iptv:hls1", "HLS"),
            new(22, "iptv:ts1", "MPEG-TS"),
            new(23, "iptv:hlsend", "HLS with an end"),
            new(24, "iptv:file1", "A sound with an end"),
        ]),
    ];
    static readonly Dictionary<string, Channel> Channels = Lists.SelectMany(l => l.Channels).ToDictionary(c => c.Ref);

    static readonly Lazy<byte[]> Tone = new(Sound);

    readonly string _password;
    readonly string? _id;
    readonly Dictionary<string, string> _users;
    readonly string[] _can;
    readonly Logins _logins = new();
    readonly Limits _limits;
    readonly Queue<string> _log = new();
    readonly Dictionary<string, Viewing> _viewers = []; // by an app's own number
    readonly CancellationToken _closing;

    public Server(IConfiguration configuration, IHostApplicationLifetime lifetime)
    {
        var settings = configuration.GetSection("TestServer");
        _password = settings["Password"] ?? "";
        _id = settings["Id"];
        _users = settings.GetSection("Users").GetChildren().ToDictionary(u => u.Key, u => u.Value ?? "");
        var without = (settings["Without"] ?? "").Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
        if (without.Except(Capabilities).Any())
            throw new InvalidOperationException("TestServer:Without takes " + string.Join(",", Capabilities));
        _can = [.. Capabilities.Except(without)];
        _limits = new(settings.GetValue("Tries", 10), settings.GetValue("Streams", 30), settings.GetValue("StreamsEach", 6));
        _closing = lifetime.ApplicationStopping;
    }

    /// <summary>Users alone are enough for a login to be asked for; then nobody is given everything.</summary>
    bool LoginNeeded => _password != "" || _users.Count > 0;

    public async Task Answer(HttpContext context)
    {
        var path = (context.Request.Path.Value ?? "").Trim('/');
        context.Response.Headers.CacheControl = "no-store";
        try
        {
            await Route(context, path);
        }
        catch (Refused e) when (!context.Response.HasStarted)
        {
            if (path.StartsWith("api/") || context.Request.Query.ContainsKey("kind"))
            {
                var body = new JsonObject { ["error"] = e.Message };
                if (e.Code == 401)
                    body["login"] = true;
                await Json(context, body, e.Code);
            }
            else
                await Text(context, e.Message, e.Code);
        }
        catch (Exception e) when (e is OperationCanceledException or IOException)
        {
            // the app left
        }
        Note($"{context.Request.Method} /{path} {context.Response.StatusCode}");
    }

    async Task Route(HttpContext context, string path)
    {
        var body = new JsonObject();
        if (HttpMethods.IsPost(context.Request.Method))
            body = await Body(context.Request);
        else if (!HttpMethods.IsGet(context.Request.Method))
            throw new Refused(405, "Only GET and POST");
        if (path.StartsWith("api/"))
            await Api(context, path[4..], body);
        else if (path.StartsWith("logo/") && _can.Contains("logos"))
        {
            var channel = Channels.Values.FirstOrDefault(c => $"{c.Number}" == path[5..].Split('.')[0]) ?? throw new Refused(404, "No such logo");
            await Send(context, "image/png", Picture.Logo(channel.Number));
        }
        else if (path is "" or "watch")
            await Text(context, "BoxDeck's test server: open this address in BoxDeck TV.");
        else
        {
            if (Who(context).User is null)
                throw new Refused(401, "Log in first");
            await OneStream(context, path);
        }
    }

    sealed record Viewing(long Count, HttpContext Context)
    {
        public bool Open { get; set; } = true;
        public DateTime Since { get; } = DateTime.UtcNow;
        public TaskCompletionSource Ended { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
    }

    [GeneratedRegex("^([0-9a-f]{32})-([0-9]{1,9})\\z")]
    private static partial Regex ViewerForm();

    /// <summary>An app watches one thing at a time: what it opened before is ended, and what comes after a newer request isn't wanted.</summary>
    async Task OneStream(HttpContext context, string path)
    {
        var said = ViewerForm().Match(context.Request.Headers["X-Viewer"].ToString());
        if (!said.Success)
        {
            await Watch(context, path);
            return;
        }
        var viewer = said.Groups[1].Value;
        var mine = new Viewing(long.Parse(said.Groups[2].Value), context);
        Viewing? before;
        lock (_viewers)
        {
            if (_viewers.TryGetValue(viewer, out before) && mine.Count < before.Count)
            {
                context.Abort();
                return;
            }
            _viewers[viewer] = mine;
            if (_viewers.Count > 100)
                _viewers.Remove(_viewers.MinBy(v => v.Value.Since).Key);
            if (before is { Open: true })
                before.Context.Abort(); // in the lock: once it has ended, its context may serve somebody else
        }
        try
        {
            if (before is not null)
                await Task.WhenAny(before.Ended.Task, Task.Delay(2000)); // its place is free then
            await Watch(context, path);
        }
        finally
        {
            lock (_viewers)
                mine.Open = false;
            mine.Ended.SetResult();
        }
    }

    void Note(string line)
    {
        lock (_log)
        {
            _log.Enqueue($"{DateTime.Now:HH:mm:ss} {(line.Length > 200 ? line[..200] : line)}");
            if (_log.Count > 200)
                _log.Dequeue();
        }
    }

    static async Task Send(HttpContext context, string kind, byte[] body, int code = 200)
    {
        context.Response.StatusCode = code;
        context.Response.ContentType = kind;
        context.Response.ContentLength = body.Length;
        await context.Response.Body.WriteAsync(body, context.RequestAborted);
    }

    static Task Text(HttpContext context, string text, int code = 200) => Send(context, "text/plain; charset=utf-8", Encoding.UTF8.GetBytes(text), code);

    static Task Json(HttpContext context, JsonObject body, int code = 200) =>
        Send(context, "application/json; charset=utf-8", Encoding.UTF8.GetBytes(body.ToJsonString(Written)), code);

    /// <summary>The app sends its JSON in chunks, without saying its length first.</summary>
    static async Task<JsonObject> Body(HttpRequest request)
    {
        if (request.ContentType?.Split(';')[0].Trim().ToLowerInvariant() != "application/json")
            throw new Refused(415, "Send JSON (Content-Type: application/json)");
        using var data = new MemoryStream();
        var buffer = new byte[4096];
        for (int read; (read = await request.Body.ReadAsync(buffer, request.HttpContext.RequestAborted)) > 0;)
        {
            data.Write(buffer, 0, read);
            if (data.Length > MostBody)
                throw new Refused(413, "Too much");
        }
        try
        {
            return data.Length == 0 ? [] : JsonNode.Parse(data.ToArray()) as JsonObject ?? throw new Refused(400, "Body must be a JSON object");
        }
        catch (JsonException)
        {
            throw new Refused(400, "Body must be a JSON object");
        }
    }

    static string TextOf(JsonObject body, string key) => body.TryGetPropertyValue(key, out var v) && v is JsonValue value && value.TryGetValue(out string? text) ? text : "";

    /// <summary>User: who is logged in, "" for everything, null for nobody. Without a password everybody is let in, but a
    /// user's app stays that user's.</summary>
    (string? User, string Token) Who(HttpContext context)
    {
        var token = context.Request.Cookies[Cookie] ?? "";
        if (_logins.UserOf(token) is string user)
            return (user, token);
        return (LoginNeeded || token.StartsWith("user-") ? null : "", "");
    }

    async Task Login(HttpContext context, JsonObject body)
    {
        var visitor = Limits.Visitor(context.Connection.RemoteIpAddress);
        if (!_limits.MayTry(visitor))
            throw new Refused(429, "Too many tries: wait 15 minutes");
        var name = TextOf(body, "username");
        var right = name == "" ? _password : _can.Contains("users") ? _users.GetValueOrDefault(name, "") : "";
        if (!Logins.Same(TextOf(body, "password"), right) || right == "")
            throw new Refused(403, name == "" ? "Wrong password" : "Wrong username or password");
        _limits.WasRight(visitor);
        context.Response.Cookies.Append(Cookie, _logins.Add(name), new CookieOptions
        {
            MaxAge = TimeSpan.FromDays(365), HttpOnly = true, SameSite = SameSiteMode.Strict, Secure = context.Request.IsHttps,
            Path = context.Request.PathBase.HasValue ? context.Request.PathBase.Value : "/", // the site's other applications don't get it
        });
        var answer = new JsonObject { ["logged_in"] = true };
        if (name != "")
            answer["user"] = name;
        await Json(context, answer);
    }

    static JsonObject Programme(Channel channel, int after = 0)
    {
        var begin = (DateTimeOffset.UtcNow.ToUnixTimeSeconds() / 1800 + after) * 1800;
        return new() { ["begin"] = begin, ["duration"] = 1800, ["title"] = $"{channel.Name}, the programme of {DateTimeOffset.FromUnixTimeSeconds(begin).LocalDateTime:HH:mm}" };
    }

    async Task Api(HttpContext context, string path, JsonObject body)
    {
        var (user, token) = Who(context);
        var call = $"{context.Request.Method} {path}";
        if (call == "GET session")
        {
            var viewer = (context.Request.Cookies[Cookie] ?? "").StartsWith("user-");
            var session = new JsonObject
            {
                ["logged_in"] = token != "", ["login_needed"] = LoginNeeded || viewer, ["id"] = _id, ["api_version"] = ApiVersion, ["api_version_min"] = ApiVersionMin,
                ["capabilities"] = new JsonArray([.. _can.Where(c => c != "log" || !viewer).Select(c => JsonValue.Create(c))]),
            };
            if (viewer)
                session["user"] = user;
            await Json(context, session);
            return;
        }
        if (call == "POST login")
        {
            await Login(context, body);
            return;
        }
        if (user is null)
            throw new Refused(401, "Log in first");
        if (call == "POST logout")
        {
            _logins.Remove(token);
            await Json(context, new() { ["logged_in"] = false });
            return;
        }
        // A user is shown the first list only
        var lists = Lists.Where(l => (l.Id != "iptv" || _can.Contains("iptv")) && (user == "" || l.Id == "works"));
        var qualities = _can.Contains("transcoding") ? Qualities : [];
        var asked = context.Request.Query["ref"].ToString();
        var answer = new JsonObject();
        switch (call)
        {
            case "GET watch/lists":
                answer["lists"] = new JsonArray([.. lists.Select(l => new JsonObject
                {
                    ["id"] = l.Id, ["name"] = l.Name, ["channels"] = l.Channels.Length, ["icon"] = l.Id == "iptv" ? "web" : "satellite",
                    ["numbers"] = new JsonArray(l.Channels[0].Number, l.Channels[^1].Number),
                })]);
                break;
            case "GET watch/channels":
                var list = lists.FirstOrDefault(l => l.Id == context.Request.Query["list"]) ?? throw new Refused(400, "Unknown list");
                var items = new JsonArray(new JsonObject { ["type"] = "section", ["name"] = list.Name });
                foreach (var c in list.Channels)
                {
                    var item = new JsonObject
                    {
                        ["type"] = "channel", ["ref"] = c.Ref, ["name"] = c.Name, ["available"] = true, ["number"] = c.Number,
                        ["logo"] = _can.Contains("logos") ? $"logo/{c.Number}.png" : null,
                    };
                    c.Show(item, qualities.Select(q => q.Id).Prepend("raw"));
                    if (_can.Contains("epg"))
                        (item["now"], item["next"]) = (Programme(c), Programme(c, 1));
                    items.Add((JsonNode)item);
                }
                answer["items"] = items;
                break;
            case "GET watch/epg" when _can.Contains("epg"):
                var channel = Channels.GetValueOrDefault(asked);
                answer["now"] = channel is null ? null : Programme(channel);
                answer["next"] = channel is null ? null : Programme(channel, 1);
                break;
            case "GET watch/qualities":
                answer["qualities"] = new JsonArray([.. qualities.Select(q => new JsonObject { ["id"] = q.Id, ["label"] = q.Label })]);
                answer["original"] = true;
                break;
            case "GET watch/log" when _can.Contains("log"):
                if (user != "")
                    throw new Refused(401, "Log in first");
                answer["box"] = new JsonArray("BoxDeck's test server");
                lock (_log)
                    answer["steps"] = new JsonArray([.. _log.Select(s => JsonValue.Create(s))]);
                break;
            default:
                throw new Refused(400, "No such endpoint");
        }
        await Json(context, answer);
    }

    /// <summary>A WAV file: a tone that gets lower every 10 seconds, so one hears where one is.</summary>
    static byte[] Sound()
    {
        using var file = new MemoryStream();
        using var to = new BinaryWriter(file);
        const int size = Lasts * Rate;
        to.Write("RIFF"u8);
        to.Write(36 + size);
        to.Write("WAVEfmt "u8);
        to.Write(16);
        to.Write((short)1);
        to.Write((short)1);
        to.Write(Rate);
        to.Write(Rate);
        to.Write((short)1);
        to.Write((short)8);
        to.Write("data"u8);
        to.Write(size);
        for (var i = 0; i < size; i++)
        {
            var period = 16 + 4 * (i / Rate / 10);
            to.Write((byte)(108 + Math.Abs(i % period * 2 - period) * 40 / period));
        }
        return file.ToArray();
    }

    async Task Watch(HttpContext context, string path)
    {
        Channel? channel;
        if (path == "stream")
        {
            channel = Channels.GetValueOrDefault(context.Request.Query["ref"].ToString());
            if (channel is null || channel.Ref.StartsWith("iptv:"))
                throw new Refused(400, "No such channel");
            if (int.TryParse(channel.Does, out var code))
            {
                await Task.Delay(1000, context.RequestAborted); // a receiver takes a moment to find out
                throw new Refused(code, channel.Name);
            }
            await Stream(context, channel);
            return;
        }
        var name = path.StartsWith("iptv/") && _can.Contains("iptv") ? path[5..].Split('.')[0].Split('-', 2) : [""];
        channel = Channels.GetValueOrDefault("iptv:" + name[0]) ?? throw new Refused(404, "No such stream");
        var hls = name[0].StartsWith("hls");
        var file = name[0].StartsWith("file");
        if (context.Request.Query.ContainsKey("kind"))
        {
            await Json(context, new() { ["kind"] = hls ? "hls" : file ? "file" : "ts" });
            return;
        }
        if (file)
        {
            await Results.Bytes(Tone.Value, "audio/wav", enableRangeProcessing: true).ExecuteAsync(context);
            return;
        }
        if (!hls)
        {
            await Stream(context, channel);
            return;
        }
        if (name[0] == "hlsend")
        {
            if (name.Length > 1)
            {
                if (!int.TryParse(name[1], out var p) || p < 0 || p >= Lasts / Piece)
                    throw new Refused(404, "No such piece");
                await Send(context, "video/mp2t", [.. Enumerable.Range(0, Piece).SelectMany(i => Picture.SecondOf(channel.Number, p * Piece + i))]);
                return;
            }
            var whole = new StringBuilder($"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:{Piece}\n#EXT-X-PLAYLIST-TYPE:VOD\n");
            for (var p = 0; p < Lasts / Piece; p++)
                whole.Append($"#EXTINF:{Piece},\n{name[0]}-{p}.ts\n");
            await Send(context, "application/vnd.apple.mpegurl", Encoding.UTF8.GetBytes(whole.Append("#EXT-X-ENDLIST\n").ToString()));
            return;
        }
        var now = DateTimeOffset.UtcNow.ToUnixTimeSeconds() / Piece;
        if (name.Length > 1)
        {
            if (!long.TryParse(name[1], out var n) || n < now - 60 || n > now + 60)
                throw new Refused(404, "No such piece");
            await Send(context, "video/mp2t", [.. Enumerable.Range(0, Piece).SelectMany(i => Picture.SecondOf(channel.Number, n * Piece + i))]);
            return;
        }
        var text = new StringBuilder($"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:{Piece}\n#EXT-X-MEDIA-SEQUENCE:{now - 5}\n");
        for (var n = now - 5; n < now; n++)
            text.Append($"#EXTINF:{Piece},\n{name[0]}-{n}.ts\n"); // beside this address, never an address of its own
        await Send(context, "application/vnd.apple.mpegurl", Encoding.UTF8.GetBytes(text.ToString()));
    }

    async Task Stream(HttpContext context, Channel channel)
    {
        var visitor = Limits.Visitor(context.Connection.RemoteIpAddress);
        if (!_limits.Starts(visitor))
            throw new Refused(503, "Too many streams at once on this test server: try again later");
        try
        {
            using var over = CancellationTokenSource.CreateLinkedTokenSource(context.RequestAborted, _closing);
            context.Response.ContentType = "video/mp2t";
            var clock = Stopwatch.StartNew();
            var first = DateTimeOffset.UtcNow.ToUnixTimeSeconds() - Ahead;
            for (var sent = 0; ; sent++)
            {
                var wait = TimeSpan.FromSeconds(sent - Ahead) - clock.Elapsed;
                if (wait > TimeSpan.Zero)
                    await Task.Delay(wait, over.Token);
                if (channel.Does != "play" && sent >= 10 + Ahead)
                {
                    if (channel.Does == "silence")
                        await Task.Delay(30000, over.Token);
                    return;
                }
                await context.Response.Body.WriteAsync(Picture.SecondOf(channel.Number, first + sent), over.Token);
                await context.Response.Body.FlushAsync(over.Token);
            }
        }
        finally
        {
            _limits.Stops(visitor);
        }
    }
}
