import json
import os
import tempfile
from pathlib import Path

DATA = Path("/etc/astrill-gateway")
RUNTIME = Path("/tmp/astrill-gateway")


# Existing installations keep using their configured Astrill DNS until opted in.
PROTECTION = {"quad9": False, "rebind": True, "denied": []}
SECURE_DNS = ("9.9.9.9", "149.112.112.112")


def atomic(path, content):
    mode = "wb" if isinstance(content, bytes) else "w"
    with tempfile.NamedTemporaryFile(mode=mode, prefix=".update-", dir=path.parent, delete=False) as f:
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default
