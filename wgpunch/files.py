"""JSON files holding tokens or state: written atomically, readable by the owner only."""
import json
import os
import tempfile
import time


def patiently(work):
    """Windows refuses to open or replace a file for the moment in which another thread has it."""
    for _ in range(40):
        try:
            return work()
        except PermissionError:
            if os.name != "nt":
                raise
            time.sleep(0.025)
    return work()


def load(path, default=None):
    def read():
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    try:
        return patiently(read)
    except FileNotFoundError:
        if default is None:
            raise
        return default


def save(path, data):
    path = os.path.abspath(path)
    fd, temp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".wgpunch-", suffix=".tmp")  # mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        patiently(lambda: os.replace(temp, path))
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise
