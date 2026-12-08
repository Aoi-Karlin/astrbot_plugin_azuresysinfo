"""Tiny SSH/SFTP helper for the AstrBot deployment host.

Usage:
  python ssh_runner.py run "<command>"
  python ssh_runner.py get <remote_path> <local_path>
  python ssh_runner.py put <local_path> <remote_path>
  python ssh_runner.py putdir <local_dir> <remote_dir>
"""
import os
import sys

import paramiko

HOST = "192.168.1.145"
USER = "Abyss"
PASSWORD = "Wujl20080927"
PORT = 22


def connect():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        HOST,
        port=PORT,
        username=USER,
        password=PASSWORD,
        timeout=20,
        banner_timeout=20,
        auth_timeout=20,
        look_for_keys=False,
        allow_agent=False,
    )
    return client


def decode(raw: bytes) -> str:
    for enc in ("utf-8", "gbk", "cp936"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def run(cmd: str) -> int:
    client = connect()
    try:
        stdin, stdout, stderr = client.exec_command(cmd, timeout=180)
        out = decode(stdout.read())
        err = decode(stderr.read())
        code = stdout.channel.recv_exit_status()
    finally:
        client.close()
    sys.stdout.write(out)
    if err.strip():
        sys.stdout.write("\n[stderr]\n" + err)
    sys.stdout.write(f"\n[exit code: {code}]\n")
    return code


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    action = sys.argv[1]
    if action == "run":
        return run(sys.argv[2])
    client = connect()
    try:
        sftp = client.open_sftp()
        if action == "get":
            sftp.get(sys.argv[2], sys.argv[3])
        elif action == "put":
            sftp.put(sys.argv[2], sys.argv[3])
        elif action == "putdir":
            local, remote = sys.argv[2], sys.argv[3]
            for root, _dirs, files in os.walk(local):
                rel = os.path.relpath(root, local)
                target = remote if rel == "." else remote.rstrip("\\/") + "/" + rel.replace("\\", "/")
                try:
                    sftp.stat(target)
                except IOError:
                    sftp.mkdir(target)
                for name in files:
                    sftp.put(os.path.join(root, name), target.rstrip("/") + "/" + name)
        else:
            print(__doc__)
            return 2
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
