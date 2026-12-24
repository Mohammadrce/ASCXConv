import json
import os
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path

from platformdirs import user_config_path


def config_dir():
    return user_config_path("ASCXConv", appauthor=False)


def _fsync_dir(directory):
    if os.name == "nt":
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        fd = os.open(directory, flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write(path, data, *, overwrite=True, mode=None):
    path = Path(path)
    with tempfile.NamedTemporaryFile(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    ) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            if mode is not None:
                os.chmod(temp, mode & 0o777)
            elif overwrite:
                try:
                    os.chmod(temp, os.stat(path).st_mode & 0o777)
                except FileNotFoundError:
                    pass
            handle.close()
            if overwrite:
                os.replace(temp, path)
            elif os.name == "nt":
                os.rename(temp, path)
            else:
                os.link(temp, path)
            _fsync_dir(path.parent)
        finally:
            handle.close()
            temp.unlink(missing_ok=True)


def _private_opener(path, flags):
    return os.open(path, flags, 0o600)


@contextmanager
def startup_lock(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b", opener=_private_opener) as handle:
        handle.seek(0)
        locked = False
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError as exc:
            raise ValueError(
                "Could not lock startup settings. Check for another ASCXConv process."
            ) from exc
        try:
            yield
        finally:
            if locked:
                try:
                    handle.seek(0)
                    if os.name == "nt":
                        import msvcrt

                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(handle, fcntl.LOCK_UN)
                except OSError:
                    pass


@contextmanager
def startup_locks(paths):
    ordered = sorted(
        {Path(p) for p in paths},
        key=lambda p: (os.path.normcase(str(p)), str(p)),
    )
    with ExitStack() as stack:
        for path in ordered:
            stack.enter_context(startup_lock(path))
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
