using System.Buffers.Binary;
using System.IO.Compression;
using System.Text;

namespace BoxDeck.TestServer;

/// <summary>What the channels show, drawn here: H.264 whose blocks are given as they are, in MPEG-TS. The same bytes as
/// tools/testserver.py for the same channel and second (tests/test_protocol.py compares them).</summary>
static class Picture
{
    const int Width = 20, Height = 15, Fps = 25; // in blocks of 16 pixels: 320x240
    const int Pmt = 0x100, Video = 0x101;

    static readonly int[][] Font = // 3 bits a line
    [
        [7, 5, 5, 5, 7], [2, 6, 2, 2, 7], [7, 1, 7, 4, 7], [7, 1, 7, 1, 7], [5, 5, 7, 1, 1],
        [7, 4, 7, 1, 7], [7, 4, 7, 5, 7], [7, 1, 1, 1, 1], [7, 5, 7, 5, 7], [7, 5, 7, 1, 7],
    ];

    static readonly byte[] NewPicture = [0, 0, 0, 1, 0x09, 0xF0];

    static readonly byte[] Setup =
    [
        .. Nal(0x67, [66, 0xC0, 30, .. Bytes(Ue(0) + Ue(4) + Ue(2) + Ue(1) + "0" + Ue(Width - 1) + Ue(Height - 1) + "11001")]),
        .. Nal(0x68, Bytes(Ue(0) + Ue(0) + "00" + Ue(0) + Ue(0) + Ue(0) + "000" + Ue(0) + Ue(0) + Ue(0) + "1001")),
    ];

    /// <summary>Each second has as many packets, so their count is known without the ones before.</summary>
    static readonly int PerSecond = Made(1, 0, 0).Count;

    /// <summary>H.264's way to write a number.</summary>
    static string Ue(int n)
    {
        var bits = Convert.ToString(n + 1, 2);
        return new string('0', bits.Length - 1) + bits;
    }

    static byte[] Bytes(string bits)
    {
        var whole = bits.PadRight((bits.Length + 7) / 8 * 8, '0');
        return [.. Enumerable.Range(0, whole.Length / 8).Select(i => Convert.ToByte(whole.Substring(i * 8, 8), 2))];
    }

    /// <summary>A unit of the stream; no "start of unit" may appear inside by chance.</summary>
    static byte[] Nal(byte first, byte[] body)
    {
        List<byte> made = [0, 0, 0, 1, first];
        var checkedPart = body.Length < 1000 ? body.Length : 16; // the blocks further on hold no two zeros in a row
        var zeros = 0;
        foreach (var b in body.AsSpan(0, checkedPart))
        {
            if (zeros >= 2 && b <= 3)
            {
                made.Add(3);
                zeros = 0;
            }
            made.Add(b);
            zeros = b == 0 ? zeros + 1 : 0;
        }
        made.AddRange(body.AsSpan(checkedPart));
        return [.. made];
    }

    static byte[] Block(int y, int cb, int cr)
    {
        var block = new byte[384];
        block.AsSpan(0, 256).Fill((byte)y);
        block.AsSpan(256, 64).Fill((byte)cb);
        block.AsSpan(320, 64).Fill((byte)cr);
        return block;
    }

    /// <summary>A whole picture: the channel's number above, the seconds of the clock below.</summary>
    static byte[] Drawn(int number, long second)
    {
        byte[] back = Block(70, 60 + number * 47 % 140, 60 + number * 83 % 140), white = Block(235, 128, 128);
        var lit = new HashSet<(int, int)>();
        foreach (var (top, text) in new[] { (1, $"{number}"), (8, $"{second % 60:00}") })
        {
            var left = (Width - 4 * text.Length + 1) / 2;
            for (var i = 0; i < text.Length; i++)
                for (var row = 0; row < 5; row++)
                    for (var col = 0; col < 3; col++)
                        if ((Font[text[i] - '0'][row] & 4 >> col) != 0)
                            lit.Add((left + 4 * i + col, top + row));
        }
        using var body = new MemoryStream();
        body.Write(Bytes(Ue(0) + Ue(7) + Ue(0) + "00000000" + Ue(0) + "00" + Ue(0) + Ue(1) + Ue(25)));
        for (var i = 0; i < Width * Height; i++)
        {
            if (i > 0)
                body.Write([0x0D, 0]);
            body.Write(lit.Contains((i % Width, i / Width)) ? white : back);
        }
        body.WriteByte(0x80);
        return Nal(0x65, body.ToArray());
    }

    /// <summary>The picture before, once more.</summary>
    static byte[] Same(int frame) =>
        Nal(0x41, Bytes(Ue(0) + Ue(5) + Ue(0) + Convert.ToString(frame, 2).PadLeft(8, '0') + "000" + Ue(0) + Ue(1) + Ue(Width * Height) + "1"));

    static uint TableCrc(ReadOnlySpan<byte> data)
    {
        var crc = 0xFFFFFFFF;
        foreach (var b in data)
        {
            crc ^= (uint)b << 24;
            for (var i = 0; i < 8; i++)
                crc = crc << 1 ^ ((crc & 0x80000000) != 0 ? 0x04C11DB7u : 0);
        }
        return crc;
    }

    static byte[] BigEndian(uint n)
    {
        var bytes = new byte[4];
        BinaryPrimitives.WriteUInt32BigEndian(bytes, n);
        return bytes;
    }

    static byte[] Table(int pid, byte table, byte[] body, long count)
    {
        var length = 0xB000 | body.Length + 9;
        byte[] data = [table, (byte)(length >> 8), (byte)length, 0, 1, 0xC1, 0, 0, .. body];
        byte[] packet = [0x47, (byte)(0x40 | pid >> 8), (byte)pid, (byte)(0x10 | count % 16), 0, .. data, .. BigEndian(TableCrc(data))];
        var whole = new byte[188];
        whole.AsSpan().Fill(0xFF);
        packet.CopyTo(whole, 0);
        return whole;
    }

    /// <summary>One picture's packets, added to those before; clock: 90000 a second.</summary>
    static void AddPackets(List<byte[]> packets, byte[] data, long clock, long start)
    {
        for (var at = 0; at < data.Length;)
        {
            var first = at == 0;
            byte[] extra = first ? [0x10, .. BigEndian((uint)(clock >> 1)), (byte)((clock & 1) << 7 | 0x7E), 0] : [];
            var left = data.Length - at;
            var fill = 184 - (first ? extra.Length + 1 : 0) - left; // the last one is filled up
            byte[] field = first ? [(byte)extra.Length, .. extra] : [];
            if (fill > 0)
            {
                if (!first)
                {
                    fill--; // the length's own byte
                    extra = fill > 0 ? [0] : [];
                    fill -= extra.Length;
                }
                field = [(byte)(extra.Length + fill), .. extra, .. Enumerable.Repeat((byte)0xFF, fill)];
            }
            var take = Math.Min(184 - field.Length, left);
            packets.Add([0x47, (byte)((first ? 0x40 : 0) | Video >> 8), Video & 0xFF, (byte)((field.Length > 0 ? 0x30 : 0x10) | (int)((start + packets.Count) % 16)),
                .. field, .. data.AsSpan(at, take)]);
            at += take;
        }
    }

    static List<byte[]> Made(int number, long second, long start)
    {
        List<byte[]> packets = [];
        for (var i = 0; i < Fps; i++)
        {
            byte[] picture = [.. NewPicture, .. i == 0 ? [.. Setup, .. Drawn(number, second)] : Same(i)];
            var at = (second * Fps + i) * 90000 / Fps % (1L << 33);
            var shown = (at + 45000) % (1L << 33);
            byte[] stamp = [(byte)(0x21 | shown >> 29 & 0x0E), (byte)(shown >> 22), (byte)(shown >> 14 & 0xFE | 1), (byte)(shown >> 7), (byte)(shown << 1 & 0xFE | 1)];
            AddPackets(packets, [0, 0, 1, 0xE0, 0, 0, 0x80, 0x80, 5, .. stamp, .. picture], at, start);
        }
        return packets;
    }

    /// <summary>One second of a channel, always the same for the same second: they follow each other without a gap.</summary>
    public static byte[] SecondOf(int number, long second)
    {
        using var all = new MemoryStream();
        all.Write(Table(0, 0, [0, 1, 0xE0 | Pmt >> 8, Pmt & 0xFF], second));
        all.Write(Table(Pmt, 2, [0xE0 | Video >> 8, Video & 0xFF, 0xF0, 0, 0x1B, 0xE0 | Video >> 8, Video & 0xFF, 0xF0, 0], second));
        foreach (var packet in Made(number, second, second * PerSecond))
            all.Write(packet);
        return all.ToArray();
    }

    /// <summary>A PNG: a square of one colour.</summary>
    public static byte[] Logo(int number)
    {
        static byte[] Part(string kind, byte[] data)
        {
            byte[] named = [.. Encoding.ASCII.GetBytes(kind), .. data];
            var crc = 0xFFFFFFFF;
            foreach (var b in named)
            {
                crc ^= b;
                for (var i = 0; i < 8; i++)
                    crc = crc >> 1 ^ ((crc & 1) != 0 ? 0xEDB88320u : 0);
            }
            return [.. BigEndian((uint)data.Length), .. named, .. BigEndian(~crc)];
        }
        byte[] colour = [(byte)(80 + number * 47 % 170), (byte)(80 + number * 83 % 170), (byte)(80 + number * 29 % 170)];
        using var packed = new MemoryStream();
        using (var zlib = new ZLibStream(packed, CompressionLevel.Optimal, leaveOpen: true))
            for (var y = 0; y < 64; y++)
            {
                zlib.WriteByte(0);
                for (var x = 0; x < 64; x++)
                    zlib.Write(colour);
            }
        return [0x89, .. "PNG\r\n\x1a\n"u8, .. Part("IHDR", [0, 0, 0, 64, 0, 0, 0, 64, 8, 2, 0, 0, 0]), .. Part("IDAT", packed.ToArray()), .. Part("IEND", [])];
    }
}
