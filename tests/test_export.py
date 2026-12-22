"""export.py: which lists go out, and the XMLTV guide (the M3U writer: test_m3u.py)."""
import unittest
import xml.etree.ElementTree as ET

from boxstubs import EPG, FakeBox, ref
from TunerSetup import export

BASE = "http://192.168.52.184"
FR2, TF1, TV5, CNEWS, GONE = ref(0x245A), ref(0x2460), ref(0x1B03, 0x3FE, stype=1), ref(0x2015, 0x430), ref(0x9999)


def box_with_lists():
    """Two favourites lists plus "Last Scanned"; GONE is in a list but no longer in the channel list."""
    box = FakeBox()
    for r, name in ((FR2, "FRANCE 2"), (TF1, "TF1"), (TV5, "TV5MONDE"), (CNEWS, "CNEWS")):
        box.channel(r, name)
    box.favourites("userbouquet.fr.tv", "19,2 E - TNT Fr", [FR2, TF1, GONE], markers=[(1, "Infos")])
    box.favourites("userbouquet.mix.tv", "Mix", [TV5, CNEWS])
    box.favourites("userbouquet.LastScanned.tv", "Last Scanned", [FR2, TF1, TV5, CNEWS])
    return box


class Selection(unittest.TestCase):
    def setUp(self):
        self.box = box_with_lists()

    def tearDown(self):
        self.box.close()

    def groups(self, bouquets):
        return [(f, title, [r for r, _ in chans]) for f, title, chans in export._selection(bouquets)]

    def test_in_the_order_of_the_box_whatever_the_order_asked(self):
        self.assertEqual(self.groups(["userbouquet.mix.tv", "userbouquet.fr.tv"]),
                         [("userbouquet.fr.tv", "19,2 E - TNT Fr", [FR2, TF1]), ("userbouquet.mix.tv", "Mix", [TV5, CNEWS])])

    def test_lists_that_no_longer_exist_are_skipped(self):
        self.assertEqual(self.groups(["userbouquet.LastScanned.tv", "userbouquet.deleted.tv"]),
                         [("userbouquet.LastScanned.tv", "Last Scanned", [FR2, TF1, TV5, CNEWS])])

    def test_skips_channels_not_in_the_channel_list_and_section_markers(self):
        self.assertEqual(self.groups(["userbouquet.fr.tv"])[0][2], [FR2, TF1])


class Guide(unittest.TestCase):
    def setUp(self):
        self.box = box_with_lists()
        self.box.picon(FR2)

    def tearDown(self):
        self.box.close()

    def guide(self, bouquets=("userbouquet.fr.tv", "userbouquet.mix.tv")):
        text = export.xmltv(BASE, list(bouquets))
        self.assertTrue(text.startswith('<?xml version="1.0" encoding="UTF-8"?>\n'))
        return ET.fromstring(text.encode("utf-8"))  # raises if the guide isn't well-formed

    def programmes(self, root):
        return [(p.get("channel"), p.findtext("title"), p.findtext("desc")) for p in root.iter("programme")]

    def test_channels_with_names_and_logos(self):
        root = self.guide()
        chans = [(c.get("id"), c.findtext("display-name"), c.find("icon") is not None) for c in root.iter("channel")]
        self.assertEqual(chans, [("1_0_19_245A_440_1_C00000_0_0_0", "FRANCE 2", True),
                                 ("1_0_19_2460_440_1_C00000_0_0_0", "TF1", False),
                                 ("1_0_1_1B03_3FE_1_C00000_0_0_0", "TV5MONDE", False),
                                 ("1_0_19_2015_430_1_C00000_0_0_0", "CNEWS", False)])
        self.assertEqual(root.find("channel/icon").get("src"), BASE + "/picon/1_0_19_245A_440_1_C00000_0_0_0.png")

    def test_programme_times_and_description_parts(self):
        EPG.events = [(FR2, 1798000000, 3000, "CONCORDIA", "S\u00e9rie Drame", "Episode 4.")]
        p = self.guide().find("programme")
        self.assertEqual((p.get("start"), p.get("stop")), ("20261223042640 +0000", "20261223051640 +0000"))
        self.assertEqual(p.findtext("desc"), "S\u00e9rie Drame\nEpisode 4.")

    def test_broken_encoding_is_repaired(self):
        EPG.events = [(FR2, 1798000000, 3000, "T\u00c3\u00a9l\u00c3\u00a9film", "S\u00c3\u00a9rie", "\u00c3\u0089tats-Unis")]
        self.assertEqual(self.programmes(self.guide())[0][1:], ("T\u00e9l\u00e9film", "S\u00e9rie\n\u00c9tats-Unis"))

    def test_special_characters_survive_and_forbidden_ones_go(self):
        EPG.events = [(FR2, 1798000000, 3000, 'Tom & "Jerry" <1>', "a\x07b \x86c", "")]
        self.assertEqual(self.programmes(self.guide())[0][1:], ('Tom & "Jerry" <1>', "ab c"))

    def test_channels_with_only_now_next_get_those(self):
        EPG.events = [(FR2, 1798000000, 3000, "JT", "", "")]
        EPG.nownext = {(CNEWS, 0): (1798000000, 600, "L'HEURE DES PROS"), (CNEWS, 1): (1798000600, 600, "MIDI NEWS")}
        progs = self.programmes(self.guide())
        self.assertIn(("1_0_19_2015_430_1_C00000_0_0_0", "L'HEURE DES PROS", None), progs)
        self.assertIn(("1_0_19_2015_430_1_C00000_0_0_0", "MIDI NEWS", None), progs)
        self.assertEqual(len(progs), 3)

    def test_override_lists(self):
        root = self.guide(["userbouquet.mix.tv"])
        self.assertEqual([c.findtext("display-name") for c in root.iter("channel")], ["TV5MONDE", "CNEWS"])


if __name__ == "__main__":
    unittest.main()
