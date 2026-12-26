"""The portable Windows app: the same program as on Linux, started from its folder. Everything it keeps is in
data\\ next to the program, and only this computer can reach it.

  python -m switch_overview.winapp [--data DIR] [--port N] [--no-browser] [--setup | --stop]

AVSwitch.exe (tools/winlauncher) runs it with pythonw.exe: no window. Then the logs in data\\logs\\ are all there is to see, a failed start
also says so in a message box, and --stop ends it.
"""
from __future__ import annotations

import argparse
import getpass
import logging
import logging.handlers
import signal
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

import yaml

from . import __main__ as cli
from . import auth, clients, portable, settings, winport

ADMIN, PORT = "admin", 8443
PASSWORD_MIN = 4                         # only this computer reaches the app, and it is often set up for a day
HOSTS = ["127.0.0.1", "localhost"]       # any other Host header is refused: a web page cannot reach the app by DNS rebinding


def write_config(data: Path, port: int) -> Path:
    """The first start's config.yaml; one that is there is left as it is."""
    path = data / "config.yaml"
    if not path.exists():
        path.write_text(yaml.safe_dump({
            "database": str(data / "data.db"), "admins": [ADMIN],
            "auth": {"htpasswd": str(data / "htpasswd"), "otp": "optional", "password_min": PASSWORD_MIN},
            "web": {"listen": "127.0.0.1", "port": port, "secure_cookies": False, "allowed_clients": ["127.0.0.1"],
                    "tls": {"mode": "off"}}}), encoding="utf-8")
    return path


def first_password(htpasswd: Path, ask=getpass.getpass) -> None:
    if htpasswd.exists():
        return
    print(f"First start: choose the password of the user '{ADMIN}' (at least {PASSWORD_MIN} characters).")
    while True:
        first = ask("Password: ")
        if len(first) < PASSWORD_MIN:
            print("Too short.")
        elif ask("Again: ") != first:
            print("The two differ.")
        else:
            auth.set_htpasswd_user(str(htpasswd), ADMIN, first)
            return


def listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def open_when_up(url: str, port: int) -> None:
    for _ in range(120):
        if listening(port):
            webbrowser.open(url)
            return
        time.sleep(0.5)


def log_folder(data: Path) -> Path:
    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    if (old := data / "app.log").exists() and not (logs / "app.log").exists():      # where the first prototype wrote
        old.replace(logs / "app.log")
    return logs


def log_to(path: Path) -> None:
    """There is no logrotate here: the program keeps the file small itself."""
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter(cli.LOG_FORMAT))
    logging.getLogger().addHandler(handler)


def worth_writing(record: logging.LogRecord) -> bool:
    """Of the web requests only the failed ones: the open page asks every few seconds, each would be a disk write."""
    status = record.args[-1] if isinstance(record.args, tuple) and record.args else None
    return not (isinstance(status, int) and status < 400)


def stop_when_asked(flag: Path) -> None:
    while not flag.exists():
        time.sleep(1)
    flag.unlink(missing_ok=True)
    signal.raise_signal(signal.SIGINT)          # as Ctrl+C: the web server shuts down in order


def daily_backups(cfg, config_path: str) -> None:
    while True:
        time.sleep(60)
        portable.backup_if_due(cfg, config_path)
        time.sleep(3540)


def stop(data: Path, port: int, wait_s: float = 20) -> int:
    if not listening(port):
        print("The app is not running.")
        return 0
    (data / "stop").touch()
    until = time.monotonic() + wait_s
    while listening(port):
        if time.monotonic() > until:
            (data / "stop").unlink(missing_ok=True)
            print("The app did not stop.")
            return 1
        time.sleep(0.5)
    print("Stopped.")
    return 0


def tell(text: str) -> None:
    """A message for somebody who sees no window."""
    print(text)
    if winport.WINDOWS and windowless:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "AV Switch Management System", 0x10)


windowless = False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="switch_overview.winapp")
    ap.add_argument("--data", type=Path, default=Path(__file__).resolve().parents[2] / "data")
    ap.add_argument("--port", type=int, default=PORT, help="used at the first start")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--setup", action="store_true", help="only ask for the first password")
    ap.add_argument("--stop", action="store_true", help="end the running app")
    args = ap.parse_args(argv)
    winport.portable, auth.PASSWORD_FLOOR = True, PASSWORD_MIN
    data = args.data.resolve()
    data.mkdir(parents=True, exist_ok=True)
    config_path = write_config(data, args.port)
    port = (yaml.safe_load(config_path.read_text(encoding="utf-8")).get("web") or {}).get("port", PORT)
    url = f"http://127.0.0.1:{port}/"
    if args.stop:
        return stop(data, port)
    if args.setup:
        if winport.WINDOWS:          # started by AVSwitch.exe, output goes nowhere: write to the new window itself
            sys.stdout = sys.stderr = open("CONOUT$", "w", encoding="utf-8", buffering=1)
        try:
            first_password(data / "htpasswd")
        except (KeyboardInterrupt, EOFError):
            return 1
        return 0
    logs = log_folder(data)
    global windowless
    windowless = sys.stderr is None or Path(sys.executable).stem.lower() == "pythonw"
    if windowless:                                   # what would have been in the window: crashes, above all
        sys.stdout = sys.stderr = open(logs / "console.log", "w", encoding="utf-8", buffering=1)
    if listening(port):                              # started a second time: show the one that runs
        if not args.no_browser:
            webbrowser.open(url)
        return 0
    if not (data / "htpasswd").exists():
        tell("No password yet: start the app with AVSwitch.exe.")
        return 1
    (data / "stop").unlink(missing_ok=True)
    clients.OUI_FILES = (*clients.OUI_FILES, str(data / "oui.txt"))      # vendor names, if the list is put there
    logging.basicConfig(level="INFO", format=cli.LOG_FORMAT, handlers=[] if windowless else None)
    logging.getLogger().setLevel("INFO")
    log_to(logs / "app.log")
    logging.getLogger("uvicorn.access").addFilter(worth_writing)
    try:
        portable.clean_up(data)
        portable.apply_import(data)
        cfg = settings.load(str(config_path))
        cfg.config_path = str(config_path)
        threading.Thread(target=daily_backups, args=(cfg, str(config_path)), daemon=True).start()
        threading.Thread(target=stop_when_asked, args=(data / "stop",), daemon=True).start()
        if not args.no_browser:
            threading.Thread(target=open_when_up, args=(url, port), daemon=True).start()
        print(f"Open {url}")
        return cli.cmd_serve(cfg, argparse.Namespace(config=str(config_path), log_file=None,
                                                     log_level="info", allowed_hosts=HOSTS))
    except KeyboardInterrupt:                        # the server has shut down and passes Ctrl+C on
        return 0
    except Exception as exc:
        logging.getLogger("switch_overview").exception("the app stopped with an error")
        tell(f"The app stopped with an error:\n{exc}\n\nDetails: {logs / 'app.log'}")
        return 1

if __name__ == "__main__":
    sys.exit(main())
