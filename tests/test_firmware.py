"""Compiles and runs the car's driving code on this PC (skipped if there is no C++ compiler)."""
import glob
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "firmware_test.cpp")
VCVARS = r"C:\Program Files*\Microsoft Visual Studio\*\*\VC\Auxiliary\Build\vcvars64.bat"


def compile_to(exe):
    """Returns None if there is no compiler, else the finished process."""
    for name in ("g++", "clang++"):
        if shutil.which(name):
            return subprocess.run([name, "-std=c++17", "-Wall", "-Wextra", "-O1", SRC, "-o", exe], capture_output=True, text=True)
    bat = next(iter(glob.glob(VCVARS)), None)
    if not bat:
        return None
    cmd = os.path.join(os.path.dirname(exe), "build.cmd")
    with open(cmd, "w") as f:
        f.write(f'@call "{bat}" >nul\n@cl /nologo /std:c++17 /EHsc /W3 /O1 "{SRC}" /Fe:"{exe}" /Fo:"{exe}.obj"\n')
    return subprocess.run(["cmd", "/c", cmd], capture_output=True, text=True, cwd=os.path.dirname(exe))


class DrivingCode(unittest.TestCase):
    def test_version_is_the_same_in_both_places(self):
        with open(os.path.join(os.path.dirname(HERE), "firmware", "car_link_rx", "car_link_rx.ino"), encoding="utf-8") as f:
            text = f.read()
        numbers = [re.search(rf"#define FW_{n} (\d+)", text)[1] for n in ("MAJOR", "MINOR", "PATCH")]
        self.assertEqual(re.search(r'#define FW_VERSION "([\d.]+)"', text)[1], ".".join(numbers))

    def test_on_this_pc(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            exe = os.path.join(tmp, "drive_test.exe")
            built = compile_to(exe)
            if built is None:
                self.skipTest("no C++ compiler")
            self.assertTrue(os.path.exists(exe), built.stdout + built.stderr)
            ran = subprocess.run([exe], capture_output=True, text=True, timeout=30)
            self.assertEqual(ran.returncode, 0, ran.stdout)


if __name__ == "__main__":
    unittest.main()
