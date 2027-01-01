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
# What can't be a transcript is refused, never cut short: text like this would take minutes to
# show or compare. An hour at 225 words a minute is 13,500 words, about 75,000 characters.
MAX_CHARS = 600_000
MAX_PAGES = 300  # of a PDF: about 40 seconds to read
MAX_EXTRA_WORDS = 5_000  # more than the answer key has
_ENDLESS = re.compile(r"[^\s]{1000}|[^\S\n]{1000}")  # no word, line, or indent is this long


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
        text = _text_or_rtf(path)
        if not text.strip():
            raise UserError(f"{path.name} is empty: there's no transcript in it. Save it from your "
                            "CAT software again, then open that file.")  # fmt: skip
        return check_text(text, path.name)
    try:
        text = _docx_text(path) if suffix == ".docx" else _pdf_text(path)
    except (UserError, OSError, MemoryError, ImportError):
        raise  # these say what to do (the file is open in Word, say)
    except Exception as e:
        kind = "a Word document" if suffix == ".docx" else "a PDF"
        raise UserError(f"{path.name} can't be read: it's damaged, locked with a password, or not "
                        f"really {kind}. Save the transcript from your CAT software as text or "
                        "RTF, then open that file.") from e  # fmt: skip
    if not text.strip():
        raise UserError(f"{path.name} has no text in it (it may be a scanned picture). Save the "
                        "transcript from your CAT software as text or RTF instead.")  # fmt: skip
    return check_text(text, path.name)


def check_text(text: str, name: str = "This text") -> str:
    """``text``, or a UserError if no transcript looks like that."""
    if len(text) > MAX_CHARS:
        raise UserError(f"{name} is too long to be one transcript: {len(text):,} characters "
                        f"(at most {MAX_CHARS:,}). Keep only the transcript of one "
                        "dictation.")  # fmt: skip
    if _ENDLESS.search(text):
        raise UserError(f"{name} doesn't look like a transcript: it has a thousand characters "
                        "or spaces in a row with no words between them. Save the transcript "
                        "from your CAT software again, as text or RTF.")  # fmt: skip
    return text


def check_length(transcript: str, key: str) -> None:
    """UserError if ``transcript`` is so much longer than its answer key that it can't be of
    that dictation. (Comparing them could take minutes.)"""
    words, dictated = len(transcript.split()), len(key.split())
    if words > dictated + MAX_EXTRA_WORDS:
        raise UserError(f"This transcript has {words:,} words, but the recording's answer key "
                        f"has only {dictated:,}, so it wasn't graded. Pick the recording you "
                        "wrote from in step 1, or keep only that dictation's transcript in the "
                        "box.")  # fmt: skip


def _pdf_text(path: Path) -> str:
    import pdfplumber

    with pdfplumber.open(path) as pdf:
        if len(pdf.pages) > MAX_PAGES:
            raise UserError(f"{path.name} has {len(pdf.pages):,} pages, too many for one "
                            f"dictation (at most {MAX_PAGES}). Save only the pages with "
                            "this transcript, then open that file.")  # fmt: skip
        # form feeds between pages, so page numbers and running heads can be told apart
        return "\f".join(p.extract_text() or "" for p in pdf.pages)


def _text_or_rtf(path: Path) -> str:
    raw = path.read_bytes()
    # by what's in it: text saved as .rtf would lose its line breaks, and RTF saved as .txt
    # would be graded with its control words
    if not raw.removeprefix(codecs.BOM_UTF8).lstrip().startswith(b"{\\rtf"):
        return decode_text(raw)
    from striprtf.striprtf import rtf_to_text

    src, encoding = _rtf_source(raw)
    text = rtf_to_text(_without_bullets(_without_hidden(src)), encoding, errors="replace")
    # an emoji is two \u codes, which only together are a character that can be saved
    text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", errors="replace")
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
    line, split by tabs), content controls, tracked insertions, and simple fields; hidden text
    and tracked deletions (also where moved text was) left out. python-docx's ``paragraphs``
    sees only plain body paragraphs."""
    import docx
    from docx.oxml.ns import qn

    tags = ("p", "tbl", "tr", "tc", "sdt", "r", "del")
    W_P, W_TBL, W_TR, W_TC, W_SDT, W_R, W_DEL = (qn(f"w:{t}") for t in tags)
    W_CONTENT = qn("w:sdtContent")
    # text that isn't the student's: deleted, moved away from here, or the second copy of a text
    # box that Word keeps for old versions
    GONE = {W_DEL, qn("w:moveFrom"),
            "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"}  # fmt: skip
    TEXT = {qn("w:t"): None, qn("w:tab"): "\t", qn("w:br"): "\n", qn("w:cr"): "\n",
            qn("w:noBreakHyphen"): "-"}  # fmt: skip

    def hidden(r) -> bool:
        v = r.find(f"{qn('w:rPr')}/{qn('w:vanish')}")
        return v is not None and v.get(qn("w:val"), "1") not in ("0", "false", "off")

    def paragraph(p) -> str:
        parts = []
        for r in p.iter(W_R):
            if hidden(r) or any(a.tag in GONE for a in r.iterancestors()):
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
                    if next(tr.iterancestors(W_TBL)) is not child:
                        continue  # a table in a cell is part of that cell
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


_ANSICPG = re.compile(r"\\ansicpg(\d+)")
_MAC_ROMAN = "10000"  # Word for Mac; Python has it under another name


def _rtf_source(raw: bytes) -> tuple[str, str]:
    """The RTF, and the encoding of its escaped characters (``\\'92``): the code page the file
    names (``\\ansicpg``, taken out: striprtf reads one it doesn't know as UTF-8, and stops), or
    RTF's default, Windows-1252. RTF is 7-bit text, but some programs write characters as raw
    bytes: in that code page, or as UTF-8 (not what RTF says, but some do)."""
    m = _ANSICPG.search(raw[:4096].decode("latin-1"))
    encoding = f"cp{int(m[1])}" if m else "cp1252"
    try:
        codecs.lookup(encoding)
    except LookupError:
        encoding = "mac_roman" if m[1] == _MAC_ROMAN else "cp1252"
    try:
        src = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        src = raw.decode(encoding, errors="replace")
    return _ANSICPG.sub("", src, count=1), encoding
