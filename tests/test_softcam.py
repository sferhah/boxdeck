"""softcam.py: listing the softcams, reading the active one, switching it as a job (steps, progress,
abort), and its API. The tests play the start scripts' part: they write what a script prints to its
output file, move the link as `ln` would, and end the command with FakeContainer.closed()."""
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

    def prints(self, text):
        """What the running scripts print, then a timer tick reading it."""
        with open(softcam._active.output, "ab") as f:
            f.write(text.encode())
        softcam._active._tick()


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


class Command(unittest.TestCase):
    def test_marks_each_step_and_checks_for_an_abort_between_them(self):
        link = os.path.join(softcam.INIT_DIR, "softcam")
        self.assertEqual(softcam.command("oscam-emu", "/tmp/out", "/tmp/abort"),
                         "(echo @stop; {end} sh {l} stop; [ -e /tmp/abort ] && exit 130; echo @link; "
                         "ln -sfn softcam.oscam-emu {l} || exit 1; [ -e /tmp/abort ] && exit 130; "
                         "echo @start; sh {l} start) >/tmp/out 2>&1 </dev/null".format(
                             l=link, end=softcam._end_start_scripts(link)))

    def test_first_ends_start_scripts_left_running_by_earlier_switches(self):
        # only shells running exactly "sh LINK start", and before the old softcam is stopped
        link = os.path.join(softcam.INIT_DIR, "softcam")
        end = softcam._end_start_scripts(link)
        self.assertEqual(end, 'for p in $(pidof sh); do case "$(tr \'\\0\' \' \' </proc/$p/cmdline 2>/dev/null)" in '
                              '"sh %s start ") kill -9 $p;; esac; done;' % link)
        cmd = softcam.command("oscam-emu", "/tmp/out")
        self.assertLess(cmd.index(end), cmd.index("sh %s stop" % link))

    def test_going_back_has_no_checkpoints(self):
        self.assertNotIn("abort", softcam.command("oscam-emu", "/tmp/out"))


class Switching(Base):
    def test_steps_and_progress_follow_the_scripts_output(self):
        job = softcam.switch("oscam-emu")
        self.assertEqual(FakeContainer.last.command,
                         softcam.command("oscam-emu", softcam._active.output, softcam._active.flag))
        self.assertEqual((job.kind, job.state, job.params), ("softcam", "running", {"from": "None", "to": "oscam-emu"}))
        self.prints("@stop\n")
        self.assertEqual((job.result["step"], job.progress, job.message), ("stop", 5, "Stopping no softcam"))
        self.assertTrue(job.result["abortable"])
        self.prints("Stopping Softcam service: OK\n@link\n")
        self.assertEqual((job.result["step"], job.progress), ("link", 40))
        self.assertEqual(job.message, "Pointing the softcam link to oscam-emu")
        self.prints("@start\nStarting Softcam service oscam-emu: ")  # no line end yet
        self.assertEqual(job.result["step"], "start")
        self.assertTrue(50 <= job.progress < 95)
        self.assertEqual(job.message, "Starting oscam-emu")
        self.box.point_softcam("oscam-emu")
        output = softcam._active.output
        FakeContainer.last.closed(0)
        self.assertEqual((job.state, job.progress, job.message), ("done", 100, "Softcam: oscam-emu"))
        self.assertFalse(job.result["abortable"])
        logged = [line[9:] for line in job.log]  # without the time
        self.assertIn("Stopping Softcam service: OK", logged)
        self.assertIn("Starting Softcam service oscam-emu:", logged, "the last line, without its line end, too")
        self.assertFalse([line for line in logged if line.startswith("@")], "markers are not logged")
        self.assertFalse(os.path.exists(output), "the output file is removed")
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
        self.assertEqual((job.state, job.message), ("error", "The softcam could not be changed: still no softcam"))

    def test_switching_back_to_none(self):
        self.box.point_softcam("oscam-emu")
        job = softcam.switch("None")
        self.box.point_softcam("None")
        FakeContainer.last.closed(0)
        self.assertEqual((job.state, job.message), ("done", "Softcam: no softcam"))

    def test_a_softcam_running_inside_its_start_script_counts_as_switched(self):
        # UltraCam's script runs the program in the foreground: the script never ends. After the
        # wait the switch is done (the link moved), and nothing is killed: that would kill the softcam.
        job = softcam.switch("UltraCam")
        container = FakeContainer.last
        self.box.point_softcam("UltraCam")
        self.prints("@stop\n@link\n@start\nultracam 1.0 started\n")
        softcam.WAIT_MS = 0
        softcam._active._tick()
        self.assertEqual(job.state, "done")
        self.assertIn("UltraCam (its start script keeps running", job.message)
        self.assertTrue(any(line.endswith("ultracam 1.0 started") for line in job.log))
        self.assertFalse(container.killed)
        self.assertIn(container, softcam._abandoned, "kept, since dropping a container kills it too")
        self.assertIsNone(softcam._active)
        container.closed(0)  # the script ending later changes nothing
        self.assertEqual(job.state, "done")
        softcam.switch("oscam-emu")  # and the next switch can start

    def test_a_stop_script_that_never_ends_is_an_error(self):
        job = softcam.switch("oscam-emu")  # the link never moved
        softcam.WAIT_MS = 0
        softcam._active._tick()
        self.assertEqual(job.state, "error")
        self.assertIn("still no softcam (the stop script of no softcam did not end)", job.message)

    def test_unknown_names_are_refused(self):
        for name in ("CCcam", "../../bin/sh", "x;rm -rf /", None, 5):
            with self.assertRaises(ValueError, msg=name):
                softcam.switch(name)
        self.assertIsNone(core.controller().job)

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


class Abort(Base):
    def setUp(self):
        super().setUp()
        self.box.point_softcam("oscam-emu")
        self.job = softcam.switch("ncam-emu")
        self.first = FakeContainer.last

    def test_during_stop_the_script_ends_at_the_checkpoint_then_goes_back(self):
        self.prints("@stop\n")
        switch = softcam._active
        self.assertTrue(core.controller().cancel())
        self.assertTrue(os.path.exists(switch.flag), "the script checks for this file between steps")
        self.assertFalse(self.job.result["abortable"])
        self.assertIn("abort asked: going back to oscam-emu once this step ends", self.job.message)
        self.first.closed(softcam.ABORTED)  # the script stopped at the checkpoint after stop
        self.assertFalse(os.path.exists(switch.flag))
        back = FakeContainer.last
        self.assertIsNot(back, self.first)
        self.assertEqual(back.command, softcam.command("oscam-emu", softcam._active.output))
        self.prints("@stop\n")
        self.assertTrue(self.job.result["rollback"])
        self.assertTrue(self.job.message.startswith("Aborted, going back: stopping"))
        self.assertFalse(core.controller().cancel(), "going back can't be aborted")
        back.closed(0)
        self.assertEqual((self.job.state, self.job.message), ("cancelled", "Aborted: back to oscam-emu"))
        self.assertFalse(self.first.killed)

    def test_during_start_the_start_finishes_first(self):
        self.box.point_softcam("ncam-emu")
        self.prints("@stop\n@link\n@start\n")
        self.assertTrue(softcam.abort())
        self.assertFalse(softcam.abort(), "once is enough")
        self.assertIs(FakeContainer.last, self.first, "nothing more runs while the start is under way")
        softcam.WAIT_MS = 0  # ncam-emu's start never ends, like UltraCam's
        softcam._active._tick()
        self.assertFalse(self.first.killed)
        back = FakeContainer.last
        self.assertIsNot(back, self.first)
        self.box.point_softcam("oscam-emu")
        back.closed(0)
        self.assertEqual((self.job.state, self.job.message), ("cancelled", "Aborted: back to oscam-emu"))

    def test_error_if_going_back_fails(self):
        softcam.abort()
        self.first.closed(softcam.ABORTED)
        FakeContainer.last.closed(1)  # the link stayed on oscam-emu but its start failed
        self.assertEqual(self.job.state, "error")
        self.assertIn("going back to oscam-emu failed: the softcam is now oscam-emu", self.job.message)

    def test_nothing_to_abort_once_finished(self):
        self.box.point_softcam("ncam-emu")
        self.first.closed(0)
        self.assertFalse(softcam.abort())
        self.assertFalse(core.controller().cancel())


class Api(Base):
    def call(self, method, body=None, path="softcam"):
        req = Request(method, body=json.dumps(body).encode() if body is not None else b"", postpath=[path])
        data = json.loads(web.Api().render(req))
        return req, data

    def test_get_lists_and_shows_the_active_one(self):
        self.box.point_softcam("ncam-emu")
        req, data = self.call("GET")
        self.assertEqual((req.code, data), (200, {"current": "ncam-emu", "softcams": ["None", "ncam-emu", "oscam-emu", "UltraCam"]}))

    def test_post_starts_the_switch_and_cancel_aborts_it(self):
        req, data = self.call("POST", {"name": "oscam-emu"})
        self.assertEqual(req.code, 200)
        self.assertEqual((data["job"]["kind"], data["job"]["state"]), ("softcam", "running"))
        self.assertEqual(data["job"]["result"], {"step": "stop", "rollback": False, "abortable": True})
        self.assertEqual(self.call("POST", {}, "cancel")[1], {"cancelled": True})

    def test_post_unknown_is_400_and_busy_is_409(self):
        self.assertEqual(self.call("POST", {"name": "nope"})[0].code, 400)
        self.assertEqual(self.call("POST", {})[0].code, 400)
        self.call("POST", {"name": "oscam-emu"})
        req, data = self.call("POST", {"name": "ncam-emu"})
        self.assertEqual(req.code, 409)
        self.assertIn("softcam", data["error"])


if __name__ == "__main__":
    unittest.main()
