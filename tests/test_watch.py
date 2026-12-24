"""watch.py: the lists and channels the Watch page shows, with now/next from the EPG."""
import unittest

from boxstubs import EPG, FakeBox, ref
from BoxDeck import watch

FR2, TF1, GONE = ref(0x245A), ref(0x2460), ref(0x9999)


class WatchApi(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.box.channel(FR2, "FRANCE 2")
        self.box.channel(TF1, "TF1")
        self.box.favourites("userbouquet.fr.tv", ":: 19,2 E - TNT Fr ::", [FR2, GONE, TF1], markers=[(1, "Infos")])
        self.box.favourites("userbouquet.empty.tv", "Empty", [GONE])

    def tearDown(self):
        self.box.close()

    def test_lists_with_a_receivable_channel_and_clean_names(self):
        self.assertEqual(watch.bouquets(), {"bouquets": [{"file": "userbouquet.fr.tv", "name": "19,2 E - TNT Fr", "channels": 2, "iptv": 0}]})

    def test_channels_sections_and_availability(self):
        items = watch.channels("userbouquet.fr.tv")["items"]
        self.assertEqual([(i["type"], i["name"], i.get("available")) for i in items],
                         [("channel", "FRANCE 2", True), ("section", "Infos", None),
                          ("channel", GONE, False), ("channel", "TF1", True)])
        self.assertEqual(items[0]["sat"], 192)

    def test_unknown_list_is_refused(self):
        with self.assertRaises(ValueError):
            watch.channels("userbouquet.nope.tv")

    def test_now_next_with_titles_repaired(self):
        EPG.nownext = {(FR2, 0): (1798000000, 3000, "T\u00c3\u00a9l\u00c3\u00a9matin"), (FR2, 1): (1798003000, 600, "JT")}
        fr2 = watch.channels("userbouquet.fr.tv")["items"][0]
        self.assertEqual(fr2["now"], {"begin": 1798000000, "duration": 3000, "title": "T\u00e9l\u00e9matin"})
        self.assertEqual(fr2["next"]["title"], "JT")
        e = watch.epg(FR2)
        self.assertEqual((e["name"], e["now"]["title"], e["next"]["title"]), ("FRANCE 2", "T\u00e9l\u00e9matin", "JT"))


if __name__ == "__main__":
    unittest.main()
