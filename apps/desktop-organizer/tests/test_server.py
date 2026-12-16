import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

from src import scanner, server  # noqa: E402


@pytest.fixture()
def running_server(tmp_path, monkeypatch):
    root = tmp_path / "scope"
    root.mkdir()
    (root / "My Doc.txt").write_text("hello server", encoding="utf-8")
    monkeypatch.setattr(server, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "data" / "inventory.sqlite")
    monkeypatch.setattr(server, "INDEXES_DIR", tmp_path / "data" / "indexes")
    monkeypatch.setattr(server, "REPORTS_DIR", tmp_path / "data" / "reports")
    monkeypatch.setattr(server, "RECEIPTS_DIR", tmp_path / "data" / "receipts")
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}", root
    httpd.shutdown()
    httpd.server_close()


def _post(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=30)


def _get(url):
    return urllib.request.urlopen(url, timeout=30)


def test_scan_flow(running_server):
    base, root = running_server
    res = _post(f"{base}/api/scan", {"path": str(root), "smart": True})
    data = json.loads(res.read())
    assert data["files_scanned"] == 1
    sid = data["scan_id"]

    scans = json.loads(_get(f"{base}/api/scans").read())
    assert scans[0]["scan_id"] == sid

    props = json.loads(_get(f"{base}/api/proposals?scan_id={sid}").read())
    assert props[0]["proposed_name"] == "my_doc.txt"

    # decide + apply
    _post(f"{base}/api/decide", {"scan_id": sid, "ids": [props[0]["id"]], "approved": True})
    res = _post(f"{base}/api/apply", {"scan_id": sid, "confirm": True})
    applied = json.loads(res.read())
    assert applied["applied"] == 1
    assert (root / "my_doc.txt").exists()

    # search index sees the renamed file
    out = json.loads(_get(f"{base}/api/search?q=hello").read())
    assert out["count"] == 1

    # undo via API
    res = _post(f"{base}/api/undo", {"changeset_id": applied["changeset"]})
    assert json.loads(res.read())["restored"] == 1
    assert (root / "My Doc.txt").exists()


def test_apply_requires_confirm(running_server):
    base, root = running_server
    data = json.loads(_post(f"{base}/api/scan", {"path": str(root)}).read())
    try:
        _post(f"{base}/api/apply", {"scan_id": data["scan_id"], "confirm": False})
        assert False, "expected 400"
    except urllib.error.HTTPError as e:
        assert e.code == 400


def test_pages_render(running_server):
    base, root = running_server
    for path in ("/", "/intel", "/search"):
        body = _get(base + path).read().decode()
        assert "RIVER" in body
    data = json.loads(_post(f"{base}/api/scan", {"path": str(root)}).read())
    report = _get(f"{base}/report?scan_id={data['scan_id']}").read().decode()
    assert "Plain-language outcome" in report
    assert "Review Gates" in report
    assert "Evidence Map" in report
