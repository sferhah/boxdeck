"""The M3U writer: whatever is in a name, every entry stays exactly two well-formed lines."""
import re
import unittest

from boxstubs import FakeBox, ref
from TunerSetup import xtream
from TunerSetup.export import M3UWriter, m3u_attr, m3u_text, m3u_title

ATTR = re.compile(r' ([a-z][a-z0-9-]*)="([^"]*)"')
EXTINF = re.compile(r'^#EXTINF:-1((?: [a-z][a-z0-9-]*="[^"]*")*),([^,\n]*)$')


def parse(text):
    """Strict reader for what the writer promises: header, then (#EXTINF, address) pairs.
    Returns [(attrs dict, title, address)]; fails on anything else."""
    assert text.endswith("\n") and "\r" not in text, "lines end with a single \\n"
    lines = text[:-1].split("\n")
    assert re.match(r'^#EXTM3U((?: [a-z][a-z0-9-]*="[^"]*")*)$', lines[0]), lines[0]
    assert len(lines) % 2 == 1, "every entry is two lines"
    out = []
    for info, url in zip(lines[1::2], lines[2::2]):
        m = EXTINF.match(info)
        assert m, "bad #EXTINF line: %r" % info
        assert re.match(r"^https?://\S+$", url), "bad address line: %r" % url
        out.append((dict(ATTR.findall(m.group(1))), m.group(2), url))
    return out


class Values(unittest.TestCase):
    def test_breaks_become_spaces(self):
        for brk in ("\n", "\r\n", "\r", "\t", "\x0b", "\x0c", "\x85", "\u2028", "\u2029"):
            self.assertEqual(m3u_text("A" + brk + "B"), "A B", repr(brk))

    def test_control_characters_go(self):
        self.assertEqual(m3u_text("\x86TF1\x87 HD\x00\x1b\x7f"), "TF1 HD")  # DVB emphasis marks, NUL, ESC, DEL

    def test_spaces_collapse_and_ends_are_trimmed(self):
        self.assertEqual(m3u_text("  FRANCE   2  "), "FRANCE 2")

    def test_encoding_is_repaired(self):
        self.assertEqual(m3u_text("T\u00c3\u00a9l\u00c3\u00a9"), "T\u00e9l\u00e9")

    def test_empty(self):
        self.assertEqual(m3u_text(None), "")
        self.assertEqual(m3u_text(""), "")

    def test_attribute_has_no_double_quote(self):
        self.assertEqual(m3u_attr('Fav "Alg\u00e9rie"'), "Fav 'Alg\u00e9rie'")

    def test_title_has_no_comma(self):
        self.assertEqual(m3u_title("TF1, l'info ,  HD"), "TF1 l'info HD")

    def test_text_that_needs_nothing_is_unchanged(self):
        for s in ("FRANCE 2", "Ennahar TV Alg\u00e9rie", "\u0627\u0644\u062c\u0632\u064a\u0631\u0629", "M6+ (HD) & co"):
            self.assertEqual((m3u_text(s), m3u_attr(s), m3u_title(s)), (s, s, s))


class Writer(unittest.TestCase):
    def test_exact_format(self):
        m3u = M3UWriter([("url-tvg", "http://box/epg.xml")])
        m3u.add("FRANCE 2", "http://box/s?ref=1:0:19&q=raw", [("tvg-id", "a_b"), ("tvg-logo", None), ("group-title", "raw - TNT")])
        self.assertEqual(m3u.text(), '#EXTM3U url-tvg="http://box/epg.xml"\n'
                                     '#EXTINF:-1 tvg-id="a_b" group-title="raw - TNT",FRANCE 2\n'
                                     'http://box/s?ref=1:0:19&q=raw\n')
        self.assertEqual(m3u.count, 1)

    def test_empty_playlist_is_just_the_header(self):
        self.assertEqual(M3UWriter().text(), "#EXTM3U\n")

    def test_hostile_values_cannot_break_the_structure(self):
        m3u = M3UWriter([("x-tvg-url", 'http://box/"evil"\n#EXTINF')])
        nasty = 'A,"B"\n#EXTINF:-1 tvg-id="x",Injected\nhttp://evil\r\x86\u2028Z'
        m3u.add(nasty, "http://box/1", [("tvg-name", nasty), ("group-title", nasty)])
        entries = parse(m3u.text())
        self.assertEqual(len(entries), 1)
        attrs, title, url = entries[0]
        self.assertEqual(url, "http://box/1")
        # all on the one #EXTINF line: the would-be entry is plain text now, not a second entry
        self.assertEqual(title, 'A "B" #EXTINF:-1 tvg-id="x" Injected http://evil Z')  # commas gone
        self.assertEqual(attrs["tvg-name"], "A,'B' #EXTINF:-1 tvg-id='x',Injected http://evil Z")  # quotes single

    def test_bad_attribute_names_and_addresses_are_refused(self):
        m3u = M3UWriter()
        for key in ('tvg id', 'x"', "", "Tvg-Id"):
            with self.assertRaises(ValueError, msg=repr(key)):
                m3u.add("T", "http://box/1", [(key, "v")])
        for url in ("", None, "http://box/a b", "http://box/1\n#EXTINF:-1,X"):
            with self.assertRaises(ValueError, msg=repr(url)):
                m3u.add("T", url)
        self.assertEqual(m3u.count, 0)


class PlaylistWithHostileNames(unittest.TestCase):
    """Names as broadcasters really send them, through the whole export."""

    def setUp(self):
        self.box = FakeBox()
        self.a, self.b, self.c = ref(0x2460), ref(0x245A), ref(0x2011, 0x430)
        self.box.channel(self.a, "\x86TF1\x87 HD")  # DVB emphasis marks around the name
        self.box.channel(self.b, "T\u00c3\u00a9l\u00c3\u00a9 Sud, Info")  # broken encoding and a comma
        self.box.channel(self.c, "RMC\tD\u00e9couverte")  # a tab
        self.box.favourites("userbouquet.x.tv", ':: Fav "Alg\u00e9rie" \x86 ::', [self.a, self.b, self.c])

    def tearDown(self):
        self.box.close()

    def test_every_entry_parses_and_names_are_clean(self):
        profile = {"username": "salim", "password": "pw", "bouquets": ["userbouquet.x.tv"], "qualities": ["raw", "low"]}
        entries = parse(xtream.m3u(profile, "http://192.168.52.184"))
        self.assertEqual(len(entries), 6)
        self.assertEqual([t for _, t, _ in entries[:3]], ["TF1 HD", "T\u00e9l\u00e9 Sud Info", "RMC D\u00e9couverte"])
        self.assertEqual(entries[1][0]["tvg-name"], "T\u00e9l\u00e9 Sud, Info")  # only the title loses its comma
        # the list's decorative "::" go, as on the Watch page; its \x86 goes; its quotes turn single
        self.assertEqual(entries[0][0]["group-title"], "Fav 'Alg\u00e9rie' (Original)")
        self.assertEqual(entries[3][0]["group-title"], "Fav 'Alg\u00e9rie' (Low)")


if __name__ == "__main__":
    unittest.main()
