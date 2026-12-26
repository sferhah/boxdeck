using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;

namespace BoxDeck.TestServer;

/// <summary>Who is logged in, kept in memory: a restart asks for the passwords again.</summary>
sealed class Logins
{
    const int Most = 1000;
    readonly Dictionary<string, (string User, DateTime Used)> _known = []; // by token; user: "" for everything

    public string Add(string user)
    {
        var token = (user == "" ? "all-" : "user-") + Convert.ToHexString(RandomNumberGenerator.GetBytes(32));
        lock (_known)
        {
            if (_known.Count >= Most)
                _known.Remove(_known.MinBy(k => k.Value.Used).Key);
            _known[token] = (user, DateTime.UtcNow);
        }
        return token;
    }

    public string? UserOf(string token)
    {
        lock (_known)
        {
            if (!_known.TryGetValue(token, out var login))
                return null;
            _known[token] = (login.User, DateTime.UtcNow);
            return login.User;
        }
    }

    public void Remove(string token)
    {
        lock (_known)
            _known.Remove(token);
    }

    public static bool Same(string given, string right) =>
        CryptographicOperations.FixedTimeEquals(SHA256.HashData(Encoding.UTF8.GetBytes(given)), SHA256.HashData(Encoding.UTF8.GetBytes(right)));
}

/// <summary>What one visitor may do: this server is open to the internet.</summary>
sealed class Limits(int tries, int streams, int streamsEach)
{
    static readonly TimeSpan Forgotten = TimeSpan.FromMinutes(15);
    readonly Dictionary<string, (int Count, DateTime Since)> _wrong = [];
    readonly Dictionary<string, int> _watching = [];

    /// <summary>An address; for IPv6 its network, since one visitor has all of its addresses.</summary>
    public static string Visitor(IPAddress? address)
    {
        if (address is null)
            return "";
        if (address.IsIPv4MappedToIPv6)
            address = address.MapToIPv4();
        return address.AddressFamily == AddressFamily.InterNetworkV6 ? Convert.ToHexString(address.GetAddressBytes(), 0, 8) : address.ToString();
    }

    /// <summary>Counts a try before its password is looked at, so that many at once can't pass together.</summary>
    public bool MayTry(string visitor)
    {
        lock (_wrong)
        {
            var now = DateTime.UtcNow;
            if (_wrong.Count > 1000)
                foreach (var old in _wrong.Where(w => now - w.Value.Since > Forgotten).Select(w => w.Key).ToList())
                    _wrong.Remove(old);
            var (count, since) = _wrong.TryGetValue(visitor, out var w) && now - w.Since <= Forgotten ? w : (0, now);
            if (count >= tries)
                return false;
            _wrong[visitor] = (count + 1, since);
            return true;
        }
    }

    public void WasRight(string visitor)
    {
        lock (_wrong)
            _wrong.Remove(visitor);
    }

    public bool Starts(string visitor)
    {
        lock (_watching)
        {
            var his = _watching.GetValueOrDefault(visitor);
            if (his >= streamsEach || _watching.Values.Sum() >= streams)
                return false;
            _watching[visitor] = his + 1;
            return true;
        }
    }

    public void Stops(string visitor)
    {
        lock (_watching)
            if (--_watching[visitor] == 0)
                _watching.Remove(visitor);
    }
}
