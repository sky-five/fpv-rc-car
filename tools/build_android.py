"""
Build the phone app (RC Car Camera) and put it on the phone.

    python tools/build_android.py              # build/android/rc-car-camera.apk
    python tools/build_android.py --install    # ...and install it over adb (USB or wireless debugging)
    python tools/build_android.py --install --keep-debugging   # also: wireless debugging back on after a restart

Needs only the Android SDK (platform + build-tools) and a JDK, found through ANDROID_HOME and
JAVA_HOME. No Gradle, no libraries. This laptop's own certificate goes into the app, so the phone
trusts it without asking.
"""

import argparse
import glob
import os
import shutil
import subprocess
import sys
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from rccar import certs, netinfo  # noqa: E402

VERSION_CODE, VERSION_NAME = 5, "2.0.2"
MIN_SDK, TARGET_SDK = 29, 36
PACKAGE = "app.rccar.camera"
SRC = os.path.join(REPO, "android")
OUT = os.path.join(REPO, "build", "android")
APK = os.path.join(OUT, "rc-car-camera.apk")
# The usual Android debug key: an update must be signed with the same key as the installed app.
KEYSTORE = os.path.join(os.path.expanduser("~"), ".android", "debug.keystore")


def newest(pattern, what):
    hits = sorted(glob.glob(pattern))
    if not hits:
        sys.exit(f"{what} not found ({pattern}). Set ANDROID_HOME / JAVA_HOME.")
    return hits[-1]


def run(*cmd):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"{os.path.basename(str(cmd[0]))} failed:\n{r.stdout}{r.stderr}")
    return r.stdout


def build(sdk, jdk):
    exe = ".exe" if os.name == "nt" else ""
    tools = newest(os.path.join(sdk, "build-tools", "*"), "Android build-tools")
    jar = os.path.join(newest(os.path.join(sdk, "platforms", "android-*"), "Android platform"), "android.jar")
    java, javac, keytool = (os.path.join(jdk, "bin", n + exe) for n in ("java", "javac", "keytool"))
    aapt2 = os.path.join(tools, "aapt2" + exe)

    shutil.rmtree(OUT, ignore_errors=True)
    for d in ("res/raw", "gen", "classes", "dex"):
        os.makedirs(os.path.join(OUT, d))
    certs.ensure([i.ip for i in netinfo.interfaces() if i.kind in ("lan", "vpn")])
    shutil.copy(certs.CA_CERT, os.path.join(OUT, "res", "raw", "rc_ca.crt"))      # public half only

    res, raw, base = (os.path.join(OUT, n) for n in ("res.zip", "raw.zip", "base.apk"))
    run(aapt2, "compile", "--dir", os.path.join(SRC, "res"), "-o", res)
    run(aapt2, "compile", "--dir", os.path.join(OUT, "res"), "-o", raw)
    run(aapt2, "link", "-I", jar, "--manifest", os.path.join(SRC, "AndroidManifest.xml"),
        "--java", os.path.join(OUT, "gen"), "--min-sdk-version", MIN_SDK, "--target-sdk-version", TARGET_SDK,
        "--version-code", VERSION_CODE, "--version-name", VERSION_NAME, "-o", base, res, raw)
    sources = glob.glob(os.path.join(SRC, "src", "**", "*.java"), recursive=True)
    sources += glob.glob(os.path.join(OUT, "gen", "**", "*.java"), recursive=True)
    run(javac, "-nowarn", "-Xlint:-options", "--release", "11", "-classpath", jar,
        "-d", os.path.join(OUT, "classes"), *sources)
    classes = glob.glob(os.path.join(OUT, "classes", "**", "*.class"), recursive=True)
    run(java, "-cp", os.path.join(tools, "lib", "d8.jar"), "com.android.tools.r8.D8", "--release",
        "--min-api", MIN_SDK, "--lib", jar, "--output", os.path.join(OUT, "dex"), *classes)
    with zipfile.ZipFile(base, "a", zipfile.ZIP_DEFLATED) as z:
        z.write(os.path.join(OUT, "dex", "classes.dex"), "classes.dex")

    if not os.path.exists(KEYSTORE):
        os.makedirs(os.path.dirname(KEYSTORE), exist_ok=True)
        run(keytool, "-genkeypair", "-keystore", KEYSTORE, "-storepass", "android", "-keypass", "android",
            "-alias", "androiddebugkey", "-dname", "CN=Android Debug,O=Android,C=US",
            "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000")
    run(os.path.join(tools, "zipalign" + exe), "-f", "4", base, APK)
    run(java, "-jar", os.path.join(tools, "lib", "apksigner.jar"), "sign", "--ks", KEYSTORE,
        "--ks-pass", "pass:android", APK)
    print(f"Built {os.path.relpath(APK, REPO)} ({os.path.getsize(APK) // 1024} KB)")


def main():
    ap = argparse.ArgumentParser(description="Build the RC Car Camera phone app")
    ap.add_argument("--install", action="store_true", help="install it on the connected phone")
    ap.add_argument("--device", help="adb serial, when more than one phone is connected")
    ap.add_argument("--keep-debugging", action="store_true",
                    help="let the app turn wireless debugging back on after the phone restarts")
    args = ap.parse_args()
    sdk = os.environ.get("ANDROID_HOME", "")
    build(sdk, os.environ.get("JAVA_HOME", ""))
    if args.install:
        adb = [os.path.join(sdk, "platform-tools", "adb")] + (["-s", args.device] if args.device else [])
        run(*adb, "install", "--user", "0", "-r", "-g", APK)     # -g: camera permission already allowed
        if args.keep_debugging:
            run(*adb, "shell", "pm", "grant", PACKAGE, "android.permission.WRITE_SECURE_SETTINGS")
        run(*adb, "shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity")
        print("Installed and opened on the phone.")


if __name__ == "__main__":
    main()
