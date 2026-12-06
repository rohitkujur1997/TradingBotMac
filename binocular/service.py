"""User-managed macOS LaunchAgent for the loopback backend."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
from tempfile import NamedTemporaryFile
from time import monotonic, sleep

LABEL = "com.binocular.trading-terminal"
DATA = Path("~/Library/Application Support/BinocularTradingTerminal").expanduser()


def log_config(directory):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "backend-logging.json"
    config = {"version": 1, "disable_existing_loggers": False,
              "formatters": {"terminal": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
              "handlers": {"rotating": {"class": "logging.handlers.RotatingFileHandler",
                  "filename": str(directory / "backend-runtime.log"), "maxBytes": 5 * 1024 * 1024,
                  "backupCount": 3, "formatter": "terminal", "encoding": "utf-8"}},
              "loggers": {"uvicorn": {"level": "INFO", "handlers": ["rotating"], "propagate": False}},
              "root": {"level": "WARNING", "handlers": ["rotating"]}}
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def agent_definition(python, directory, data, database=None, logging_path=None):
    environment = {"BINOCULAR_SERVICE": "launchd"}
    if database:
        environment["BINOCULAR_DB"] = str(database)
    return {
        "Label": LABEL,
        "ProgramArguments": [str(python), "-m", "uvicorn", "binocular.api:app",
                             "--host", "127.0.0.1", "--port", "8765", "--no-access-log",
                             "--timeout-graceful-shutdown", "5"]
                            + (["--log-config", str(logging_path)] if logging_path else []),
        "WorkingDirectory": str(directory),
        "EnvironmentVariables": environment,
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 30,
        "StandardOutPath": str(data / "backend.log"),
        "StandardErrorPath": str(data / "backend-error.log"),
    }


def replace_plist(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=".binocular-", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def unload(target, launchctl):
    result = launchctl("bootout", target)
    if result:
        return result
    deadline = monotonic() + 15
    while launchctl("print", target, quiet=True) == 0:
        if monotonic() >= deadline:
            print("LaunchAgent is still unloading", file=sys.stderr)
            return 1
        sleep(.1)
    return 0


def manage(action, plist, domain, launchctl, *, definition=None):
    target = f"{domain}/{LABEL}"
    loaded = launchctl("print", target, quiet=True) == 0
    if action == "status":
        if loaded:
            return launchctl("print", target)
        print("LaunchAgent is installed and stopped" if plist.exists() else "LaunchAgent is disabled")
        return 1
    if action in {"enable", "update", "restart"}:
        old_bytes = plist.read_bytes() if plist.exists() else None
        if old_bytes is None and (action != "enable" or loaded):
            raise ValueError("The existing LaunchAgent plist is missing. Stop the service before installing it again.")
        old = plistlib.loads(old_bytes) if old_bytes else {}
        updated = dict(old, **(definition or {}))
        env = dict(old.get("EnvironmentVariables", {}), **updated.get("EnvironmentVariables", {}))
        env.pop("BINOCULAR_FINEALGO_PROVIDER_PERMISSION", None)
        updated["EnvironmentVariables"] = env
        if updated == old and loaded and action != "restart":
            return 0
        if loaded:
            result = unload(target, launchctl)
            if result:
                return result
        try:
            if updated != old:
                replace_plist(plist, plistlib.dumps(updated))
            result = launchctl("enable", target) or launchctl("bootstrap", domain, str(plist))
        except OSError:
            if loaded:
                launchctl("bootstrap", domain, str(plist))
            raise
        if result and old_bytes and updated != old:
            replace_plist(plist, old_bytes)
            if loaded and launchctl("bootstrap", domain, str(plist)):
                print("Previous LaunchAgent plist restored but service did not restart", file=sys.stderr)
        return result
    if action == "start":
        if not plist.exists():
            raise ValueError("Enable the LaunchAgent first, or run uvicorn in the foreground")
        return (launchctl("kickstart", target) if loaded
                else launchctl("bootstrap", domain, str(plist)))
    if loaded:
        result = unload(target, launchctl)
        if result:
            return result
    if action == "disable":
        plist.unlink(missing_ok=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("enable", "update", "restart", "disable", "start", "stop", "status"))
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("LaunchAgents require macOS")
    plist = Path("~/Library/LaunchAgents").expanduser() / f"{LABEL}.plist"

    def launchctl(*arguments, quiet=False):
        return subprocess.run(["/bin/launchctl", *arguments],
                              stdout=subprocess.DEVNULL if quiet else None,
                              stderr=subprocess.DEVNULL if quiet else None).returncode

    updating = args.action in {"enable", "update"}
    logging_path = log_config(DATA) if updating else None
    custom_db = os.getenv("BINOCULAR_DB")
    database = Path(custom_db).expanduser().absolute() if custom_db else None
    definition = agent_definition(sys.executable, Path(__file__).resolve().parent.parent, DATA, database, logging_path) if updating else None
    try:
        return manage(args.action, plist, f"gui/{os.getuid()}", launchctl, definition=definition)
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
