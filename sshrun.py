"""Run a command on the Novaler receiver over SSH, optionally uploading files first.

Usage:
  python sshrun.py "command"
  python sshrun.py --put LOCAL REMOTE [--put LOCAL REMOTE ...] "command"

Uploaded files get LF line endings.
Logs in with an SSH key if the box has one of yours (BoxDeck's Security screen adds it): the key file
in SSH_KEY if set, else the SSH agent's and those in ~/.ssh that have a .pub file beside them.
Otherwise the password is asked for at the prompt. SSH_PASS, if set, is used instead of all that.
Nothing is stored.
Host and user default to 192.168.52.184 / root; override with SSH_HOST / SSH_USER.
Needs: python -m pip install --user paramiko
"""
import getpass
import glob
import os
import shlex
import sys

import paramiko

host = os.environ.get("SSH_HOST", "192.168.52.184")
user = os.environ.get("SSH_USER", "root")


def connect(**how):
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(host, username=user, timeout=10, look_for_keys=False, **how)
    except BaseException:
        client.close()
        raise
    return client


def key_files():
    if os.environ.get("SSH_KEY"):
        return [os.environ["SSH_KEY"]]
    pubs = sorted(glob.glob(os.path.join(os.path.expanduser("~"), ".ssh", "*.pub")))
    return [p[:-4] for p in pubs if os.path.isfile(p[:-4])]


def log_in():
    if os.environ.get("SSH_PASS"):
        return connect(password=os.environ["SSH_PASS"], allow_agent=False)
    try:
        return connect(key_filename=key_files(), allow_agent=True)
    except paramiko.SSHException:  # no key, none the box knows, or one locked by a passphrase
        return connect(password=getpass.getpass(f"{user}@{host} password: "), allow_agent=False)


def put(data, path):
    try:
        sftp = c.open_sftp()
    except (paramiko.SSHException, EOFError):  # no SFTP server on the box (EGAMI 10.5)
        stdin, out, err = c.exec_command("cat > " + shlex.quote(path))
        stdin.write(data)
        stdin.channel.shutdown_write()
        if out.channel.recv_exit_status():
            sys.exit(f"Could not write {path}: " + err.read().decode("utf-8", "replace"))
        return
    with sftp.open(path, "wb") as f:
        f.write(data)
    sftp.close()


c = log_in()

args = sys.argv[1:]
while args and args[0] == "--put":
    with open(args[1], "rb") as src:
        data = src.read()
    if b"\0" not in data:  # text: LF endings for the box; binaries (PNG...) as they are
        data = data.replace(b"\r\n", b"\n")
    put(data, args[2])
    args = args[3:]

if args:
    _, out, err = c.exec_command(args[0], timeout=1800)
    for line in iter(out.readline, ""):
        sys.stdout.write(line)
        sys.stdout.flush()
    sys.stderr.write(err.read().decode("utf-8", "replace"))
    sys.exit(out.channel.recv_exit_status())
c.close()
