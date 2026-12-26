#!/usr/bin/env python3
"""Builds the portable Windows app as dist/windows/AVSwitch-<version>-windows-x64.zip, on Linux:
the official embeddable Python from python.org, the Windows wheels of requirements.txt, and the program.

  venv/bin/python tools/build_windows.py
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from switch_overview import __version__  # noqa: E402

PYTHON = "3.13.17"
PYTHON_SHA256 = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"                       # of the embeddable package; checked before it is used
EXTRA = ["colorama==0.4.6"]              # needed on Windows only (by click), so not in requirements.txt
OUT = ROOT / "dist" / "windows"

README = """AV Switch Management System - portable Windows app (beta)

1. Unzip into a folder only you can use (not a cloud-synced one).
2. Double-click AVSwitch.exe. It offers to install or update in %LOCALAPPDATA%\\AVSwitch (start menu: AV Switch);
   "No" runs it from the unzipped folder. The first start asks for the password of the user "admin".
3. The browser opens http://127.0.0.1:8443/ . The app runs without a window: its icon is next to the clock
   (right click: Open, Start/Stop, Restart, Quit). Pin AVSwitch.exe to the taskbar if you like.
   Logs: data\\logs\\

Admin > Backup and import: export the setup to one file and import it into the next installation, or back up
to a folder. Server features (users, mail, syslog and trap receivers, updates) are not part of this app.

Everything it keeps is in the folder data\\. To update, unzip the new version anywhere, start its AVSwitch.exe and answer "Yes": the program is replaced, data\\
is kept. To remove it, quit it and delete %LOCALAPPDATA%\\AVSwitch (with the credentials) and the start menu entry.
The data folder holds switch credentials: BitLocker is recommended (optional).
Vendor names need the IEEE list as data\\oui.txt.
"""


def launcher() -> bytes:
    """AVSwitch.exe, built with the local Go (standard library only) from tools/winlauncher."""
    sys.path.insert(0, str(ROOT / "tools" / "winlauncher"))
    import icon
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("main.go", "install.go", "go.mod"):
            shutil.copy(ROOT / "tools" / "winlauncher" / name, tmp)
        Path(tmp, "icon_windows_amd64.syso").write_bytes(icon.syso())
        subprocess.run(["go", "build", "-trimpath", "-ldflags=-H=windowsgui -s -w", "-o", "AVSwitch.exe", "."], cwd=tmp,
                       check=True, env={**os.environ, "GOOS": "windows", "GOARCH": "amd64", "CGO_ENABLED": "0",
                                        "GOFLAGS": "-mod=mod", "GOPROXY": "off"})
        return Path(tmp, "AVSwitch.exe").read_bytes()


def go_license() -> str:
    """The notice of the Go that builds AVSwitch.exe, taken from that installation (Go's own file, or Debian's)."""
    root = subprocess.run(["go", "env", "GOROOT"], check=True, capture_output=True, text=True).stdout.strip()
    own, debian = Path(root, "LICENSE"), Path("/usr/share/doc/golang-go/copyright")
    if own.exists():
        text = own.read_text(encoding="utf-8")
    else:
        part = debian.read_text(encoding="utf-8").split("License: Go\n Copyright")[1].split("SUCH DAMAGE.")[0]
        text = "\n".join("" if line == " ." else line[1:] for line in ("  Copyright" + part + "SUCH DAMAGE.").split("\n")) + "\n"
    return "AVSwitch.exe is built with Go and contains its runtime and standard library.\n\n" + text.lstrip()


def main() -> int:
    cache = OUT / "cache"
    wheels = cache / f"wheels-{PYTHON}"
    shutil.rmtree(wheels, ignore_errors=True)      # a wheel of an older version must not get into the zip
    wheels.mkdir(parents=True)
    embed = cache / f"python-{PYTHON}-embed-amd64.zip"
    if not embed.exists():
        urllib.request.urlretrieve(f"https://www.python.org/ftp/python/{PYTHON}/{embed.name}", embed)
    digest = hashlib.sha256(embed.read_bytes()).hexdigest()
    if digest != PYTHON_SHA256:
        sys.exit(f"{embed.name}: SHA-256 is {digest}, expected {PYTHON_SHA256 or '(none pinned)'}")
    subprocess.run([sys.executable, "-m", "pip", "download", "--quiet", "--dest", str(wheels), "--no-deps",
                    "--only-binary=:all:", "--platform", "win_amd64", "--implementation", "cp",
                    "--python-version", PYTHON, "-r", str(ROOT / "requirements.txt"), *EXTRA], check=True)

    name = f"AVSwitch-{__version__}-windows-x64"
    target = OUT / f"{name}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        def put(path: str, data: bytes | str) -> None:
            out.writestr(f"AVSwitch/{path}", data)

        tag = "python" + "".join(PYTHON.split(".")[:2])
        with zipfile.ZipFile(embed) as z:
            for n in z.namelist():
                if n != f"{tag}._pth":
                    put(f"python/{n}", z.read(n))
        put(f"python/{tag}._pth", f"{tag}.zip\r\n.\r\nLib\\site-packages\r\n..\\app\r\n")   # nothing else is on the path
        for wheel in sorted(wheels.glob("*.whl")):
            with zipfile.ZipFile(wheel) as z:
                for n in z.namelist():
                    put(f"python/Lib/site-packages/{n}", z.read(n))
        files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "switch_overview", "docs/WHATS-NEW.md",
                                "LICENSE"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.split()
        for f in files:
            put(f"app/{f}", (ROOT / f).read_bytes())
        put("AVSwitch.exe", launcher())
        put("app/LICENSE-GO.txt", go_license())      # in app/, so that it is installed too
        put("README.txt", README.replace("\n", "\r\n"))
    sha = hashlib.sha256(target.read_bytes()).hexdigest()
    (OUT / f"{name}.zip.sha256").write_text(f"{sha}  {name}.zip\n")
    print(target, f"{target.stat().st_size / 1e6:.1f} MB", sha)
    return 0


if __name__ == "__main__":
    sys.exit(main())
