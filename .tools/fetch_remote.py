"""List remote dirs / fetch remote files over SFTP (read-only inspection)."""
import os
import sys

import paramiko

HOST, USER, PASSWORD = "192.168.1.145", "Abyss", "Wujl20080927"
ROOT = r"D:\Astrbot-4.6.1"
LOCAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "remote")


def main():
    action = sys.argv[1]
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PASSWORD, timeout=20,
                   look_for_keys=False, allow_agent=False)
    sftp = client.open_sftp()
    try:
        if action == "ls":
            for path in sys.argv[2:]:
                full = os.path.join(ROOT, path)
                print(f"== {full}")
                try:
                    for a in sorted(sftp.listdir_attr(full), key=lambda x: x.filename):
                        kind = "d" if a.st_mode & 0o040000 else "f"
                        print(f"  {kind} {a.filename} {a.st_size}")
                except IOError as exc:
                    print(f"  !! {exc}")
        elif action == "get":
            os.makedirs(LOCAL, exist_ok=True)
            for rel in sys.argv[2:]:
                src = os.path.join(ROOT, rel)
                dst = os.path.join(LOCAL, rel.replace("\\", "/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                try:
                    sftp.get(src, dst)
                    print(f"ok {rel} -> {dst} ({os.path.getsize(dst)} bytes)")
                except IOError as exc:
                    print(f"!! {rel}: {exc}")
    finally:
        sftp.close()
        client.close()


if __name__ == "__main__":
    main()
