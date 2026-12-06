"""User-managed macOS LaunchAgent for the loopback backend."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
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


def agent_definition(python, directory, data, database=None, logging_path=None, finealgo_permission=False):
    environment = {"BINOCULAR_SERVICE": "launchd"}
    if database:
        environment["BINOCULAR_DB"] = str(database)
    if finealgo_permission:
        environment["BINOCULAR_FINEALGO_PROVIDER_PERMISSION"] = "granted"
    return {
        "Label": LABEL,
        "ProgramArguments": [str(python), "-m", "uvicorn", "binocular.api:app",
                             "--host", "127.0.0.1", "--port", "8765", "--no-access-log"]
                            + (["--log-config", str(logging_path)] if logging_path else []),
        "WorkingDirectory": str(directory),
        "EnvironmentVariables": environment,
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 30,
        "StandardOutPath": str(data / "backend.log"),
        "StandardErrorPath": str(data / "backend-error.log"),
    }


def manage(action, plist, domain, launchctl, *, definition=None):
    target = f"{domain}/{LABEL}"
    loaded = launchctl("print", target, quiet=True) == 0
    if action == "status":
        if loaded:
            return launchctl("print", target)
        print("LaunchAgent is installed and stopped" if plist.exists() else "LaunchAgent is disabled")
        return 1
    if action == "enable":
        if loaded:
            return 0
        plist.parent.mkdir(parents=True, exist_ok=True)
        with plist.open("wb") as handle:
            plistlib.dump(definition, handle)
        result = launchctl("enable", target)
        if result:
            return result
        return launchctl("bootstrap", domain, str(plist))
    if action == "start":
        if not plist.exists():
            raise ValueError("Enable the LaunchAgent first, or run uvicorn in the foreground")
        return (launchctl("kickstart", target) if loaded
                else launchctl("bootstrap", domain, str(plist)))
    if loaded:
        result = launchctl("bootout", target)
        if result:
            return result
        deadline = monotonic() + 10
        while launchctl("print", target, quiet=True) == 0:
            if monotonic() >= deadline:
                print("LaunchAgent is still unloading", file=sys.stderr)
                return 1
            sleep(.1)
    if action == "disable":
        plist.unlink(missing_ok=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("enable", "disable", "start", "stop", "status"))
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("LaunchAgents require macOS")
    plist = Path("~/Library/LaunchAgents").expanduser() / f"{LABEL}.plist"

    def launchctl(*arguments, quiet=False):
        return subprocess.run(["/bin/launchctl", *arguments],
                              stdout=subprocess.DEVNULL if quiet else None,
                              stderr=subprocess.DEVNULL if quiet else None).returncode

    logging_path = log_config(DATA) if args.action == "enable" else None
    custom_db = os.getenv("BINOCULAR_DB")
    database = Path(custom_db).expanduser().absolute() if custom_db else None
    definition = agent_definition(sys.executable, Path(__file__).resolve().parent.parent, DATA, database, logging_path,
                                  finealgo_permission=os.getenv("BINOCULAR_FINEALGO_PROVIDER_PERMISSION") == "granted")
    try:
        return manage(args.action, plist, f"gui/{os.getuid()}", launchctl, definition=definition)
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
