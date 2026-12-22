"""softcam.py: listing the softcams, reading the active one, switching it as a job, and its API."""
import json
import os
import types
import unittest

from boxstubs import FakeBox, FakeContainer, FakeNav, Request
from TunerSetup import core, softcam, web


class Base(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.box.softcams("None", "oscam-emu", "ncam-emu", "UltraCam", active="None")

    def tearDown(self):
        self.box.close()


class Listing(Base):
    def test_none_first_then_by_name(self):
        self.assertEqual(softcam.softcams(), ["None", "ncam-emu", "oscam-emu", "UltraCam"])

    def test_ignores_other_scripts_and_unsafe_names(self):
        for f in ("cardserver.None", "softcam.with space", "softcam.x;rm"):
            with open(os.path.join(self.box.init_d, f), "w"):
                pass
        self.assertEqual(softcam.softcams(), ["None", "ncam-emu", "oscam-emu", "UltraCam"])

    def test_current_follows_the_link(self):
        self.assertEqual(softcam.current(), "None")
        self.box.point_softcam("oscam-emu")
        self.assertEqual(softcam.current(), "oscam-emu")

    def test_no_link_or_a_plain_file_counts_as_none(self):
        os.remove(os.path.join(self.box.init_d, "softcam"))
        self.assertEqual(softcam.current(), "None")
        with open(os.path.join(self.box.init_d, "softcam"), "w"):
            pass
        self.assertEqual(softcam.current(), "None")


class Switching(Base):
    def test_runs_stop_link_start(self):
        job = softcam.switch("oscam-emu")
        link = os.path.join(self.box.init_d, "softcam")
        out = "/tmp/tunersetup-softcam-%d.log" % job.id
        self.assertEqual(FakeContainer.last.command,
                         "(sh %s stop; ln -sfn softcam.oscam-emu %s && sh %s start) >%s 2>&1 </dev/null; "
                         "rc=$?; cat %s; rm -f %s; exit $rc" % (link, link, link, out, out, out))
        self.assertEqual((job.kind, job.state, job.params), ("softcam", "running", {"from": "None", "to": "oscam-emu"}))

    def test_done_when_the_link_moved_and_the_script_succeeded(self):
        job = softcam.switch("oscam-emu")
        FakeContainer.last.output(b"Starting Softcam service oscam-emu: OK\nleft")
        self.box.point_softcam("oscam-emu")
        FakeContainer.last.closed(0)
        self.assertEqual(job.state, "done")
        self.assertTrue(any(line.endswith("Starting Softcam service oscam-emu: OK") for line in job.log))
        self.assertTrue(any(line.endswith(" left") for line in job.log), "output without a final line end is kept")
        self.assertEqual(job.message, "Softcam: oscam-emu")
        self.assertIsNone(softcam._active)

    def test_error_when_the_start_script_fails(self):
        job = softcam.switch("UltraCam")
        self.box.point_softcam("UltraCam")  # chosen, but its program is missing
        FakeContainer.last.closed(1)
        self.assertEqual(job.state, "error")
        self.assertIn("UltraCam did not start", job.message)

    def test_error_when_the_link_did_not_move(self):
        job = softcam.switch("oscam-emu")
        FakeContainer.last.closed(0)
        self.assertEqual(job.state, "error")
        self.assertIn("still None", job.message)

    def test_switching_back_to_none(self):
        self.box.point_softcam("oscam-emu")
        job = softcam.switch("None")
        self.box.point_softcam("None")
        FakeContainer.last.closed(0)
        self.assertEqual((job.state, job.message), ("done", "Softcam: none"))

    def test_a_softcam_running_inside_its_start_script_counts_as_switched(self):
        # UltraCam's script runs the program in the foreground: the script never ends. After the
        # wait the switch is done (the link moved), and nothing is killed: that would kill the softcam.
        job = softcam.switch("UltraCam")
        container = FakeContainer.last
        self.box.point_softcam("UltraCam")
        softcam._active.output = os.path.join(self.box.dir, "out.log")  # what the script wrote so far
        with open(softcam._active.output, "wb") as f:
            f.write(b"ultracam 1.0 started\n")
        softcam._active._waited()
        self.assertEqual(job.state, "done")
        self.assertIn("UltraCam (its start script keeps running", job.message)
        self.assertTrue(any(line.endswith("ultracam 1.0 started") for line in job.log))
        self.assertFalse(container.killed)
        self.assertIn(container, softcam._abandoned, "kept, since dropping a container kills it too")
        self.assertIsNone(softcam._active)
        container.output(b"late output\n")
        container.closed(0)  # the script ending later changes nothing
        self.assertEqual(job.state, "done")
        self.assertFalse(any("late output" in line for line in job.log))
        softcam.switch("oscam-emu")  # and the next switch can start

    def test_a_stop_script_that_never_ends_is_an_error(self):
        job = softcam.switch("oscam-emu")  # the link never moved
        softcam._active._waited()
        self.assertEqual(job.state, "error")
        self.assertIn("still None (the stop script of None did not end)", job.message)

    def test_unknown_names_are_refused(self):
        for name in ("CCcam", "../../bin/sh", "x;rm -rf /", None, 5):
            with self.assertRaises(ValueError, msg=name):
                softcam.switch(name)
        self.assertIsNone(core.controller().job)

    def test_cannot_be_cancelled(self):
        job = softcam.switch("oscam-emu")
        self.assertFalse(core.controller().cancel())
        self.assertEqual(job.state, "running")

    def test_refused_while_busy_or_recording(self):
        softcam.switch("oscam-emu")
        with self.assertRaises(core.Busy):
            softcam.switch("ncam-emu")
        FakeContainer.last.closed(0)
        recording = types.SimpleNamespace(isRecording=lambda: True)
        old, FakeNav.RecordTimer = FakeNav.RecordTimer, recording
        try:
            with self.assertRaisesRegex(core.Busy, "recording"):
                softcam.switch("ncam-emu")
        finally:
            FakeNav.RecordTimer = old


class Api(Base):
    def call(self, method, body=None):
        req = Request(method, body=json.dumps(body).encode() if body is not None else b"", postpath=["softcam"])
        data = json.loads(web.Api().render(req))
        return req, data

    def test_get_lists_and_shows_the_active_one(self):
        self.box.point_softcam("ncam-emu")
        req, data = self.call("GET")
        self.assertEqual((req.code, data), (200, {"current": "ncam-emu", "softcams": ["None", "ncam-emu", "oscam-emu", "UltraCam"]}))

    def test_post_starts_the_switch(self):
        req, data = self.call("POST", {"name": "oscam-emu"})
        self.assertEqual(req.code, 200)
        self.assertEqual((data["job"]["kind"], data["job"]["state"]), ("softcam", "running"))

    def test_post_unknown_is_400_and_busy_is_409(self):
        self.assertEqual(self.call("POST", {"name": "nope"})[0].code, 400)
        self.assertEqual(self.call("POST", {})[0].code, 400)
        self.call("POST", {"name": "oscam-emu"})
        req, data = self.call("POST", {"name": "ncam-emu"})
        self.assertEqual(req.code, 409)
        self.assertIn("softcam", data["error"])


if __name__ == "__main__":
    unittest.main()
