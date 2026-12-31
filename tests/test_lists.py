"""lists.py: the favourites lists, changed all at once, backed up and brought back."""
import json
import os
import stat
import unittest
from unittest import mock

from boxstubs import FakeBox, Request, ref
from BoxDeck import core, export, lists, plugins, viewers, watch, web

FR2, TV5, ARTE = ref(0x245A), ref(0x1B03, 0x3FE, stype=1), ref(0x2461)
SECRET = "4097:0:1:7:0:0:0:0:0:0:http%3a//tv.example.org/live/user/secret/7.ts:Web TV"
OWN = "userbouquet.boxdeck_0011aabb_12345678.tv"


class Base(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.box.channel(FR2, "FRANCE 2")
        self.box.channel(TV5, "TV5MONDE")
        self.box.favourites("userbouquet.fr.tv", "TNT Fr", [FR2, ARTE, SECRET, FR2], markers=[(0, "General")])
        self.box.favourites("userbouquet.mix.tv", "Mix", [TV5])
        self.box.favourites(OWN, "Provider | News", [SECRET])

    def tearDown(self):
        self.box.close()

    def call(self, method, path, body=None, args=None):
        req = Request(method, body=json.dumps(body).encode() if body is not None else b"", postpath=path.split("/"), args=args)
        return req.code, json.loads(web.Api().render(req)), req

    def get(self, path, **args):
        _, data, req = self.call("GET", path, args=args)
        self.assertEqual(req.code, 200, data)
        return data

    def read(self, name):
        with open(os.path.join(self.box.dir, name), encoding="utf-8") as f:
            return f.read()

    def write(self, name, text):
        with open(os.path.join(self.box.dir, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def files(self):
        return [entry["file"] for entry in self.get("lists")["lists"]]

    def save(self, change=None, versions=(), deleted=(), code=200, kind="tv", **more):
        """Sends the lists as they are, after change(lists by file, the lists)."""
        now = self.get("lists", kind=kind)
        wanted = [{"file": x["file"], "hidden": x["hidden"]} for x in now["lists"] if x["file"] not in deleted]
        if change:
            change({w["file"]: w for w in wanted}, wanted)
        body = {"kind": kind, "version": now["version"], "lists": wanted, "deleted": list(deleted),
                "versions": {f: self.get("lists/open", file=f)["version"] for f in versions}, **more}
        _, data, req = self.call("POST", "lists/save", body)
        self.assertEqual(req.code, code, data)
        return data


class Reading(Base):
    def test_the_lists_in_order(self):
        data = self.get("lists")
        self.assertEqual([(x["file"], x["name"], x["channels"], x["source"], x["hidden"]) for x in data["lists"]],
                         [("userbouquet.fr.tv", "TNT Fr", 4, False, False), ("userbouquet.mix.tv", "Mix", 1, False, False),
                          (OWN, "Provider | News", 1, True, False)])
        self.assertEqual(self.get("lists", kind="radio")["lists"], [])
        self.assertEqual(self.call("GET", "lists", args={"kind": "x"})[2].code, 400)

    def test_a_lists_entries_without_any_address(self):
        data = self.get("lists/open", file="userbouquet.fr.tv")
        self.assertEqual([(e["type"], e["name"]) for e in data["entries"]],
                         [("title", "General"), ("channel", "FRANCE 2"), ("channel", ref(0x2461).rstrip(":")), ("iptv", "Web TV"), ("channel", "FRANCE 2")])
        self.assertEqual(data["entries"][1]["satellite"], "19.2°E")
        self.assertEqual(data["entries"][1]["provider"], "test")
        self.assertEqual(data["entries"][1]["id"], data["entries"][4]["id"])  # there twice
        self.assertNotIn("secret", json.dumps(data))
        self.assertNotIn("example", json.dumps(data))
        self.assertEqual(self.call("GET", "lists/open", args={"file": "../shadow"})[2].code, 400)

    def test_dead_or_on_another_satellite(self):
        ctl = core.controller()
        for configured, missing in (({192}, "dead"), ({130}, "elsewhere")):
            ctl._configured_positions = lambda c=configured: c
            self.assertEqual([e.get("missing") for e in self.get("lists/open", file="userbouquet.fr.tv")["entries"]], [None, "", missing, None, ""])
            self.assertEqual(self.get("lists")["lists"][0]["dead"], int(missing == "dead"))

    def test_the_provider_from_an_older_channel_list(self):
        os.remove(os.path.join(self.box.dir, "lamedb5"))
        self.write("lamedb", "eDVB services /4/\ntransponders\nend\nservices\n245a:00c00000:0440:0001:25:0\nFRANCE 2\np:GR 1,c:00\nend\n")
        self.assertEqual(self.get("lists/open", file="userbouquet.fr.tv")["entries"][1]["provider"], "GR 1")


class Adding(Base):
    """All the receiver's channels, and adding some to a list."""
    MIX = "userbouquet.mix.tv"

    def test_every_channel_and_the_lists_that_have_it(self):
        self.box.channel(ref(0x99, stype=2), "Radio X")
        self.box.channel(ref(0x98, stype=12), "Data")
        self.box.channel(ref(0x97, stype=31), "")
        data = self.get("lists/channels")
        self.assertEqual(data["lists"], ["userbouquet.fr.tv", self.MIX, OWN])
        self.assertEqual([(c["name"], c["satellite"], c["provider"], c["in"]) for c in data["channels"]],
                         [("FRANCE 2", "19.2°E", "test", [0]), ("TV5MONDE", "19.2°E", "test", [1]), (data["channels"][2]["id"], "19.2°E", "test", [])])
        self.assertEqual(data["channels"][0]["id"], self.get("lists/open", file="userbouquet.fr.tv")["entries"][1]["id"])  # the same channel, the same id
        self.assertEqual([(c["name"], c["in"]) for c in self.get("lists/channels", kind="radio")["channels"]], [("Radio X", [])])
        self.assertEqual(self.call("GET", "lists/channels", args={"kind": "x"})[2].code, 400)

    def test_added_to_a_list_and_to_a_new_one(self):
        fr2 = self.get("lists/channels")["channels"][0]["id"]

        def change(by, wanted):
            by[self.MIX]["entries"] = [{"channel": fr2}, [self.MIX, 0], {"channel": fr2, "name": "Deux: 2"}]
            wanted.append({"name": "New", "entries": [{"channel": fr2}]})
        self.save(change, versions=[self.MIX])
        self.assertEqual(self.read(self.MIX).splitlines(), ["#NAME Mix", "#SERVICE " + FR2, "#SERVICE " + TV5, "#DESCRIPTION TV5MONDE",
                                                           "#SERVICE " + FR2 + ":Deux%3a 2", "#DESCRIPTION Deux: 2"])
        self.assertEqual(self.read("userbouquet.new.tv"), "#NAME New\n#SERVICE %s\n" % FR2)
        self.assertEqual([(e["name"], e["missing"]) for e in self.get("lists/open", file="userbouquet.new.tv")["entries"]], [("FRANCE 2", "")])

    def test_only_a_channel_the_receiver_has(self):
        before = self.read(self.MIX)
        for bad in ("1:2:3:4", "", None, "x\n#SERVICE y"):
            self.save(lambda by, _, bad=bad: by[self.MIX].update(entries=[{"channel": bad}]), versions=[self.MIX], code=400)
        self.assertEqual((self.read(self.MIX), lists.backups()), (before, []))


class Saving(Base):
    def test_nothing_changed_leaves_every_file_the_same(self):
        before = {f: self.read(f) for f in ("bouquets.tv", "userbouquet.fr.tv", "userbouquet.mix.tv", OWN)}
        self.save()
        self.assertEqual({f: self.read(f) for f in before}, before)

    def test_rename_reorder_hide(self):
        def change(by, wanted):
            by["userbouquet.mix.tv"].update(name="Été: 50%", hidden=True)
            wanted.reverse()
        data = self.save(change)
        self.assertEqual([(x["name"], x["hidden"]) for x in data["lists"]], [("Provider | News", False), ("Été: 50%", True), ("TNT Fr", False)])
        self.assertIn('#SERVICE 1:519:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.mix.tv" ORDER BY bouquet\n', self.read("bouquets.tv"))
        self.assertIn("#NAME Été: 50%\n", self.read("userbouquet.mix.tv"))
        self.save(lambda by, _: by["userbouquet.mix.tv"].update(hidden=False))
        self.assertIn('#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.mix.tv" ORDER BY bouquet\n', self.read("bouquets.tv"))

    def test_entries_moved_renamed_removed_and_copied_between_lists(self):
        fr, mix = "userbouquet.fr.tv", "userbouquet.mix.tv"

        def change(by, _):
            by[fr]["entries"] = [[fr, 3], "Néws: 24/7", [fr, 0], [fr, 1, "Deux: 2"]]
            by[mix]["entries"] = [[mix, 0], [fr, 3, "My web TV"], [OWN, 0]]
        self.save(change, versions=(fr, mix, OWN))
        plain = SECRET.rsplit(":", 1)[0]
        self.assertEqual(self.read(fr).splitlines(), [
            "#NAME TNT Fr", "#SERVICE " + SECRET, "#DESCRIPTION ",
            "#SERVICE 1:64:0:0:0:0:0:0:0:0::Néws%3a 24/7", "#DESCRIPTION Néws: 24/7",
            "#SERVICE 1:64:1:0:0:0:0:0:0:0::General", "#DESCRIPTION General",  # another number: they had the same
            "#SERVICE " + FR2 + ":Deux%3a 2", "#DESCRIPTION Deux: 2"])
        self.assertEqual(self.read(mix).splitlines()[3:], [
            "#SERVICE " + plain + ":My web TV", "#DESCRIPTION My web TV", "#SERVICE " + SECRET, "#DESCRIPTION "])

    def test_a_new_list_and_a_deleted_one(self):
        def change(_, wanted):
            wanted.insert(0, {"name": "Été / 2", "hidden": False, "entries": [["userbouquet.fr.tv", 1]]})
            wanted.append({"name": "boxdeck_x", "entries": []})
            wanted.append({"name": "تلفزيون", "entries": []})
        self.save(change, versions=["userbouquet.fr.tv"], deleted=["userbouquet.mix.tv"])
        self.assertEqual(self.files(), ["userbouquet.ete_2.tv", "userbouquet.fr.tv", OWN, "userbouquet.list_boxdeck_x.tv", "userbouquet.list.tv"])
        self.assertFalse(os.path.exists(os.path.join(self.box.dir, "userbouquet.mix.tv")))
        self.assertIn(FR2, self.read("userbouquet.ete_2.tv"))
        self.save(lambda _, wanted: wanted.append({"name": "List", "entries": []}))
        self.assertEqual(self.files()[-1], "userbouquet.list_2.tv")

    def test_a_first_radio_list(self):
        self.save(lambda _, wanted: wanted.append({"name": "Radios", "entries": []}), kind="radio")
        self.assertEqual(self.read("bouquets.radio"), '#NAME Bouquets (RADIO)\n#SERVICE 1:7:2:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.radios.radio" ORDER BY bouquet\n')

    def test_what_changed_meanwhile_is_never_overwritten(self):
        now = self.get("lists")
        opened = self.get("lists/open", file="userbouquet.fr.tv")
        body = {"version": now["version"], "versions": {"userbouquet.fr.tv": opened["version"]}, "deleted": [],
                "lists": [dict({"file": f}, **({"entries": []} if f == "userbouquet.fr.tv" else {})) for f in self.files()]}
        self.write("userbouquet.fr.tv", self.read("userbouquet.fr.tv") + "#SERVICE %s\n" % TV5)
        before = self.read("userbouquet.fr.tv")
        _, data, req = self.call("POST", "lists/save", body)
        self.assertEqual((req.code, data["error"]), (409, lists.CHANGED))
        self.assertEqual(self.read("userbouquet.fr.tv"), before)
        self.write("bouquets.tv", self.read("bouquets.tv") + "\n")
        self.assertEqual(self.call("POST", "lists/save", dict(body, versions={}))[2].code, 409)
        self.assertEqual(lists.backups(), [])

    def test_an_emptied_list_must_have_been_read(self):
        """The entries of a list are replaced only by a page that knows its present version."""
        before = self.read("userbouquet.fr.tv")
        self.save(lambda by, _: by["userbouquet.fr.tv"].update(entries=[]), code=409)
        self.assertEqual(self.read("userbouquet.fr.tv"), before)

    def test_refused_whole(self):
        before = self.read("bouquets.tv")
        self.save(lambda _, wanted: wanted.pop(), code=400)  # neither kept nor deleted
        self.save(lambda by, _: by[OWN].update(name="Mine"), code=400)
        self.save(deleted=[OWN], code=400)
        self.save(lambda by, _: by["userbouquet.mix.tv"].update(name=" "), code=400)
        self.save(lambda by, _: by["userbouquet.mix.tv"].update(entries=[["userbouquet.mix.tv", 9]]), versions=["userbouquet.mix.tv"], code=400)
        self.save(lambda by, _: by["userbouquet.mix.tv"].update(entries=[["userbouquet.fr.tv", 0]]), versions=["userbouquet.mix.tv"], code=400)
        core.controller().busy = lambda: True
        self.save(code=409)
        self.assertEqual(self.read("bouquets.tv"), before)

    def test_other_lines_stay(self):
        self.write("bouquets.tv", self.read("bouquets.tv") + '#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.gone.tv" ORDER BY bouquet\n')
        self.write("userbouquet.mix.tv", "#NAME Mix\n#OTHER x\n#SERVICE %s\n#MORE y\n" % TV5)
        self.save(lambda by, _: by["userbouquet.mix.tv"].update(entries=[["userbouquet.mix.tv", 0]]), versions=["userbouquet.mix.tv"])
        self.assertIn("userbouquet.gone.tv", self.read("bouquets.tv"))
        self.assertEqual(self.read("userbouquet.mix.tv"), "#NAME Mix\n#OTHER x\n#SERVICE %s\n#MORE y\n" % TV5)

    def test_bytes_that_arent_utf8_are_kept(self):
        path = os.path.join(self.box.dir, "userbouquet.mix.tv")
        with open(path, "wb") as f:
            f.write(b"#NAME Mix\n#SERVICE " + TV5.encode() + b"\n#DESCRIPTION T\xe9l\xe9\n")
        self.assertEqual(self.get("lists/open", file="userbouquet.mix.tv")["entries"][0]["name"], "T\ufffdl\ufffd")
        self.save(lambda by, _: by["userbouquet.mix.tv"].update(entries=["New", ["userbouquet.mix.tv", 0]]), versions=["userbouquet.mix.tv"])
        with open(path, "rb") as f:
            self.assertIn(b"T\xe9l\xe9", f.read())


class Elsewhere(Base):
    """What the changes do on the Watch page, in the app and in the IPTV profiles."""

    def test_a_renamed_channel_has_its_new_name(self):
        self.save(lambda by, _: by["userbouquet.fr.tv"].update(entries=[["userbouquet.fr.tv", 1, "Deux"]]), versions=["userbouquet.fr.tv"])
        item = watch.channels("userbouquet.fr.tv")["items"][0]
        self.assertEqual((item["name"], item["ref"], item["available"]), ("Deux", FR2, True))
        self.assertEqual(export._selection(["userbouquet.fr.tv"])[0][2], [(FR2, "Deux")])

    def test_a_hidden_list_is_only_for_the_profiles_that_have_it(self):
        self.save(lambda by, _: by["userbouquet.fr.tv"].update(hidden=True))
        self.assertNotIn("userbouquet.fr.tv", [b["file"] for b in watch.bouquets()["bouquets"]])
        self.assertNotIn("userbouquet.fr.tv", [b["id"] for b in viewers.lists(None)["lists"]])
        profile = {"bouquets": ["userbouquet.fr.tv"], "qualities": ["raw"]}
        self.assertEqual([b["id"] for b in viewers.lists(profile)["lists"]], ["userbouquet.fr.tv"])
        self.assertEqual(min(core.controller().channel_numbers()["userbouquet.mix.tv"].values()), 1)  # the TV doesn't count its channels


class Backups(Base):
    def backed_up(self):
        return self.get("lists/backups")["backups"]

    def test_one_list_alone_comes_back(self):
        fr = self.read("userbouquet.fr.tv")
        self.save(lambda by, _: by["userbouquet.mix.tv"].update(name="Other"), deleted=["userbouquet.fr.tv"])
        (backup,) = self.backed_up()
        data = self.get("lists/backup", id=backup["id"])
        self.assertEqual([(x["file"], x["deleted"], x["channels"]) for x in data["lists"]], [("userbouquet.fr.tv", True, 4), ("userbouquet.mix.tv", False, 1)])
        self.assertEqual(self.call("POST", "lists/restore", {"id": backup["id"], "file": "userbouquet.fr.tv"})[2].code, 200)
        self.assertEqual(self.read("userbouquet.fr.tv"), fr)
        self.assertEqual([(x["file"], x["name"]) for x in self.get("lists")["lists"]][:2], [("userbouquet.fr.tv", "TNT Fr"), ("userbouquet.mix.tv", "Other")])
        self.assertEqual(len(self.backed_up()), 2)  # what it was before coming back

    def test_a_plugins_list_is_said_to_be_one_even_deleted(self):
        self.save(lambda by, _: by["userbouquet.mix.tv"].update(name="Other"), deleted=["userbouquet.fr.tv"])
        with mock.patch.multiple(plugins, _list_names={"fr": {"Extensions/Some"}}, _names_from=plugins._folders()):
            data = self.get("lists/backup", id=self.backed_up()[0]["id"])
        self.assertEqual([(x["file"], x["plugin"]) for x in data["lists"]], [("userbouquet.fr.tv", "Some"), ("userbouquet.mix.tv", "")])

    def test_everything_comes_back_but_the_sources_lists(self):
        before = {f: self.read(f) for f in ("bouquets.tv", "userbouquet.fr.tv", "userbouquet.mix.tv")}
        self.save(lambda _, w: w.insert(0, {"name": "New", "entries": []}), deleted=["userbouquet.fr.tv"])
        self.write(OWN, "#NAME Provider | News\n")
        backup = self.backed_up()[0]
        self.assertEqual(self.call("POST", "lists/restore", {"id": backup["id"]})[2].code, 200)
        self.assertEqual({f: self.read(f) for f in before}, before)
        self.assertEqual(self.read(OWN), "#NAME Provider | News\n")  # as it was read last
        self.assertFalse(os.path.exists(os.path.join(self.box.dir, "userbouquet.new.tv")))

    def test_the_list_of_a_source_removed_since_stays_away(self):
        backup = lists._back_up()
        os.remove(os.path.join(self.box.dir, OWN))
        lists.restore(backup)
        self.assertEqual(self.files(), ["userbouquet.fr.tv", "userbouquet.mix.tv"])
        self.assertEqual(self.call("POST", "lists/restore", {"id": backup, "file": OWN})[2].code, 400)

    def test_the_last_ones_are_kept(self):
        made = []
        for n in range(lists.KEPT + 3):
            with mock.patch.object(lists.time, "strftime", lambda _, n=n: "20261229-2030%02d" % (n // 2)):  # two within a second
                made.append(lists._back_up())
        self.assertEqual([b["id"] for b in lists.backups()], made[:2:-1])

    def test_a_backup_is_for_root_alone_and_ids_lead_nowhere_else(self):
        found = lists._back_up()
        path = os.path.join(self.box.dir, "boxdeck-backup", "lists-%s.zip" % found)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        for bad in ("", "../x", "20200101-000000"):
            self.assertEqual(self.call("GET", "lists/backup", args={"id": bad})[2].code, 400)


if __name__ == "__main__":
    unittest.main()
