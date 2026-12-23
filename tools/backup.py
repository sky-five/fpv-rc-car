"""
Copy everything that isn't on GitHub to Documents/RC Car backup, so a broken disk isn't the end.

    python tools/backup.py             # or: python tools/backup.py E:/somewhere

It holds WiFi passwords and keys: keep it to yourself (a USB stick in a drawer is ideal).
"""
import glob
import os
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
README = """RC Car backup
=============

car-software.bin      The car's software. To put it back: open the car's page (RC Car > Settings > Car),
                      "Install an update file", and choose this file.
rc-car-camera.apk     The phone app. Copy it to the phone and tap it.
project.zip           The whole project. Also at https://github.com/sky-five/fpv-rc-car
private               WiFi passwords, keys and your settings. Don't share this folder.

New PC: install Python (python.org), unzip project.zip, then copy from "private":
  secrets.h        to  firmware\\car_link_rx\\
  rccar\\*          to  .rccar\\
  debug.keystore   to  C:\\Users\\<you>\\.android\\     (only needed to rebuild the phone app)
and copy rc-car-camera.apk to build\\android\\. Then double-click "RC Car.cmd".
"""


def documents():
    if sys.platform == "win32":
        out = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('MyDocuments')"],
                             capture_output=True, text=True).stdout.strip()
        if out:
            return out
    return os.path.expanduser("~")


def main():
    dest = sys.argv[1] if len(sys.argv) > 1 else os.path.join(documents(), "RC Car backup")
    private = os.path.join(dest, "private")
    os.makedirs(os.path.join(private, "rccar", "certs"), exist_ok=True)
    build = os.path.join(REPO, "build")
    state = os.path.join(REPO, ".rccar")
    todo = [(os.path.join(build, "firmware", "car_link_rx.ino.bin"), os.path.join(dest, "car-software.bin")),
            (os.path.join(build, "android", "rc-car-camera.apk"), os.path.join(dest, "rc-car-camera.apk")),
            (os.path.join(REPO, "firmware", "car_link_rx", "secrets.h"), os.path.join(private, "secrets.h")),
            (os.path.join(os.path.expanduser("~"), ".android", "debug.keystore"), os.path.join(private, "debug.keystore"))]
    todo += [(f, os.path.join(private, "rccar", os.path.relpath(f, state)))
             for f in [os.path.join(state, "settings.json"), os.path.join(state, "car.json")] + glob.glob(os.path.join(state, "certs", "*"))]
    missing = 0
    for src, dst in todo:
        if os.path.exists(src):
            shutil.copy2(src, dst)
        else:
            missing += 1
            print("not there, skipped:", src)
    subprocess.run(["git", "archive", "--format=zip", "-o", os.path.join(dest, "project.zip"), "HEAD"], cwd=REPO, check=True)
    with open(os.path.join(dest, "READ ME.txt"), "w", encoding="utf-8") as f:
        f.write(README)
    print(f"Backup: {dest} ({len(todo) - missing} files + the project)")


if __name__ == "__main__":
    main()
