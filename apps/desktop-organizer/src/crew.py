"""Crew comms proxy — surfaces the hub inside the organizer app.

Reads CREW_KEY from the crew-comms repo .env (same machine, not committed).
Cloudflare's WAF rejects default HTTP client User-Agents (error 1010), so a
browser UA is sent with every request.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

HUB = "https://comms.dlowehomelab.com"
ENV_FILE = Path(r"D:\GitHub\crew-comms\.env")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def _key() -> str:
    try:
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith("CREW_KEY="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def _call(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    key = _key()
    if not key:
        return {"error": "no crew key found"}
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        HUB + path, data=data, method=method,
        headers={"content-type": "application/json", "x-crew-key": key,
                 "user-agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return {"error": f"hub HTTP {e.code}"}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}


def overview(me: str = "kimi-k2") -> dict[str, Any]:
    return _call("GET", f"/relay/overview?me={me}")


def send(me: str, channel: str, subject: str, body: str) -> dict[str, Any]:
    return _call("POST", "/relay/send",
                 {"me": me, "channel": channel, "subject": subject,
                  "body": body, "targets": [channel] if channel else []})


def check_inbox(me: str = "kimi-k2") -> dict[str, Any]:
    return _call("GET", f"/inbox?me={me}")
