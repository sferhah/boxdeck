"""qr.py: the QR encoder shown on the TV screen. The fingerprints are of matrices that matched the
`qrcode` package bit for bit (all 8 masks, versions 1-10), and that OpenCV decoded, when qr.py
was written."""
import hashlib
import os
import struct
import sys
import unittest
import zlib

import boxstubs  # noqa: F401  (puts plugin/ on sys.path)
from BoxDeck import qr


def fingerprint(m):
    return hashlib.sha1("".join("1" if d else "0" for row in m for d in row).encode()).hexdigest()


class Encode(unittest.TestCase):

    def test_matches_the_reference_encoder(self):
        for text, mask, sha in (("http://192.168.52.184/tunersetup/", 3, "8d737bac7dd78c7adaa36947ede349fc7c32eed6"),
                                ("A", 0, "f53efe8c20ad02cc98d7b5d5a0f65c5ac4df0203"),
                                ("x" * 122, 5, "1873485331b6f82a3c7877d573704d7dc85c1518"),     # version 7: version info
                                ("y" * 181, 6, "5f9c752f93c49a5df4622a7125b6c73c51018825")):   # version 10: 16-bit length
            with self.subTest(length=len(text), mask=mask):
                self.assertEqual(fingerprint(qr.encode(text, mask)), sha)

    def test_smallest_version_that_fits(self):
        # level M byte capacities from the standard
        self.assertEqual([qr.capacity(v) for v in (1, 2, 3, 7, 10)], [14, 26, 42, 122, 213])
        self.assertEqual(len(qr.encode("x" * 14)), 21)
        self.assertEqual(len(qr.encode("x" * 15)), 25)
        self.assertEqual(len(qr.encode("http://192.168.52.184/tunersetup/")), 29)  # version 3

    def test_too_long(self):
        with self.assertRaisesRegex(ValueError, "214 bytes, 213 at most"):
            qr.encode("x" * 214)

    def test_text_is_utf8(self):
        self.assertEqual(qr.encode("é", 2), qr.encode("é".encode("utf-8"), 2))

    def test_picks_the_mask_with_the_lowest_penalty(self):
        url = "http://192.168.52.184/tunersetup/"
        scores = [qr.penalty(qr.encode(url, m)) for m in range(8)]
        self.assertEqual(qr.encode(url), qr.encode(url, scores.index(min(scores))))

    def test_finder_patterns_in_three_corners(self):
        m = qr.encode("A")
        n = len(m)
        for x0, y0 in ((0, 0), (n - 7, 0), (0, n - 7)):
            ring = [m[y0][x0 + i] for i in range(7)] + [m[y0 + 6][x0 + i] for i in range(7)]
            self.assertTrue(all(ring))
            self.assertTrue(m[y0 + 3][x0 + 3])  # the centre
            self.assertFalse(m[y0 + 1][x0 + 1])  # the light ring


class PrivacyCode(unittest.TestCase):

    def test_the_apps_code_is_its_privacy_pages(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if not os.path.isdir(os.path.join(root, "app")):
            self.skipTest("the app isn't here (on the receiver)")
        sys.path.insert(0, os.path.join(root, "tools"))
        import make_privacy_code
        with open(make_privacy_code.CODE, encoding="utf-8") as f:
            self.assertEqual(f.read(), make_privacy_code.source(), "run python tools/make_privacy_code.py")


class Png(unittest.TestCase):

    def read(self, data):
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        chunks, i = {}, 8
        while i < len(data):
            n, = struct.unpack(">I", data[i:i + 4])
            kind, body = data[i + 4:i + 8], data[i + 8:i + 8 + n]
            crc, = struct.unpack(">I", data[i + 8 + n:i + 12 + n])
            self.assertEqual(crc, zlib.crc32(kind + body), kind)
            chunks[kind] = body
            i += 12 + n
        w, h, depth, colour = struct.unpack(">IIBB", chunks[b"IHDR"][:10])
        raw = zlib.decompress(chunks[b"IDAT"])
        rows = [raw[y * (w + 1) + 1:(y + 1) * (w + 1)] for y in range(h)]
        return w, h, depth, colour, rows

    def test_square_grayscale_at_the_size_asked(self):
        m = qr.encode("http://192.168.52.184/tunersetup/")  # 29 modules + 8 of quiet zone
        w, h, depth, colour, rows = self.read(qr.png(m, 420))
        self.assertEqual((w, h, depth, colour), (420, 420, 8, 0))
        scale = 420 // 37
        off = (420 - 29 * scale) // 2
        self.assertEqual(set(rows[0]), {255}, "quiet zone")
        self.assertEqual(rows[off][off], 0, "the finder's corner")
        self.assertEqual(rows[off][off - 1], 255)
        for my in (0, 3, 10, 28):  # each module is scale x scale pixels of one colour
            for mx in (0, 7, 15, 28):
                px = {rows[off + my * scale + dy][off + mx * scale + dx] for dy in range(scale) for dx in range(scale)}
                self.assertEqual(px, {0 if m[my][mx] else 255})

    def test_never_smaller_than_one_pixel_per_module(self):
        w, _, _, _, _ = self.read(qr.png(qr.encode("A"), 10))
        self.assertEqual(w, 29)


if __name__ == "__main__":
    unittest.main()
