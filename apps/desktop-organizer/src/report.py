"""Executive report generator (post-scan-executive-report.html style).

Renders a standalone HTML file with the same sections as the reference design:
hero metric strip, plain-language outcome, evidence map, predicted actions,
and review gates — all hydrated from the real scan DB.
"""
from __future__ import annotations

import html
import json
from collections import Counter
from pathlib import Path
from typing import Any

from .scanner import connect

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def _e(s: Any) -> str:
    return html.escape(str(s if s is not None else ""))


def _fmt(n: int | float) -> str:
    return f"{int(n):,}"


def _confidence(pct: float) -> str:
    pct = max(0.0, min(100.0, pct))
    return f'<span class="confidence"><i style="--w: {pct:.0f}%"></i>{pct:.0f}%</span>'


def render_report(db_path: Path, scan_id: str, out_html: Path) -> Path:
    con = connect(db_path)
    scan = con.execute("SELECT * FROM scans WHERE scan_id=?",
                       (scan_id,)).fetchone()
    if not scan:
        con.close()
        raise KeyError(f"scan {scan_id} not found")
    files = [dict(r) for r in con.execute(
        "SELECT * FROM files WHERE scan_id=? AND is_dir=0", (scan_id,))]
    folders = [dict(r) for r in con.execute(
        "SELECT * FROM files WHERE scan_id=? AND is_dir=1", (scan_id,))]
    con.close()

    ext_counts = Counter(f["ext"] or "(none)" for f in files)
    top_exts = ext_counts.most_common(8)
    max_ext = top_exts[0][1] if top_exts else 1
    folder_counts = Counter(f["dir"] for f in files)
    top_folders = folder_counts.most_common(8)
    max_folder = top_folders[0][1] if top_folders else 1

    proposals = [f for f in files
                 if f["rename_decision"] in ("propose_normalize", "propose_smart")]
    smart = [f for f in proposals if f["rename_decision"] == "propose_smart"]
    protected = [f for f in files if f["rename_decision"] == "protected"]
    no_change = [f for f in files if f["rename_decision"] == "no_change"]
    duplicates = [f for f in files if "duplicate" in (f["tags"] or "")]
    confidence = (100.0 * sum(f["rename_score"] for f in proposals) / len(proposals)
                  if proposals else 100.0)

    heat_rows = []
    for d, c in top_folders[:24]:
        heat_rows.append((d, c))

    action_rows = []
    for f in sorted(proposals, key=lambda x: -x["rename_score"])[:12]:
        pct = f["rename_score"] * 100
        why = ("smart name from content/date tokens" if f["rename_decision"] == "propose_smart"
               else "lowercase + underscore normalization")
        action_rows.append(
            f"<tr><td>Rename</td><td>{_e(f['name'])}</td>"
            f"<td>{_e(f['proposed_name'])}</td><td>{why}</td>"
            f"<td>{_confidence(pct)}</td></tr>")

    disorder = len(proposals) + len(duplicates)
    heat_max = max((c for _, c in heat_rows), default=1)

    css = (WEB_DIR / "report.css").read_text(encoding="utf-8")

    lead = (
        f"The scan cataloged <strong>{_fmt(len(files))} files</strong> across "
        f"<strong>{_fmt(len(folders))} folders</strong>"
        + (f" ({_fmt(scan['bytes'])} bytes)" if scan["bytes"] else "")
        + "."
    )
    learned = [
        f"{_fmt(len(proposals))} files ({100.0*len(proposals)/max(1,len(files)):.0f}%) would be renamed "
        f"to lowercase_with_underscores.",
        f"{len(protected)} items are protected (system, package, or canon naming grammar) and will not be touched.",
        f"{_fmt(scan['duplicate_groups'])} exact-duplicate groups found"
        + (f" involving {_fmt(len(duplicates))} files." if duplicates else "."),
    ]
    if smart:
        learned.insert(1, f"{len(smart)} of those got a smarter, content-informed name.")

    decisions = [
        f"<strong>1. Approve the safe batch.</strong> {max(0, len(proposals) - len(smart))} "
        "pure normalizations are mechanical and reversible — every rename is in the rollback ledger.",
        "<strong>2. Eyeball the smart names.</strong> Content-proposed names carry confidence; "
        "anything below threshold stays on hold.",
        "<strong>3. Duplicates stay behind the review gate.</strong> Exact duplicates are flagged, "
        "never deleted.",
    ]

    nav = "".join(
        f'<div class="nav-item{" active" if i == 0 else ""}">'
        f'<span class="nav-dot {dot}">{i+1}</span><span>{label}</span></div>'
        for i, (label, dot) in enumerate([
            ("Executive Summary", "gold"), ("Folder Map", "blue"),
            ("Recommendations", "green"), ("Review Gates", "amber"),
            ("Anomalies", "red")])
    )

    heat_html = "".join(
        f'<div class="heat h{min(4, 1 + (c * 3) // max(1, heat_max))}" '
        f'title="{_e(d)}">{c}</div>'
        for d, c in heat_rows)

    bars_html = "".join(
        f'<div class="bar-row"><div class="bar-name">{_e(ext)}</div>'
        f'<div class="bar-track"><div class="bar-fill{" gold-fill" if i == 0 else ""}" '
        f'style="width: {max(4, int(100 * c / max_ext))}%"></div></div>'
        f'<div class="bar-num">{_fmt(c)}</div></div>'
        for i, (ext, c) in enumerate(top_exts))

    folder_rows = "".join(
        f'<div class="folder-row"><span class="folder-name">{_e(d)}</span>'
        f'<span class="folder-count">{_fmt(c)} files</span></div>'
        for d, c in top_folders[:8])

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>River FIS — Post-Scan Report · {_e(scan['root'])}</title>
<style>
{css}
</style>
</head>
<body>
<div class="report-shell">
  <aside class="rail">
    <div class="rail-head">
      <div class="brand-kicker">River FIS</div>
      <div class="brand-title">Scan Report</div>
    </div>
    <nav class="rail-nav" aria-label="Report sections">
      {nav}
    </nav>
    <div class="rail-foot">
      Scan <span class="mono">{scan_id}</span> · {_e(scan['started_at'])}<br>
      Read-only scan. No file moves applied. Every proposal is a .fis.json document beside its file.
    </div>
  </aside>

  <main class="main">
    <section class="hero">
      <div class="hero-top">
        <div>
          <div class="eyebrow">Post-scan diagnostic packet</div>
          <h1>We scanned the system, found the shape, and separated action from risk.</h1>
          <p class="lead">{lead} Below: what we learned, what we recommend, and exactly what stays behind a review gate.</p>
        </div>
        <div class="scan-stamp">
          <div class="stamp-label">Scan Confidence</div>
          <div class="stamp-value {'good' if confidence >= 60 else 'warn'}">{confidence:.0f}%</div>
          <div class="stamp-sub">Read-only scan. No file moves applied.</div>
        </div>
      </div>
      <div class="metric-strip">
        <div class="metric">
          <div class="metric-label">Files Seen</div>
          <div class="metric-value">{_fmt(len(files))}</div>
          <div class="metric-note">Across {_fmt(len(folders))} folders</div>
        </div>
        <div class="metric">
          <div class="metric-label">Safe Actions</div>
          <div class="metric-value good">{_fmt(len(proposals))}</div>
          <div class="metric-note">Ready for approval</div>
        </div>
        <div class="metric">
          <div class="metric-label">Review Needed</div>
          <div class="metric-value warn">{_fmt(len(smart) + scan['duplicate_groups'])}</div>
          <div class="metric-note">Smart names + duplicate groups</div>
        </div>
        <div class="metric">
          <div class="metric-label">Protected</div>
          <div class="metric-value risk">{_fmt(len(protected))}</div>
          <div class="metric-note">Skipped by policy</div>
        </div>
        <div class="metric">
          <div class="metric-label">Naming Anomalies</div>
          <div class="metric-value blue">{_fmt(scan['naming_anomalies'])}</div>
          <div class="metric-note">Of {_fmt(len(files))} files</div>
        </div>
      </div>
    </section>

    <section class="paper-report">
      <div class="paper-head">
        <div>
          <div class="paper-kicker">Page 1 - Executive summary</div>
          <h2>Plain-language outcome</h2>
        </div>
        <div class="pill warn">Operator review required</div>
      </div>
      <div class="paper-body">
        <article class="paper-page">
          <h3>What we learned</h3>
          <p>Your files lean {"heavily " if len(proposals) > len(files) * 0.5 else ""}toward
          mixed-case, space-separated names. The highest-value first move is not deletion —
          it is normalizing names to one lowercase_underscore convention, then letting
          content-informed names upgrade the ones that deserve it.</p>
          <ul>
            {"".join(f"<li>{_e(x)}</li>" for x in learned)}
          </ul>
        </article>
        <article class="paper-page">
          <h3>What we recommend first</h3>
          <div class="decision-stack">
            {"".join(f'<div class="decision">{d}</div>' for d in decisions)}
          </div>
        </article>
      </div>
    </section>

    <section class="section">
      <div class="section-head">
        <div>
          <h2>Evidence Map</h2>
          <p class="section-note">The shape of the scanned tree: extension families, folder gravity, and disorder concentration.</p>
        </div>
        <span class="pill good">Read-only evidence</span>
      </div>
      <div class="grid-2">
        <div class="card">
          <div class="card-title">
            <span>Top extension families</span>
            <span class="pill">by count</span>
          </div>
          <div class="bars">
            {bars_html}
          </div>
        </div>
        <div class="card">
          <div class="card-title">
            <span>Folders that deserve attention</span>
            <span class="pill warn">by file count</span>
          </div>
          <div class="folder-tree">
            {folder_rows}
          </div>
        </div>
      </div>
      <div class="grid-2">
        <div class="card">
          <div class="card-title">
            <span>Folder file-count heatmap</span>
            <span class="pill warn">disorder</span>
          </div>
          <div class="heatmap" aria-label="Folder heatmap">
            {heat_html}
          </div>
        </div>
        <div class="card">
          <div class="card-title">
            <span>Duplicates &amp; protection</span>
            <span class="pill risk">anomalies</span>
          </div>
          <div class="folder-tree">
            <div class="folder-row"><span class="folder-name">Exact duplicate groups</span><span class="folder-count">{_fmt(scan['duplicate_groups'])}</span></div>
            <div class="folder-row"><span class="folder-name">Files in duplicate groups</span><span class="folder-count">{_fmt(len(duplicates))}</span></div>
            <div class="folder-row"><span class="folder-name">Protected items skipped</span><span class="folder-count">{_fmt(len(protected))}</span></div>
            <div class="folder-row"><span class="folder-name">Already clean names</span><span class="folder-count">{_fmt(len(no_change))}</span></div>
          </div>
        </div>
      </div>
    </section>

    <section class="section">
      <div class="section-head">
        <div>
          <h2>Predicted Actions</h2>
          <p class="section-note">Top renames by confidence. The full list — with per-file approve/hold — is in the Intelligence Mode screen.</p>
        </div>
        <span class="pill blue">prediction engine</span>
      </div>
      <div style="overflow-x:auto;">
        <table class="action-table">
          <thead>
            <tr>
              <th>Action</th>
              <th>Current name</th>
              <th>Proposed name</th>
              <th>Why</th>
              <th>Confidence</th>
            </tr>
          </thead>
          <tbody>
            {''.join(action_rows) if action_rows else '<tr><td colspan="5">No rename proposals for this scan.</td></tr>'}
          </tbody>
        </table>
      </div>
    </section>

    <section class="section">
      <div class="section-head">
        <div>
          <h2>Review Gates</h2>
          <p class="section-note">What the system refused to do without you.</p>
        </div>
        <span class="pill warn">human or policy approval</span>
      </div>
      <div class="review-band">
        <div class="gate">
          <div class="gate-num good">{_fmt(len(proposals))}</div>
          <div class="gate-label">Safe preview actions</div>
        </div>
        <div class="gate">
          <div class="gate-num warn">{_fmt(len(smart))}</div>
          <div class="gate-label">Smart names to eyeball</div>
        </div>
        <div class="gate">
          <div class="gate-num risk">{_fmt(scan['duplicate_groups'])}</div>
          <div class="gate-label">Duplicate groups (never auto-deleted)</div>
        </div>
        <div class="gate">
          <div class="gate-num blue">{_fmt(len(protected))}</div>
          <div class="gate-label">Protected by policy</div>
        </div>
      </div>
      <div class="grid-3">
        <div class="card">
          <div class="card-title"><span>Nothing moves without approval</span><span class="pill risk">always review</span></div>
          <p class="section-note">Renames apply only after the explicit Approve &amp; Run click, and every change lands in a changeset ledger that can be undone.</p>
        </div>
        <div class="card">
          <div class="card-title"><span>Protected folders</span><span class="pill warn">program root</span></div>
          <p class="section-note">System folders, package roots (.git, .venv, node_modules), and names already following the series naming grammar are skipped.</p>
        </div>
        <div class="card">
          <div class="card-title"><span>Sidecars are the record</span><span class="pill">.fis.json</span></div>
          <p class="section-note">Every file carries a FIS document with its proposal, tags, and fingerprint — that is what the search engine reads.</p>
        </div>
      </div>
    </section>
  </main>
</div>
</body>
</html>
"""
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(doc, encoding="utf-8")
    return out_html
