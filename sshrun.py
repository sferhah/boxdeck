"""Run a command on the Novaler receiver over SSH, optionally uploading files first.

Usage:
  python sshrun.py "command"
  python sshrun.py --put LOCAL REMOTE [--put LOCAL REMOTE ...] "command"

Uploaded files get LF line endings. The password is asked for at the prompt
(or read from the SSH_PASS environment variable if it is set). It is never stored.
Host and user default to 192.168.52.184 / root; override with SSH_HOST / SSH_USER.
Needs: python -m pip install --user paramiko
"""
import getpass
import os
import sys

import paramiko

host = os.environ.get("SSH_HOST", "192.168.52.184")
user = os.environ.get("SSH_USER", "root")
password = os.environ.get("SSH_PASS") or getpass.getpass(f"{user}@{host} password: ")

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=password, timeout=10,
          look_for_keys=False, allow_agent=False)

args = sys.argv[1:]
while args and args[0] == "--put":
    with open(args[1], "rb") as src:
        data = src.read()
    if b"\0" not in data:  # text: LF endings for the box; binaries (PNG...) as they are
        data = data.replace(b"\r\n", b"\n")
    sftp = c.open_sftp()
    with sftp.open(args[2], "wb") as f:
        f.write(data)
    sftp.close()
    args = args[3:]

if args:
    _, out, err = c.exec_command(args[0], timeout=1800)
    for line in iter(out.readline, ""):
        sys.stdout.write(line)
        sys.stdout.flush()
    sys.stderr.write(err.read().decode("utf-8", "replace"))
    sys.exit(out.channel.recv_exit_status())
c.close()
