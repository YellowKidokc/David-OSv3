import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

from src import naming  # noqa: E402


def test_normalize_basic():
    assert naming.normalize_name("My File.TXT") == ("my_file.txt", None)


def test_normalize_spaces_punctuation():
    out, _ = naming.normalize_name("Hardest Questions - corrected 2026-12-11.md")
    assert out == "hardest_questions_corrected_2026_12_11.md"


def test_normalize_collapse_and_strip():
    out, _ = naming.normalize_name("  --weird__  name--.Pdf")
    assert out == "weird_name.pdf"


def test_junk_counter_suffix_stripped():
    out, note = naming.normalize_name("report (2).docx")
    assert out == "report.docx"
    assert note


def test_junk_copy_suffix_stripped():
    out, _ = naming.normalize_name("IMG_0001 copy.jpg")
    assert out == "img_0001.jpg"


def test_already_clean_is_no_change():
    p = naming.propose_name("already_clean_name.txt")
    assert p.decision == "no_change"


def test_protected_dotgit():
    p = naming.propose_name("config", ("repo", ".git", "config"))
    assert p.decision == "protected"


def test_protected_recycle_bin():
    p = naming.propose_name("$RECYCLE.BIN", ("$RECYCLE.BIN",))
    assert p.decision == "protected"


def test_canon_grammar_protected():
    p = naming.propose_name("MIM.10B.The-Operator-Gate.md")
    assert p.decision == "protected"


def test_smart_name_with_date():
    p = naming.propose_name("Report FINAL 2026-07.docx")
    assert p.decision in ("propose_smart", "propose_normalize")
    assert p.proposed == p.proposed.lower()
    assert " " not in p.proposed
    assert p.proposed.endswith(".docx")


def test_smart_content_corroborated():
    p = naming.propose_name(
        "gravity notes.md", (), "the master equation and gravity in chi terms")
    if p.smart:
        assert "gravity" in p.smart and p.score >= 0.75


def test_folder_name_normalized():
    p = naming.propose_name("My Stuff Folder")
    assert p.proposed == "my_stuff_folder"
    assert p.decision == "propose_normalize"
