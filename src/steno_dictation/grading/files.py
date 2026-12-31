"""Reading a student's transcript from the file their CAT software saved: text (.txt, ASCII
exports), RTF (.rtf, the usual CAT export), Word (.docx), or a PDF with a text layer.

The text is taken literally: no cleanup beyond what ``tokens.clean`` does at grading time
(line endings, curly quotes, CAT line numbers), and nothing corrects it (spec: student
submissions are exact text, never run through a correcting model).
"""

import codecs
import re
from pathlib import Path

from steno_dictation.errors import UserError

TRANSCRIPT_TYPES = (".txt", ".rtf", ".docx", ".pdf")
MAX_BYTES = 20_000_000


def read_transcript(path: Path) -> str:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in TRANSCRIPT_TYPES:
        raise UserError(f"Steno Dictation Generator can't read {path.name}. Save the "
                        "transcript as a text (.txt), RTF, Word (.docx), or PDF file, or "
                        "paste it in.")  # fmt: skip
    if path.stat().st_size > MAX_BYTES:
        raise UserError(f"{path.name} is too big to be a transcript.")
    if suffix in (".txt", ".rtf"):
        text = _text_or_rtf(path, suffix)
        if not text.strip():
            raise UserError(f"{path.name} is empty: there's no transcript in it. Save it from your "
                            "CAT software again, then open that file.")  # fmt: skip
        return text
    if suffix == ".docx":
        text = _docx_text(path)
    else:
        import pdfplumber

        with pdfplumber.open(path) as pdf:
            # form feeds between pages, so page numbers and running heads can be told apart
            text = "\f".join(p.extract_text() or "" for p in pdf.pages)
    if not text.strip():
        raise UserError(f"{path.name} has no text in it (it may be a scanned picture). Save the "
                        "transcript from your CAT software as text or RTF instead.")  # fmt: skip
    return text


def _text_or_rtf(path: Path, suffix: str) -> str:
    if suffix == ".txt":
        return decode_text(path.read_bytes())
    from striprtf.striprtf import rtf_to_text

    text = rtf_to_text(_without_bullets(_without_hidden(_rtf_source(path.read_bytes()))))
    return text.replace("|", "\t")  # striprtf ends each table cell with "|"


def decode_text(raw: bytes) -> str:
    """A text file's characters, whichever Windows program saved it."""
    if utf16 := _utf16(raw):
        return raw.decode(utf16, errors="replace").lstrip("﻿")
    # UTF-8; a byte that isn't (older Windows programs, or one pasted character) is read
    # as Windows-1252, so one stray byte doesn't turn every other character into "â€™"
    return raw.decode("utf-8-sig", errors=_CP1252_FALLBACK)


def _cp1252_byte(err: UnicodeDecodeError) -> tuple[str, int]:
    bad = err.object[err.start : err.end]
    return bad.decode("cp1252", errors="replace"), err.end


_CP1252_FALLBACK = "steno-cp1252-fallback"
codecs.register_error(_CP1252_FALLBACK, _cp1252_byte)


def _docx_text(path: Path) -> str:
    """Every paragraph's text in document order: body paragraphs, tables (a row's cells on one
    line, split by tabs), content controls, tracked insertions, and simple fields; tracked
    deletions left out. python-docx's ``paragraphs`` sees only plain body paragraphs."""
    import docx
    from docx.oxml.ns import qn

    tags = ("p", "tbl", "tr", "tc", "sdt", "r", "del")
    W_P, W_TBL, W_TR, W_TC, W_SDT, W_R, W_DEL = (qn(f"w:{t}") for t in tags)
    W_CONTENT = qn("w:sdtContent")
    TEXT = {qn("w:t"): None, qn("w:tab"): "\t", qn("w:br"): "\n", qn("w:cr"): "\n",
            qn("w:noBreakHyphen"): "-"}  # fmt: skip

    def paragraph(p) -> str:
        parts = []
        for r in p.iter(W_R):
            if any(a.tag == W_DEL for a in r.iterancestors()):
                continue
            for el in r:
                if el.tag in TEXT:
                    parts.append(el.text or "" if TEXT[el.tag] is None else TEXT[el.tag])
        return "".join(parts)

    def blocks(parent) -> list[str]:
        out = []
        for child in parent.iterchildren():
            if child.tag == W_P:
                out.append(paragraph(child))
            elif child.tag == W_TBL:
                for tr in child.iter(W_TR):
                    cells = [" ".join(paragraph(p) for p in tc.iter(W_P))
                             for tc in tr.iterchildren(W_TC)]  # fmt: skip
                    out.append("\t".join(cells))
            elif child.tag == W_SDT:
                for content in child.iterchildren(W_CONTENT):
                    out += blocks(content)
        return out

    return "\n".join(blocks(docx.Document(str(path)).element.body))


_HIDING = re.compile(r"\\(?:deleted|v)(?![a-zA-Z])")
_CONTROL = re.compile(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'[0-9a-fA-F]{2}|\\.", re.S)


_OPEN_WORD = re.compile(r"\\[a-zA-Z]+(?:-?\d+)?$")  # a control word nothing has ended yet


def _without_hidden(src: str) -> str:
    """RTF without its hidden text (``\\v``: some CAT programs hide the steno there) and
    tracked deletions (``\\deleted``), which striprtf would keep as words. Control words and
    braces stay, so the rest of the file reads the same."""
    if not _HIDING.search(src):
        return src
    out: list[str] = []
    stack: list[bool] = []
    hidden, i, n = False, 0, len(src)
    while i < n:
        c = src[i]
        if c == "{":
            stack.append(hidden)
            out.append(c)
            i += 1
        elif c == "}":
            hidden = stack.pop() if stack else False
            out.append(c)
            i += 1
        elif c == "\\":
            m = _CONTROL.match(src, i)
            if not m:
                out.append(c)
                i += 1
                continue
            word, arg = m.group(1), m.group(2)
            if word in ("v", "deleted"):
                hidden = arg != "0"
                if out and _OPEN_WORD.search(out[-1]):  # "\par\v0 A." mustn't become "\parA."
                    out.append(" ")
            elif word == "plain":  # back to ordinary letters, which aren't hidden
                hidden = False
                out.append(m.group())
            elif not (hidden and (word == "u" or not word) and m.group() not in ("\\\n", "\\\r")):
                out.append(m.group())
            i = m.end()
        else:
            j = i
            while j < n and src[j] not in "{}\\":
                j += 1
            if not hidden:
                out.append(src[i:j])
            i = j
    return "".join(out)


_BULLET = re.compile(
    r"\{\\(?:listtext|pntext)(?![a-zA-Z])(?:[^{}\\]|\\.|\{(?:[^{}\\]|\\.)*\})*\}", re.S
)


def _without_bullets(src: str) -> str:
    """RTF without the bullets and numbers of automatic lists: the word processor put them
    there, the student didn't write them."""
    return _BULLET.sub("", src)


def _utf16(raw: bytes) -> str:
    """ "utf-16" (it reads the byte order mark), "utf-16-le" / "-be" when there's no mark but
    every other byte is mostly zero (English text), else "" (Notepad's "Unicode", and
    PowerShell 5.1's ``Out-File`` and ``>``, save UTF-16)."""
    if raw[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        return "utf-16"
    if len(raw) < 2:
        return ""
    even, odd = raw[0::2].count(0), raw[1::2].count(0)
    half = len(raw) // 2
    if odd >= 0.4 * half and even <= 0.05 * half:
        return "utf-16-le"
    if even >= 0.4 * half and odd <= 0.05 * half:
        return "utf-16-be"
    return ""


_ANSICPG = re.compile(rb"\\ansicpg(\d+)")


def _rtf_source(raw: bytes) -> str:
    """RTF is 7-bit text with characters escaped, but some programs write them as raw bytes:
    in the code page the file names (``\\ansicpg``; RTF's default is Windows-1252), or as
    UTF-8 (not what RTF says, but some do)."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    m = _ANSICPG.search(raw[:4096])
    encoding = f"cp{int(m[1])}" if m else "cp1252"
    try:
        codecs.lookup(encoding)
    except LookupError:
        encoding = "cp1252"
    return raw.decode(encoding, errors="replace")
