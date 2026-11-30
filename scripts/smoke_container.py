"""Verify an image starts without .env or external services and retains its data."""

import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

image = sys.argv[1] if len(sys.argv) > 1 else "pricewatch:source-packs-review"
name = "pricewatch-smoke-" + uuid.uuid4().hex[:10]
volume = name + "-data"


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, stderr=subprocess.STDOUT).strip()


def request(path, token=None, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, headers=headers, data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=5) as response:
        return json.load(response)


def ready():
    for _ in range(60):
        try:
            if request("/readyz")["status"] == "ready":
                return
        except (OSError, TimeoutError):
            pass
        time.sleep(1)
    raise RuntimeError("Container did not become ready")


try:
    docker("volume", "create", volume)
    docker("run", "-d", "--name", name, "-p", "127.0.0.1::8000", "-v", f"{volume}:/app/data",
           "-e", "PW_DATA_DIR=/app/data", "-e", "PW_FRONTEND_DIST=/app/frontend/dist", image)
    port = docker("port", name, "8000/tcp").split(":")[-1]
    base = f"http://127.0.0.1:{port}/api/v1"
    ready()
    status = docker("exec", name, "cat", "/proc/1/status")
    assert re.search(r"Uid:\s+10001\s", status), "Application must run without root"
    logs = docker("logs", name)
    code = re.search(r"Pairing code:\s+([\w-]+)", logs).group(1)
    token = request("/setup/pair", body={"code": code})["token"]
    assert request("/sources", token) == [], "Fresh installs must not seed stores"
    pack = next(p for p in request("/source-packs/bundled", token) if p["id"] == "demo.books")
    request("/source-packs/import", token, {"document": json.dumps(pack)})
    sources = request("/sources", token)
    assert len(sources) == 1 and not sources[0]["enabled"]
    docker("restart", name)
    port = docker("port", name, "8000/tcp").split(":")[-1]
    base = f"http://127.0.0.1:{port}/api/v1"
    ready()
    assert request("/sources", token)[0]["id"] == sources[0]["id"]
    assert request("/source-packs/demo.books/export", token) == pack
    print("Fresh startup, pairing, non-root runtime, pack import/export, and restart persistence passed.")
finally:
    subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["docker", "volume", "rm", volume], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
