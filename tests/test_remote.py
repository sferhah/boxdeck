"""remote.py and its web side: key presses through eActionMap, the TV picture with grab."""
import json
import os
import unittest

from boxstubs import FakeActionMap, FakeBox, FakeContainer, Request
from BoxDeck import remote, web

RCU = "dreambox advanced remote control (native)"


class Keys(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        FakeActionMap.pressed = []

    def tearDown(self):
        self.box.close()

    def call(self, body):
        req = Request("POST", body=json.dumps(body).encode(), postpath=["remote"])
        return req, json.loads(web.Api().render(req))

    def test_a_press_is_make_then_break_from_the_box_remote(self):
        req, r = self.call({"key": "ok"})
        self.assertEqual((req.code, r), (200, {"pressed": "ok", "long": False}))
        self.assertEqual(FakeActionMap.pressed, [(RCU, 352, 0), (RCU, 352, 1)])

    def test_a_long_press_adds_the_long_flag(self):
        self.call({"key": "exit", "long": True})
        self.assertEqual(FakeActionMap.pressed, [(RCU, 174, 0), (RCU, 174, 3), (RCU, 174, 1)])

    def test_only_keys_of_the_list(self):
        for bad in ("reboot", 352, None, "", "OK"):
            req, r = self.call({"key": bad})
            self.assertEqual(req.code, 400, bad)
            self.assertIn("Unknown key", r["error"])
        self.assertEqual(FakeActionMap.pressed, [])

    def test_every_page_button_is_a_known_key(self):
        import re
        with open(os.path.join(web.WEB_DIR, "remote.html"), encoding="utf-8") as f:
            page = f.read()
        used = set(re.findall(r'data-key="([^"$]+)"', page))  # not the script's ${key} selector
        self.assertTrue(used)
        self.assertEqual(used - set(remote.KEYS), set())
        self.assertEqual(set(remote.KEYS) - used, set())  # and every key has a button


class Picture(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.saved = dict(remote.SHOTS)
        for part, shot in self.saved.items():
            remote.SHOTS[part] = remote.Screenshot(shot.options, os.path.join(self.box.dir, "screen-" + part), shot.kind)

    def tearDown(self):
        remote.SHOTS.update(self.saved)
        self.box.close()

    def get(self, part=None):
        req = Request("GET", postpath=[], args={"part": part} if part else {})
        self.assertEqual(web.TvPicture().render_GET(req), 1)  # NOT_DONE_YET: answered when grab ends
        return req

    def grab_ends(self, data=b"\xff\xd8jpeg", retval=0):
        if data is not None:
            with open(remote.SHOTS[""].path, "wb") as f:
                f.write(data)
        FakeContainer.last.closed(retval)

    def test_the_picture_comes_when_grab_ends(self):
        req = self.get()
        self.assertIn("grab", FakeContainer.last.command)
        self.assertFalse(req.finished)
        self.grab_ends()
        self.assertTrue(req.finished)
        self.assertEqual((req.code, req.headers[b"Content-Type"], req.written), (200, b"image/jpeg", b"\xff\xd8jpeg"))

    def test_browsers_asking_meanwhile_share_one_grab(self):
        a = self.get()
        first = FakeContainer.last
        b = self.get()
        self.assertIs(FakeContainer.last, first)  # no second grab
        self.grab_ends()
        self.assertEqual((a.written, b.written), (b"\xff\xd8jpeg", b"\xff\xd8jpeg"))

    def test_the_menus_do_not_wait_for_the_picture(self):
        video = self.get("video")
        grabbing = FakeContainer.last
        menus = self.get("menus")
        self.assertIsNot(FakeContainer.last, grabbing)  # a grab of its own, beside the other
        self.assertIn(" -v ", grabbing.command)
        self.assertIn(" -o -p -r 960 ", FakeContainer.last.command)  # PNG: see-through, to lie over the picture
        with open(remote.SHOTS["menus"].path, "wb") as f:
            f.write(b"\x89PNG")
        FakeContainer.last.closed(0)
        self.assertEqual((menus.finished, menus.headers[b"Content-Type"], menus.written), (True, b"image/png", b"\x89PNG"))
        self.assertFalse(video.finished)
        self.assertEqual(len({s.path for s in remote.SHOTS.values()}), len(remote.SHOTS))  # never each other's file

    def test_the_sharp_menus_are_full_size_and_hold_up_nothing(self):
        sharp = self.get("sharp")
        grabbing = FakeContainer.last
        self.assertEqual(grabbing.command, "grab -q -o -p " + remote.SHOTS["sharp"].path)
        self.get("menus")
        self.assertIsNot(FakeContainer.last, grabbing)
        self.assertFalse(sharp.finished)

    def test_the_page_asks_only_for_parts_there_are(self):
        import re
        with open(os.path.join(web.WEB_DIR, "remote.html"), encoding="utf-8") as f:
            used = set(re.findall(r"\.refresh\('(\w+)'\)", f.read()))
        self.assertEqual(used, set(remote.SHOTS) - {""})

    def test_the_page_never_swaps_its_picture_for_another_element(self):
        with open(os.path.join(web.WEB_DIR, "remote.html"), encoding="utf-8") as f:
            page = f.read()
        for name in ("tv", "menus"):  # drawn over in place: a swapped <img> blinked at each refresh
            self.assertIn('<canvas id="%s"' % name, page)
        self.assertNotIn("replaceWith", page)

    def test_an_unknown_part_is_the_whole_picture(self):
        self.get("-s /etc/passwd")
        self.assertEqual(FakeContainer.last.command, "grab -q -j 70 -r 640 " + remote.SHOTS[""].path)

    def test_no_file_is_an_error_and_a_left_browser_gets_nothing(self):
        a, b = self.get(), self.get()
        b.gone()
        self.grab_ends(data=None, retval=1)
        self.assertEqual((a.code, a.finished), (500, True))
        self.assertFalse(b.finished)

    def test_an_old_picture_is_never_served(self):
        with open(remote.SHOTS[""].path, "wb") as f:
            f.write(b"old")
        req = self.get()  # removes the old file before grabbing
        FakeContainer.last.closed(1)  # grab failed without writing
        self.assertEqual(req.code, 500)


if __name__ == "__main__":
    unittest.main()
