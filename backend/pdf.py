"""
Speech Elf — transcripts as PDF, made on this computer.

PyMuPDF lays the text out and joins Tamil letters correctly. The fonts are in
backend/fonts, so the result is the same on every computer. Nothing is written
to disk.
"""

import html
import io
from pathlib import Path

import pymupdf

FONTS = Path(__file__).resolve().parent / "fonts"
PAGE = pymupdf.paper_rect("a4")
MARGIN = 64

CSS = """
@font-face { font-family: noto; src: url(NotoSans-Regular.ttf); }
@font-face { font-family: noto; font-weight: bold; src: url(NotoSans-Bold.ttf); }
@font-face { font-family: tamil; src: url(NotoSansTamil-Regular.ttf); }
@font-face { font-family: tamil; font-weight: bold; src: url(NotoSansTamil-Bold.ttf); }
body { font-family: noto, tamil; font-size: 11.5px; line-height: 1.5; }
.ta { font-family: tamil; }
h1 { font-size: 17px; margin: 0 0 2px 0; }
h2 { font-size: 13.5px; margin: 14px 0 2px 0; }
p { margin: 0 0 6px 0; }
p.about { font-size: 9.5px; color: #595959; margin-bottom: 10px; }
.next { margin-top: 28px; }
"""


def _runs(text: str) -> str:
    """Escaped text, with each Tamil stretch marked so that it gets the Tamil font."""
    out, run, tamil = [], [], False

    def close():
        if run:
            piece = html.escape("".join(run))
            out.append(f'<span class="ta">{piece}</span>' if tamil else piece)
            run.clear()

    for ch in text:
        if ch < " " and ch != "\t":
            continue
        # Joiners belong to the letters around them.
        is_tamil = "\u0b80" <= ch <= "\u0bff" or (tamil and ch in "\u200c\u200d")
        if is_tamil != tamil:
            close()
            tamil = is_tamil
        run.append(ch)
    close()
    return "".join(out)


def _paragraphs(text: str) -> str:
    return "".join(f"<p>{_runs(line) or '&nbsp;'}</p>" for line in text.splitlines())


def make_pdf(items: list[dict]) -> bytes:
    """items: [{title, about, text, tanglish}], each under its own heading."""
    body = []
    for n, item in enumerate(items):
        body.append(f'<h1 class="{"next" if n else ""}">{_runs(item["title"])}</h1>')
        if item["about"]:
            body.append(f'<p class="about">{_runs(item["about"])}</p>')
        body.append(_paragraphs(item["text"]))
        if item["tanglish"]:
            body.append("<h2>Tanglish</h2>" + _paragraphs(item["tanglish"]))
    story = pymupdf.Story("".join(body), user_css=CSS, archive=pymupdf.Archive(str(FONTS)))
    out = io.BytesIO()
    writer = pymupdf.DocumentWriter(out)
    more = True
    while more:
        device = writer.begin_page(PAGE)
        more, _ = story.place(PAGE + (MARGIN, MARGIN, -MARGIN, -MARGIN))
        story.draw(device)
        writer.end_page()
    writer.close()
    with pymupdf.open("pdf", out.getvalue()) as doc:
        doc.subset_fonts()
        return doc.tobytes(garbage=3, deflate=True)
