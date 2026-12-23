"""sshkeys.py: the SSH keys of the Security screen (~root/.ssh/authorized_keys)."""
import base64
import json
import os
import stat
import struct
import unittest
from unittest import mock

from boxstubs import ROOT_PASSWORD, FakeBox, Request
from BoxDeck import auth, sshkeys, web


def line(kind, *fields, name=""):
    blob = b"".join(struct.pack(">I", len(f)) + f for f in (kind.encode(),) + fields)
    return ("%s %s %s" % (kind, base64.b64encode(blob).decode(), name)).strip()


ED = line("ssh-ed25519", bytes(range(32)), name="me@laptop")
ED2 = line("ssh-ed25519", bytes(range(1, 33)), name="phone")
RSA = line("ssh-rsa", b"\x01\x00\x01", b"\x00" + b"\xc1" * 256)
EC = line("ecdsa-sha2-nistp256", b"nistp256", b"\x04" + b"\x07" * 64)


class Parse(unittest.TestCase):
    def test_public_keys(self):
        for text, kind, name in ((ED, "ssh-ed25519", "me@laptop"), ("\n" + RSA + "\r\n", "ssh-rsa", ""), (EC, "ecdsa-sha2-nistp256", "")):
            got = sshkeys.parse(text)
            self.assertEqual((got[0], got[2]), (kind, name))

    def test_what_is_refused(self):
        words = ED.split()
        for text, why in (("", "one public key"), ("hello world", "Not a public key"), (ED + "\n" + ED2, "one public key"),
                          ("-----BEGIN OPENSSH PRIVATE KEY-----\nabc", "private key"), ("PuTTY-User-Key-File-3: x", "private key"),
                          ("---- BEGIN SSH2 PUBLIC KEY ----\nx", "OpenSSH"), (" ".join((words[0], words[1][:-8])), "incomplete"),
                          (words[0] + " !!!!", "incomplete"), ("ssh-rsa " + words[1], "incomplete"),
                          ('command="x" ' + ED, "Not a public key"),
                          (line("ssh-rsa", b"\x03", b"\xc1" * 128), "too short"), ("ssh-dss AAAA", "Not a public key")):
            with self.assertRaises(ValueError, msg=text) as e:
                sshkeys.parse(text)
            self.assertIn(why, str(e.exception), text)


class Keys(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        p = mock.patch.object(sshkeys, "SSH_DIR", os.path.join(self.box.dir, "home", ".ssh"))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.box.close)

    def post(self, body, **kw):
        req = Request("POST", body=json.dumps(body).encode(), postpath=["security", "keys"], **kw)
        data = json.loads(web.Api().render(req))
        return req.code, data

    def file(self):
        with open(sshkeys._path(), encoding="utf-8") as f:
            return f.read()

    def test_add_list_remove(self):
        self.assertEqual(sshkeys.keys(), [])
        code, data = self.post({"add": ED, "password": ROOT_PASSWORD})
        self.assertEqual(code, 200)
        self.post({"add": ED2, "password": ROOT_PASSWORD})
        self.assertEqual([(k["type"], k["name"]) for k in sshkeys.keys()], [("ssh-ed25519", "me@laptop"), ("ssh-ed25519", "phone")])
        self.assertEqual(self.file(), ED + "\n" + ED2 + "\n")
        self.assertEqual(self.post({"add": ED.replace("me@laptop", "again"), "password": ROOT_PASSWORD})[0], 400)
        code, data = self.post({"remove": data["ssh_keys"][0]["fingerprint"], "password": ROOT_PASSWORD})
        self.assertEqual((code, [k["name"] for k in data["ssh_keys"]]), (200, ["phone"]))
        self.assertEqual(self.post({"remove": "SHA256:nope", "password": ROOT_PASSWORD})[0], 400)
        self.assertEqual(self.file(), ED2 + "\n")

    def test_the_password_is_always_needed(self):
        for body in ({"add": ED}, {"add": ED, "password": "wrong"}):
            self.assertEqual(self.post(body)[0], 403)
        cookies = {}
        req = Request("POST", body=json.dumps({"password": ROOT_PASSWORD}).encode(), postpath=["login"])
        web.Api().render(req)
        cookies.update(req.cookies_in)
        self.assertEqual(self.post({"add": ED}, cookies=cookies)[0], 403)  # logged in isn't enough
        self.assertFalse(os.path.exists(sshkeys._path()))
        for field in ("", "$y$other"):  # none yet, or one BoxDeck can't check
            with open(auth.SHADOW, "w") as f:
                f.write("root:%s:1:::::\n" % field)
            self.assertEqual(self.post({"add": ED, "password": ""})[0], 400)
        self.assertFalse(os.path.exists(sshkeys._path()))

    def test_hand_written_lines_are_kept(self):
        os.makedirs(sshkeys.SSH_DIR)
        mine = '# my keys\nssh-dss AAAAold x\ncommand="ls -l" %s\n' % ED
        with open(sshkeys._path(), "w", newline="") as f:
            f.write(mine.rstrip("\n"))  # no newline at the end
        self.assertEqual([k["name"] for k in sshkeys.keys()], ["me@laptop"])
        sshkeys.add(ED2)
        self.assertEqual(self.file(), mine + ED2 + "\n")
        sshkeys.remove(sshkeys.keys()[0]["fingerprint"])
        self.assertEqual(self.file(), "# my keys\nssh-dss AAAAold x\n" + ED2 + "\n")

    def test_a_failed_write_keeps_the_file(self):
        sshkeys.add(ED)
        with mock.patch.object(sshkeys.os, "replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            sshkeys.add(ED2)
        self.assertEqual(self.file(), ED + "\n")
        self.assertEqual(os.listdir(sshkeys.SSH_DIR), ["authorized_keys"])

    def test_rights_dropbear_accepts(self):
        os.makedirs(sshkeys.SSH_DIR)
        home, changed = os.path.dirname(sshkeys.SSH_DIR), []
        with mock.patch.object(sshkeys.os, "stat", return_value=mock.Mock(st_mode=stat.S_IFDIR | 0o777)), \
                mock.patch.object(sshkeys.os, "chmod", lambda p, m: changed.append((p, m))):
            sshkeys.add(ED)
        self.assertEqual(changed, [(home, 0o755), (sshkeys.SSH_DIR, 0o755)])

    def test_from_outside_it_needs_the_login_first(self):
        req = Request("POST", postpath=["security", "keys"], client="203.0.113.7", secure=True)
        self.assertEqual(web.guard(b"api", req, "/").why, "login")


if __name__ == "__main__":
    unittest.main()
