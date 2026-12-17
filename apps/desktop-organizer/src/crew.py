"""Crew comms proxy — full cockpit backend for the organizer's Crew page.

Reads CREW_KEY and DAVID_KEY from the crew-comms repo .env (same machine, not
committed). Cloudflare's WAF rejects default HTTP client User-Agents (error
1010), so a browser UA is sent with every request.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

HUB = "https://comms.dlowehomelab.com"
ENV_FILE = Path(r"D:\GitHub\crew-comms\.env")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def _keys() -> tuple[str, str]:
    crew = david = ""
    try:
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith("CREW_KEY="):
                crew = line.split("=", 1)[1].strip()
            elif line.startswith("DAVID_KEY="):
                david = line.split("=", 1)[1].strip()
    except OSError:
        pass
    return crew, david


def _call(method: str, path: str, body: dict[str, Any] | None = None,
          *, david: bool = False) -> dict[str, Any]:
    crew, dk = _keys()
    if not crew:
        return {"error": "no crew key found"}
    headers = {"content-type": "application/json", "x-crew-key": crew,
               "user-agent": UA}
    if david:
        if not dk:
            return {"error": "no david key in crew-comms .env"}
        headers["x-david-key"] = dk
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(HUB + path, data=data, method=method,
                                 headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode()).get("error", "")
        except Exception:  # noqa: BLE001
            detail = ""
        return {"error": f"hub HTTP {e.code}" + (f": {detail}" if detail else "")}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}


def overview(me: str = "kimi-k2") -> dict[str, Any]:
    return _call("GET", f"/relay/overview?me={urllib.parse.quote(me)}")


def send(me: str, targets: list[str], subject: str, body: str,
         thread_id: str | None = None) -> dict[str, Any]:
    # the hub reads `from` (not `me`); send both, extra keys are ignored
    payload: dict[str, Any] = {"from": me, "me": me, "targets": targets,
                               "subject": subject, "body": body}
    if thread_id:
        payload["thread_id"] = thread_id
    return _call("POST", "/relay/send", payload)


def thread(thread_id: str) -> dict[str, Any]:
    return _call("GET", f"/thread/{urllib.parse.quote(thread_id)}")


def channel(name: str, limit: int = 80) -> dict[str, Any]:
    return _call("GET", f"/channel/{urllib.parse.quote(name)}?limit={limit}")


def worklog() -> dict[str, Any]:
    return _call("GET", "/worklog")


def room_action(room: str, action: str, member: str = "", mode: str = "",
                role: str = "") -> dict[str, Any]:
    """join/leave/invite via crew key; mode/stop/start/turn/role/kick via david."""
    room = urllib.parse.quote(room.lower())
    crew_actions = {"join", "leave", "invite", "add", "remove"}
    body: dict[str, Any] = {}
    if action in ("join", "leave"):
        body["me"] = "kimi-k2"
    elif action in ("invite", "add", "remove"):
        body = {"by": "kimi-k2", "member": member} if action == "invite" else \
               {"members": [m.strip() for m in member.split(",") if m.strip()]}
    elif action == "mode":
        body["mode"] = mode
    elif action in ("stop", "start"):
        body = {}
    elif action == "turn":
        body["member"] = member
    elif action == "role":
        body = {"member": member, "role": role}
    elif action == "kick":
        body["member"] = member
    return _call("POST", f"/rooms/{room}/{action}", body or None,
                 david=action not in crew_actions)
