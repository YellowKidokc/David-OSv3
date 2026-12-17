"""Desktop Organizer — River FIS local server.

Stdlib-only HTTP app: serves the river-fis web UI, the JSON API the pages
talk to, generated reports, and the FTS5 search. Default port 8420 matches the
River FIS prototype contract (API_BASE in river-fis-1-scan-pick.html).
"""
from __future__ import annotations

import json
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

APP_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = Path(__file__).resolve().parent
WEB_DIR = APP_DIR / "web"
DATA_DIR = APP_DIR / "data"
DB_PATH = DATA_DIR / "inventory.sqlite"
INDEXES_DIR = DATA_DIR / "indexes"
REPORTS_DIR = DATA_DIR / "reports"
RECEIPTS_DIR = DATA_DIR / "receipts"

sys.path.insert(0, str(SRC_DIR))

from . import applier as applier_mod  # noqa: E402
from . import crew as crew_mod  # noqa: E402
from . import scanner as scanner_mod  # noqa: E402
from . import searchdb  # noqa: E402
from . import sidecar as sidecar_mod  # noqa: E402
from .report import render_report  # noqa: E402

JOB: dict[str, dict] = {}           # scan_id -> progress dict
JOB_LOCK = threading.Lock()


def _json_bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")


def _page(name: str) -> bytes:
    return (WEB_DIR / name).read_bytes()


class Handler(BaseHTTPRequestHandler):
    server_version = "RiverFIS/1.0"

    def log_message(self, fmt, *args):  # quiet console
        pass

    # ---- helpers -------------------------------------------------------
    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, code: int = 200):
        self._send(code, _json_bytes(obj), "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n))
        except ValueError:
            return {}

    # ---- routes --------------------------------------------------------
    def do_GET(self):
        u = urlparse(self.path)
        path, qs = u.path, parse_qs(u.query)
        try:
            if path in ("/", "/scan"):
                self._send(200, _page("scan.html"))
            elif path == "/intel":
                self._send(200, _page("intel.html"))
            elif path == "/search":
                self._send(200, _page("search.html"))
            elif path == "/report":
                sid = qs.get("scan_id", [""])[0]
                latest = sid or self._latest_scan_id()
                if not latest:
                    self._send(404, b"no scans yet")
                    return
                out = REPORTS_DIR / f"report_{latest}.html"
                if not out.exists():
                    render_report(DB_PATH, latest, out)
                self._send(200, out.read_bytes())
            elif path == "/static/river.css":
                self._send(200, (WEB_DIR / "river.css").read_bytes(), "text/css")
            elif path == "/static/intel.css":
                self._send(200, (WEB_DIR / "intel.css").read_bytes(), "text/css")
            elif path == "/static/search.css":
                self._send(200, (WEB_DIR / "search.css").read_bytes(), "text/css")
            elif path == "/api/scans":
                self._send_json(scanner_mod.list_scans(DB_PATH))
            elif path == "/api/scan-status":
                sid = qs.get("scan_id", [""])[0]
                with JOB_LOCK:
                    self._send_json(JOB.get(sid, {"status": "unknown"}))
            elif path == "/api/proposals":
                sid = qs.get("scan_id", [""])[0]
                self._send_json(scanner_mod.proposals(DB_PATH, sid))
            elif path == "/api/search":
                q = qs.get("q", [""])[0]
                limit = int(qs.get("limit", ["50"])[0])
                self._send_json(searchdb.search(INDEXES_DIR, q, limit))
            elif path == "/crew":
                self._send(200, _page("crew.html"))
            elif path == "/api/crew":
                me = qs.get("me", ["kimi-k2"])[0]
                self._send_json(crew_mod.overview(me))
            elif path == "/api/crew-inbox":
                me = qs.get("me", ["kimi-k2"])[0]
                self._send_json(crew_mod.check_inbox(me))
            elif path == "/api/crew-thread":
                self._send_json(crew_mod.thread(qs.get("id", [""])[0]))
            elif path == "/api/crew-channel":
                self._send_json(crew_mod.channel(qs.get("name", [""])[0]))
            elif path == "/api/crew-worklog":
                self._send_json(crew_mod.worklog())
            elif path == "/api/fisdoc":
                p = qs.get("path", [""])[0]
                doc = sidecar_mod.read_sidecar(Path(p)) if p else None
                if doc is None:
                    self._send_json({"error": "no fis doc"}, 404)
                else:
                    self._send_json(doc)
            elif path == "/api/search-stats":
                self._send_json(searchdb.stats(INDEXES_DIR))
            elif path == "/api/changesets":
                self._send_json(self._changesets())
            else:
                self._send(404, b"not found")
        except Exception as e:  # noqa: BLE001
            self._send_json({"error": f"{type(e).__name__}: {e}"}, 500)

    def do_POST(self):
        u = urlparse(self.path)
        try:
            if u.path == "/api/scan":
                body = self._read_json()
                root = body.get("path", "")
                self._start_scan(root, smart=bool(body.get("smart", True)),
                                 actions=body.get("actions"))
            elif u.path == "/api/act":
                body = self._read_json()
                if body.get("items"):
                    n = 0
                    for it in body["items"]:
                        n += applier_mod.set_action(
                            DB_PATH, body["scan_id"], [it["id"]],
                            body.get("action", "move"), it.get("target_dir", ""))
                else:
                    n = applier_mod.set_action(DB_PATH, body["scan_id"],
                                               body["ids"], body.get("action", ""),
                                               body.get("target_dir", ""))
                self._send_json({"updated": n})
            elif u.path == "/api/crew-send":
                body = self._read_json()
                targets = body.get("targets")
                if isinstance(targets, str):
                    targets = [targets]
                targets = targets or ([body.get("channel")] if body.get("channel") else [])
                self._send_json(crew_mod.send(
                    body.get("me", "kimi-k2"), targets,
                    body.get("subject", "(no subject)"), body.get("body", ""),
                    body.get("thread_id") or None))
            elif u.path == "/api/crew-room":
                body = self._read_json()
                self._send_json(crew_mod.room_action(
                    body.get("room", ""), body.get("action", ""),
                    body.get("member", ""), body.get("mode", ""),
                    body.get("role", "")))
            elif u.path == "/api/run":
                body = self._read_json()
                opened, failed = [], []
                for p in body.get("paths", []):
                    try:
                        os.startfile(p)  # Windows: open with default app
                        opened.append(p)
                    except OSError as e:
                        failed.append(f"{p}: {e}")
                self._send_json({"opened": len(opened), "failed": failed})
            elif u.path == "/api/decide":
                body = self._read_json()
                n = applier_mod.decide(DB_PATH, body["scan_id"],
                                       ids=body.get("ids"),
                                       paths=body.get("paths"),
                                       approved=bool(body.get("approved")))
                self._send_json({"updated": n})
            elif u.path == "/api/apply":
                body = self._read_json()
                if not body.get("confirm"):
                    self._send_json({"error": "confirm flag required"}, 400)
                    return
                result = applier_mod.apply(DB_PATH, body["scan_id"],
                                           confirm=True,
                                           receipts_dir=RECEIPTS_DIR)
                scan = scanner_mod.get_scan(DB_PATH, body["scan_id"])
                if scan:
                    outcome = {"changeset": result["changeset"],
                               "applied": result["applied"],
                               "failed": result["failed"]}
                    result["folder_docs"] = scanner_mod.refresh_folder_docs(
                        Path(scan["root"]), DB_PATH, body["scan_id"],
                        outcome=outcome)
                    searchdb.harvest_scope(Path(scan["root"]), INDEXES_DIR)
                self._send_json(result)
            elif u.path == "/api/undo":
                body = self._read_json()
                result = applier_mod.undo(DB_PATH, body["changeset_id"])
                cs = self._changeset(body["changeset_id"])
                if cs:
                    result["folder_docs"] = scanner_mod.refresh_folder_docs(
                        Path(cs["root"]), DB_PATH, cs["scan_id"])
                    searchdb.harvest_scope(Path(cs["root"]), INDEXES_DIR)
                self._send_json(result)
            elif u.path == "/api/reindex":
                body = self._read_json()
                root = body.get("path")
                if not root:
                    scans = scanner_mod.list_scans(DB_PATH, 1)
                    root = scans[0]["root"] if scans else None
                if not root:
                    self._send_json({"error": "no scan to index"}, 400)
                    return
                self._send_json(searchdb.harvest_scope(Path(root), INDEXES_DIR))
            else:
                self._send(404, b"not found")
        except KeyError as e:
            self._send_json({"error": str(e)}, 404)
        except PermissionError as e:
            self._send_json({"error": str(e)}, 403)
        except Exception as e:  # noqa: BLE001
            self._send_json({"error": f"{type(e).__name__}: {e}"}, 500)

    # ---- logic ---------------------------------------------------------
    def _latest_scan_id(self) -> str:
        scans = scanner_mod.list_scans(DB_PATH, 1)
        return scans[0]["scan_id"] if scans else ""

    def _changesets(self) -> list:
        from .scanner import connect
        if not DB_PATH.exists():
            return []
        con = connect(DB_PATH)
        rows = con.execute(
            "SELECT id, scan_id, created_at, status FROM changesets"
            " ORDER BY created_at DESC LIMIT 20").fetchall()
        con.close()
        return [dict(r) for r in rows]

    def _changeset(self, cid: str) -> dict | None:
        from .scanner import connect
        if not DB_PATH.exists():
            return None
        con = connect(DB_PATH)
        row = con.execute(
            "SELECT c.*, s.root AS root FROM changesets c"
            " JOIN scans s ON s.scan_id = c.scan_id WHERE c.id=?", (cid,)).fetchone()
        con.close()
        return dict(row) if row else None

    def _start_scan(self, root: str, *, smart: bool,
                    actions: list[str] | None = None):
        if not root:
            self._send_json({"error": "path required"}, 400)
            return

        def progress(kw: dict):
            sid = kw.get("scan_id") or prog.get("scan_id")
            if sid:
                prog["scan_id"] = sid
            prog.update({k: v for k, v in kw.items() if k != "scan_id"})

        prog: dict = {"status": "running", "files_done": 0}
        holder: dict = {}

        def run():
            try:
                summary = scanner_mod.scan(
                    Path(root), DB_PATH, smart=smart,
                    actions=actions, on_progress=progress)
                render_report(DB_PATH, summary["scan_id"],
                              REPORTS_DIR / f"report_{summary['scan_id']}.html")
                searchdb.harvest_scope(Path(root), INDEXES_DIR)
                prog.update(summary)
                prog["status"] = "complete"
                holder["summary"] = summary
            except Exception as e:  # noqa: BLE001
                prog["status"] = "error"
                prog["error"] = f"{type(e).__name__}: {e}"

        t = threading.Thread(target=run, daemon=True)
        t.start()
        # wait briefly so a fast failure (or a fast scan) surfaces in the response
        t.join(timeout=0.25)
        if prog.get("status") == "error":
            self._send_json(prog, 500)
            return
        if "summary" in holder:
            self._send_json(holder["summary"])
            return
        import time as _time
        deadline = _time.time() + 1.0
        while "scan_id" not in prog and _time.time() < deadline and t.is_alive():
            t.join(timeout=0.05)
        with JOB_LOCK:
            JOB[prog.get("scan_id", "pending")] = prog
        self._send_json({"status": "running", **prog}, 202)


def serve(port: int = 8420, *, open_browser: bool = True) -> ThreadingHTTPServer:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"River FIS — Desktop Organizer at {url} (Ctrl+C to stop)")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return httpd


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    port = int(argv[argv.index("--port") + 1]) if "--port" in argv else 8420
    no_browser = "--no-browser" in argv
    serve(port, open_browser=not no_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
