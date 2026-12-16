import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

from src import scanner  # noqa: E402
from src.report import render_report  # noqa: E402


def test_report_renders(tmp_path):
    root = tmp_path / "scope"
    root.mkdir()
    (root / "My File.txt").write_text("hello", encoding="utf-8")
    (root / "Other Doc.PDF").write_bytes(b"%PDF")
    db = tmp_path / "inventory.sqlite"
    summary = scanner.scan(root, db)
    out = render_report(db, summary["scan_id"], tmp_path / "report.html")
    html = out.read_text(encoding="utf-8")
    assert "Plain-language outcome" in html
    assert "Evidence Map" in html
    assert "Predicted Actions" in html
    assert "Review Gates" in html
    assert "my_file.txt" in html
    assert "Scan Confidence" in html


def test_report_missing_scan(tmp_path):
    from src.scanner import connect
    db = tmp_path / "inventory.sqlite"
    connect(db).close()
    with pytest.raises(KeyError):
        render_report(db, "nope", tmp_path / "r.html")
