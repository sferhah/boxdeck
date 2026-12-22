"""export.py: quality flags, saved lists, which lists go out, the M3U playlist and the XMLTV guide."""
import json
import os
import re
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


class QualityFlags(unittest.TestCase):
    def test_numbers_name_the_streams(self):
        self.assertEqual(export.qualities_from_flags("1"), ["raw"])
        self.assertEqual(export.qualities_from_flags("9"), ["raw", "low"])
        self.assertEqual(export.qualities_from_flags("6"), ["hd", "sd"])
        self.assertEqual(export.qualities_from_flags("15"), ["raw", "hd", "sd", "low"])

    def test_bad_values_are_refused(self):
        for v in ("0", "16", "-1", "abc", "", None):
            with self.assertRaises(ValueError, msg=repr(v)):
                export.qualities_from_flags(v)


class Settings(unittest.TestCase):
    def setUp(self):
        self.box = box_with_lists()

    def tearDown(self):
        self.box.close()

    def test_nothing_saved_means_none(self):
        self.assertEqual(export.get_settings(), {"bouquets": None})

    def test_save_stores_only_the_lists(self):
        export.save_settings(["userbouquet.fr.tv"])
        with open(export.SETTINGS) as f:
            self.assertEqual(json.load(f), {"bouquets": ["userbouquet.fr.tv"]})
        self.assertEqual(export.get_settings(), {"bouquets": ["userbouquet.fr.tv"]})

    def test_streams_from_older_versions_are_ignored(self):
        with open(export.SETTINGS, "w") as f:
            json.dump({"bouquets": ["userbouquet.mix.tv"], "quality": "low", "qualities": ["raw", "sd"]}, f)
        self.assertEqual(export.get_settings(), {"bouquets": ["userbouquet.mix.tv"]})

    def test_unreadable_file_means_none(self):
        with open(export.SETTINGS, "w") as f:
            f.write("{not json")
        self.assertEqual(export.get_settings(), {"bouquets": None})

    def test_bad_saves_are_refused_and_change_nothing(self):
        export.save_settings(["userbouquet.fr.tv"])
        for bad in ([], ["userbouquet.nope.tv"], "userbouquet.fr.tv", [1]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                export.save_settings(bad)
        self.assertEqual(export.get_settings(), {"bouquets": ["userbouquet.fr.tv"]})


class Selection(unittest.TestCase):
    def setUp(self):
        self.box = box_with_lists()

    def tearDown(self):
        self.box.close()

    def groups(self, bouquets=None):
        return [(title, [r for r, _ in chans]) for title, chans in export._selection(bouquets)]

    def test_before_any_save_every_list_but_last_scanned(self):
        self.assertEqual(self.groups(), [("19,2 E - TNT Fr", [FR2, TF1]), ("Mix", [TV5, CNEWS])])

    def test_saved_lists(self):
        export.save_settings(["userbouquet.mix.tv"])
        self.assertEqual(self.groups(), [("Mix", [TV5, CNEWS])])

    def test_override_and_lists_that_no_longer_exist(self):
        self.assertEqual(self.groups(["userbouquet.LastScanned.tv", "userbouquet.deleted.tv"]),
                         [("Last Scanned", [FR2, TF1, TV5, CNEWS])])

    def test_skips_channels_not_in_the_channel_list_and_section_markers(self):
        self.assertNotIn(GONE, self.groups()[0][1])
        self.assertEqual(len(self.groups()[0][1]), 2)


class Playlist(unittest.TestCase):
    def setUp(self):
        self.box = box_with_lists()
        self.box.picon(FR2)

    def tearDown(self):
        self.box.close()

    def entries(self, text):
        lines = text.strip().split("\n")
        return [(lines[i], lines[i + 1]) for i in range(1, len(lines), 2)]

    def test_header_points_to_the_guide(self):
        text, _ = export.playlist("192.168.52.184", BASE)
        self.assertEqual(text.split("\n")[0], '#EXTM3U url-tvg="%s/tunersetup/epg.xml" x-tvg-url="%s/tunersetup/epg.xml"' % (BASE, BASE))

    def test_without_q_raw_only(self):
        text, count = export.playlist("192.168.52.184", BASE)
        self.assertEqual(count, 4)
        self.assertTrue(all(url.endswith("&q=raw") for _, url in self.entries(text)))

    def test_each_stream_repeats_every_list_with_the_stream_first_in_the_group(self):
        text, count = export.playlist("192.168.52.184", BASE, qualities=["low", "raw"])  # order of QUALITIES wins
        self.assertEqual(count, 8)
        groups = [re.search('group-title="([^"]*)"', info).group(1) for info, _ in self.entries(text)]
        self.assertEqual(sorted(set(groups), key=groups.index),
                         ["raw - 19,2 E - TNT Fr", "raw - Mix", "low - 19,2 E - TNT Fr", "low - Mix"])
        streams = [url.rsplit("&q=", 1)[1] for _, url in self.entries(text)]
        self.assertEqual(streams, ["raw"] * 4 + ["low"] * 4)

    def test_same_channel_keeps_one_tvg_id_in_every_stream(self):
        text, _ = export.playlist("192.168.52.184", BASE, qualities=["raw", "sd"])
        ids = [re.search('tvg-id="([^"]*)"', info).group(1) for info, _ in self.entries(text)]
        self.assertEqual(ids[:4], ids[4:])
        self.assertEqual(ids[0], "1_0_19_245A_440_1_C00000_0_0_0")

    def test_stream_link_and_logo(self):
        text, _ = export.playlist("192.168.52.184", BASE)
        info, url = self.entries(text)[0]
        self.assertEqual(url, BASE + "/tunersetup/stream?ref=1:0:19:245A:440:1:C00000:0:0:0:&q=raw")
        self.assertIn('tvg-logo="%s/picon/1_0_19_245A_440_1_C00000_0_0_0.png"' % BASE, info)
        self.assertTrue(info.endswith(",FRANCE 2"))

    def test_bad_quality_is_refused(self):
        with self.assertRaises(ValueError):
            export.playlist("192.168.52.184", BASE, qualities=["4k"])

    def test_override_lists_also_go_to_the_guide_address(self):
        text, _ = export.playlist("192.168.52.184", BASE, bouquets=["userbouquet.mix.tv"])
        self.assertIn('url-tvg="%s/tunersetup/epg.xml?bouquets=userbouquet.mix.tv"' % BASE, text)


class Guide(unittest.TestCase):
    def setUp(self):
        self.box = box_with_lists()
        self.box.picon(FR2)

    def tearDown(self):
        self.box.close()

    def guide(self, bouquets=None):
        text = export.xmltv(BASE, bouquets)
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


class Summary(unittest.TestCase):
    def setUp(self):
        self.box = box_with_lists()

    def tearDown(self):
        self.box.close()

    def test_what_the_setup_page_gets(self):
        s = export.summary(BASE)
        self.assertEqual([b["file"] for b in s["bouquets"]], ["userbouquet.fr.tv", "userbouquet.mix.tv", "userbouquet.LastScanned.tv"])
        self.assertEqual(s["selected"], ["userbouquet.fr.tv", "userbouquet.mix.tv"])
        self.assertEqual(s["quality_flags"], {"raw": 1, "hd": 2, "sd": 4, "low": 8})
        self.assertEqual((s["playlist_url"], s["guide_url"]), (BASE + "/tunersetup/playlist.m3u", BASE + "/tunersetup/epg.xml"))
        export.save_settings(["userbouquet.mix.tv"])
        self.assertEqual(export.summary(BASE)["selected"], ["userbouquet.mix.tv"])


if __name__ == "__main__":
    unittest.main()
