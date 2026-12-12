import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from platformdirs import user_config_path


def config_dir():
    return user_config_path("ASCXConv", appauthor=False)


def atomic_write(path, data, *, overwrite=True):
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            if path.exists() and overwrite:
                os.chmod(temp, path.stat().st_mode & 0o777)
            handle.close()
            if overwrite:
                os.replace(temp, path)
            elif os.name == "nt":
                os.rename(temp, path)
            else:
                os.link(temp, path)
        finally:
            handle.close()
            temp.unlink(missing_ok=True)


@contextmanager
def startup_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError(
                "Could not lock startup settings. Check for another ASCXConv process."
            ) from exc
        yield


def preferences():
    path = config_dir() / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict) or data.get("background", "dark") not in (
        "dark",
        "light",
    ):
        raise ValueError(f"Invalid settings in {path}")
    return data


def set_background(value):
    if value not in ("dark", "light"):
        raise ValueError("Background must be dark or light")
    directory = config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    data = preferences()
    data["background"] = value
    atomic_write(
        directory / "settings.json", json.dumps(data, indent=2).encode("utf-8")
    )
