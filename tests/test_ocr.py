"""Reading documents. Run: python -m pytest tests"""

import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import ocr  # noqa: E402

needs_tesseract = pytest.mark.skipif(
    not ocr._tesseract_status().get("ok"), reason="Tesseract is not installed")
TEXT = ("The child was seen on Tuesday", "and named every picture in the book",
        "without help from the therapist", "She asked for water two times",
        "Her mother reads to her at home", "Hearing was within normal limits")


def page(lines=TEXT):
    img = Image.new("L", (1700, 1100), 255)
    draw = ImageDraw.Draw(img)
    for n, line in enumerate(lines):
        draw.text((150, 120 + 130 * n), line, fill=0, font=ImageFont.load_default(56))
    return img


def read(tmp_path, name, **settings):
    return ocr.process(str(tmp_path / name), name, {"include_images": False, **settings})


@needs_tesseract
@pytest.mark.parametrize("turn", [90, 180, 270])
def test_a_turned_page_is_read(tmp_path, turn):
    page().rotate(turn, expand=True).save(tmp_path / "p.png")
    assert TEXT[1] in read(tmp_path, "p.png", preset="clean-scan")["text"]


@needs_tesseract
def test_a_page_in_shadow_is_read(tmp_path):
    lit = np.asarray(page(), np.float32) * np.linspace(1, 0.35, 1700)
    Image.fromarray(lit.astype("uint8")).save(tmp_path / "p.png")
    text = read(tmp_path, "p.png", preset="clean-scan")["text"]
    assert all(line in text for line in TEXT)


@needs_tesseract
def test_a_ruled_table_keeps_its_rows_and_columns(tmp_path):
    img = Image.new("L", (1700, 1100), 255)
    draw, font = ImageDraw.Draw(img), ImageFont.load_default(50)
    rows = [["Word", "Child said", "Correct"], ["spoon", "poon", "No"], ["ball", "ball", "Yes"]]
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            box = (150 + 450 * c, 300 + 120 * r, 600 + 450 * c, 420 + 120 * r)
            draw.rectangle(box, outline=0, width=3)
            draw.text((box[0] + 30, box[1] + 30), cell, fill=0, font=font)
    draw.text((150, 120), "Naming test results", fill=0, font=font)
    img.save(tmp_path / "t.png")
    text = read(tmp_path, "t.png", preset="clean-scan")["text"]
    assert text == "Naming test results\n\n" + "\n".join("\t".join(r) for r in rows)


@needs_tesseract
def test_every_page_of_a_tiff_is_read(tmp_path):
    page().save(tmp_path / "two.tif", save_all=True, append_images=[page(["A second page of notes"])])
    pages = read(tmp_path, "two.tif")["pages"]
    assert [p["index"] for p in pages] == [1, 2] and "second page" in pages[1]["text"]


@needs_tesseract
def test_a_scan_with_a_typed_header_is_still_read(tmp_path):
    page().save(tmp_path / "p.png")
    with ocr.fitz.open() as doc:
        sheet = doc.new_page()
        sheet.insert_text((40, 30), "Scanned with a phone app")
        sheet.insert_image(ocr.fitz.Rect(40, 60, 560, 700), filename=str(tmp_path / "p.png"))
        doc.save(tmp_path / "h.pdf")
    text = read(tmp_path, "h.pdf")["text"]
    assert "Scanned with a phone app" in text and TEXT[2] in text


def test_a_digital_table_keeps_its_rows_and_columns(tmp_path):
    with ocr.fitz.open() as doc:
        sheet = doc.new_page()
        for r, row in enumerate([["Word", "Said"], ["spoon", "poon"]]):
            for c, cell in enumerate(row):
                box = ocr.fitz.Rect(50 + 150 * c, 100 + 30 * r, 200 + 150 * c, 130 + 30 * r)
                sheet.draw_rect(box)
                sheet.insert_text((box.x0 + 8, box.y0 + 20), cell)
        doc.save(tmp_path / "t.pdf")
    assert read(tmp_path, "t.pdf", mode="text")["text"] == "Word\tSaid\nspoon\tpoon"


def test_part_of_a_very_long_document_can_be_read(tmp_path):
    with ocr.fitz.open() as doc:
        for _ in range(ocr.MAX_PAGES + 1):
            doc.new_page()
        doc.save(tmp_path / "long.pdf")
    assert len(read(tmp_path, "long.pdf", pages="2-4", mode="text")["pages"]) == 3
    with pytest.raises(RuntimeError, match="at a time"):
        read(tmp_path, "long.pdf", mode="text")


@pytest.mark.parametrize("picked, script, read_as", [
    (["en"], "Tamil", ["ta", "en"]), (["ta"], "Latin", ["en", "ta"]),
    (["ta", "en"], "Tamil", ["ta", "en"]), (["fr"], "Latin", ["fr"])])
def test_the_language_of_the_page_is_added(monkeypatch, picked, script, read_as):
    monkeypatch.setattr(ocr, "_tesseract_status", lambda: {"ok": True, "languages": ["en", "ta"]})
    applied = {"notes": [], "orientation": {"script": script, "script_confidence": 5}}
    s, engine = ocr._for_this_page(ocr.Settings({"languages": picked}), "easyocr", applied)
    assert s.languages == read_as
    assert engine == ("tesseract" if "ta" in read_as else "easyocr")
