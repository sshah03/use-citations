#!/usr/bin/env python3
"""Tests for use-citations.

    python3 tests/run.py [-v]

Phases, in the order they run:

  adversarial   an answer with one block per case in EXPECTED. Most are built to
                fail in a specific way and must be reported; the rest must pass
                without a false alarm. This is the most important group, because
                it checks that a quote the skill can't find really does stop the
                answer.
  search        a word that ends a sentence is found, and every part of a long page
                is searchable, however it is punctuated.
  integration   the example document sets end to end: ingest, verify,
                render, and a syntax check of the report's JavaScript.
  scans         per-page detection of image-only pages in PDFs.
  numbering     clause numbers stored apart from their clauses are put back in front.
  hybrid        local files and a captured web document in one corpus.
  extraction    Word files and web pages built in the test: line and page breaks,
                tracked moves, footnotes, character sets, pages wrapped in a form.
  fetch         saving web pages from a small local server: local addresses are
                refused unless allowed, and each capture names its own document.
  registry      two sessions saving the corpus registry at once.
  follow-up     a second question added to an existing report.
  encoding      every text read and write in the code says UTF-8 (for Windows).
  plugin        the repo's plugin manifests point at this skill and pin no version.
  evals         the public eval set loads and scores.
  web           the captured web corpora, if they are registered on this machine.
                Skipped otherwise, so the suite never touches the network.

Exit 0 if everything passed or skipped, 1 otherwise.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
CS = SKILL / "scripts"
EX = SKILL / "examples"
FIX = SKILL / "tests" / "fixtures"
VERBOSE = "-v" in sys.argv

# the phase headings and failure details have non-ASCII characters; Windows would
# otherwise print them in its old code page, or crash
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure") and (_stream.encoding or "").lower().replace("-", "") != "utf8":
        _stream.reconfigure(encoding="utf-8")

PASS, FAIL, SKIP = "\033[32mpass\033[0m", "\033[31mFAIL\033[0m", "\033[33mskip\033[0m"
results: list[tuple[str, str, str]] = []


def record(state: str, name: str, detail: str = "") -> None:
    results.append((state, name, detail))
    if VERBOSE or state == FAIL:
        print(f"  {state}  {name}" + (f"  — {detail}" if detail else ""))


def check(cond: bool, name: str, detail: str = "") -> bool:
    record(PASS if cond else FAIL, name, "" if cond else detail)
    return cond


def run(script: str, *args: str) -> tuple[int, dict | None, str]:
    r = subprocess.run([sys.executable, str(CS / script), *args],
                       capture_output=True, text=True, encoding="utf-8")
    try:
        return r.returncode, json.loads(r.stdout), r.stderr
    except json.JSONDecodeError:
        return r.returncode, None, r.stderr + r.stdout


# ------------------------------------------------------------------ phase 1

EXPECTED = {
    "not-found":          ("problem", "not found"),
    "figure-swap":        ("problem", "does not appear in the matched source passage"),
    "uncited":            ("problem", "no citation"),
    "unknown-doc":        ("problem", "no document matches"),
    "elided":             ("grade", "elided"),
    "hyphen-wrap":        ("grade", "exact"),
    "typography":         ("grade", "exact"),
    "wrong-page":         ("warning", "cited page 7"),
    "bad-anchor":         ("warning", "anchor"),
    "ambiguous-and-weak": ("warning", "more than once"),
    # false positives count too: labels like "Notice 2026-16" or "ISO 9001" in the
    # claim shouldn't be checked as figures
    "doc-number":         ("no-warning", "appears in no cited quote"),
    # a word the PDF hyphenated across a line break should still match
    "soft-hyphen":        ("grade", "exact"),
    # a near-verbatim quote that inverts the meaning must fail outright
    "negation-flip":      ("problem", "the meaning is changed"),
    "modal-flip":         ("problem", "the meaning is changed"),
    # an ellipsis can't join two separate passages into one quote
    "elision-stitch":     ("problem", "two passages, not one quotation"),
    # there's no flag that lets a claim skip needing a source
    "uncited-escape":     ("problem", "no citation"),
    # a document can be cited by the display name given in meta.short_names
    "short-name":         ("grade", "exact"),
    # a percentage written as a word in the claim matches the % sign in the quote
    "percent-word":       ("no-warning", "appears in no cited quote"),
    # a compound wrapped at its own hyphen ("on-the-\njob") should match the compound
    "compound-hyphen":    ("grade", "exact"),
    # a statute section number is a label: "2000e-5" says nothing about the year 2000
    "statute-section":    ("no-warning", "appears in no cited quote"),
    # a match must start and end on a word boundary, and figures are compared whole
    "partial-figure":     ("problem", "does not appear in the matched source passage"),
    "footnote-digit":     ("problem", "does not appear in the matched source passage"),
    "subword-elision":    ("problem", "not found"),
    # quoting the source's words with its negation cut off reverses what it says
    "dropped-negator":    ("problem", "reverses the meaning"),
    # figures are compared in order, and written-out numbers and comparisons count
    "swapped-figures":    ("problem", "different order"),
    "comparison-flip":    ("problem", "the meaning is changed"),
    "number-word":        ("problem", "the meaning is changed"),
    # the Federal Register breaks section numbers after their en dash
    "endash-wrap":        ("grade", "exact"),
    # a "No." ending the previous sentence shouldn't count as a negation cut off from the quote
    "faq-no":             ("grade", "exact"),
    # an ellipsis may trim words, not leave out a negation or an exception, and not
    # join the end of one sentence to the start of another
    "elision-drops-condition": ("problem", "the ellipsis leaves out \u201cnot\u201d"),
    "elision-drops-negation":  ("problem", "the ellipsis leaves out \u201cnot\u201d"),
    "elision-joins-sentences": ("problem", "end of one sentence and the start of another"),
    # close is not quoted: a reworded quote fails rather than passing with a warning
    "fuzzy-drift":        ("problem", "not verbatim"),
    # a quote can't start inside a figure: "500" out of "$1,500"
    "figure-start":       ("problem", "does not appear in the matched source passage"),
}


def phase_adversarial(tmp: Path) -> None:
    print("\nadversarial — does the verifier actually catch what the skill promises?")
    corpus = tmp / "adversarial"
    code, out, err = run("ingest.py", str(FIX / "corpus"), "--corpus", str(corpus))
    if not check(code == 0 and out is not None, "fixture corpus ingests", err[-300:]):
        return

    answer = json.loads((FIX / "adversarial.json").read_text(encoding="utf-8"))
    case_at = {}
    for i, b in enumerate(answer["blocks"]):
        text = b.get("text", "")
        if text.startswith("CASE "):
            case_at[f"block{i}"] = text.split(":", 1)[0][5:].strip()

    work = tmp / "adversarial.json"
    work.write_text(json.dumps(answer), encoding="utf-8")
    code, report, err = run("verify.py", str(work), "--corpus", str(corpus))
    if report is None:
        check(False, "adversarial answer verifies", err[-400:])
        return

    check(code == 1, "verify exits non-zero on a defective answer", f"exit={code}")
    check(report["failed"] >= 6, "multiple citations fail", f"failed={report['failed']}")
    check(report["clean"] is False, "answer is not reported clean")

    verified = json.loads((work.with_suffix(".verified.json")).read_text(encoding="utf-8"))
    ledger_by_at = {e["at"]: e for e in verified["verification"]["ledger"]}
    problems, warnings = report["problems"], report["warning_details"]

    for at, case in case_at.items():
        kind, needle = EXPECTED[case]
        if kind == "problem":
            hit = any(p.get("at") == at and needle in p["problem"] for p in problems)
            check(hit, f"{case}: reported as a problem", f"no problem at {at} matching {needle!r}")
        elif kind == "warning":
            hit = any(w.get("at") == at and needle in w["problem"] for w in warnings)
            check(hit, f"{case}: reported as a warning", f"no warning at {at} matching {needle!r}")
        elif kind == "no-warning":
            noise = [w["problem"] for w in warnings
                     if w.get("at") == at and needle in w["problem"]]
            check(not noise, f"{case}: raises no false figure warning", "; ".join(noise)[:160])
        else:
            got = ledger_by_at.get(at, {}).get("status")
            check(got == needle, f"{case}: graded {needle}", f"graded {got!r}")

    # the normalizer shouldn't just be lenient: real defects must fail while
    # typographic differences pass
    ok_grades = {e["status"] for e in verified["verification"]["ledger"]}
    check("UNVERIFIED" not in ok_grades, "verified ledger holds no failures")

    # the search record: missing, confirming searches only, and with a disconfirming search
    check(any(w.get("at") == "meta" and "no search record" in w["problem"] for w in warnings),
          "search record: absence is flagged")

    for label, entries, expect in [
        ("confirming-only is flagged", [{"q": "a query that confirms", "for": "confirm"}], True),
        ("a disconfirming search clears it",
         [{"q": "a query that confirms", "for": "confirm"},
          {"q": "a query that would undermine it", "for": "contradict"}], False),
    ]:
        variant = dict(answer, meta={**answer.get("meta", {}), "searches": entries})
        vpath = tmp / f"searches-{len(entries)}.json"
        vpath.write_text(json.dumps(variant), encoding="utf-8")
        _, rep, verr = run("verify.py", str(vpath), "--corpus", str(corpus))
        if rep is None:
            check(False, f"search record: {label}", verr[-200:])
            continue
        flagged = any(w.get("at") == "meta" and "none marked" in w["problem"]
                      for w in rep["warning_details"])
        check(flagged is expect, f"search record: {label}",
              f"warning {'missing' if expect else 'raised'}")

    code, _, _ = run("render.py", str(work.with_suffix(".verified.json")),
                     "--corpus", str(corpus), "-o", str(tmp / "adv-report"))
    check(code != 0, "render refuses an answer with failed citations", f"exit={code}")


# ------------------------------------------------------------------ search

def phase_search(tmp: Path) -> None:
    print("\nsearch — can every word on every page be found?")
    corpus = tmp / "search"
    code, _, err = run("ingest.py", str(FIX / "corpus"), "--corpus", str(corpus))
    if not check(code == 0, "fixture corpus ingests", err[-300:]):
        return
    # "cumulative" appears only at the end of a sentence ("...all of which are cumulative.")
    for word in ("cumulative", "Cumulative."):
        _, out, err = run("search.py", word, "--corpus", str(corpus))
        check(bool(out and out["hits"]), f"search finds a sentence-final word ({word!r})", err[-200:])

    # an index saved by an older version is rebuilt rather than trusted
    bm = corpus / "bm25.json"
    old = json.loads(bm.read_text(encoding="utf-8"))
    old.pop("version", None)
    old["postings"] = {}
    bm.write_text(json.dumps(old), encoding="utf-8")
    _, out, err = run("search.py", "cumulative", "--corpus", str(corpus))
    check(bool(out and out["hits"]), "an index from an older version is rebuilt", err[-200:])

    # passages cover the whole page, stay within the window size, and always end
    sys.path.insert(0, str(CS))
    from search import PASSAGE_CHARS, split_passages
    texts = {
        "no sentence breaks": "x" * 2000,
        "words, no full stops": "word " * 600,
        "a long sentence, then an exception": "a " * 750 + ". Except as provided below.",
        "a long sentence, then a longer one": "b " * 300 + ". " + "c " * 1000,
        "many short sentences": "Short one. " * 400,
    }
    for name, text in texts.items():
        spans = split_passages(text)
        covered = set()
        for s, e in spans:
            covered.update(range(s, e))
        missed = [i for i in range(len(text)) if i not in covered and not text[i].isspace()]
        check(not missed and all(e - s <= PASSAGE_CHARS for s, e in spans),
              f"passages cover the page: {name}",
              f"{len(missed)} characters missed from {min(missed) if missed else '-'}; "
              f"widest window {max(e - s for s, e in spans)}")


# ------------------------------------------------------------------ fetch

def phase_fetch(tmp: Path) -> None:
    """fetch.py against a small web server on this computer, so no internet is needed.
    That server is itself a local address, so it also checks the refusal."""
    import http.server
    import threading
    print("\nfetch — local addresses are refused, and captures are reported by document")
    site = tmp / "site"
    site.mkdir()
    for name, body in (("one", "First page. Notice is due within ten days."),
                       ("two", "Second page. Payment is due within thirty days.")):
        (site / f"{name}.html").write_text(
            f"<html><head><title>Page {name}</title></head><body><p>{body * 12}</p></body></html>",
            encoding="utf-8")

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(site), **k)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    corpus = tmp / "fetched"
    try:
        _, out, err = run("fetch.py", f"{base}/one.html", "--corpus", str(corpus))
        check(bool(out and out["failed"] and not out["captured"]
                   and "local network" in out["failed"][0]["error"]),
              "an address on this computer is refused", str(out)[:200] or err[-200:])

        ids = {}
        for name in ("one", "two", "one"):
            _, out, err = run("fetch.py", f"{base}/{name}.html", "--corpus", str(corpus), "--allow-private")
            if not check(bool(out and out["captured"]), f"--allow-private captures {name}.html", err[-200:]):
                return
            got = out["captured"][0].get("doc")
            if name in ids:
                check(got == ids[name] and [d["id"] for d in out["ingested"]["docs"]] == [got],
                      "saving a page again reports that page, not the newest one",
                      f"expected {ids[name]}, got {got}; docs {out['ingested']['docs']}")
            ids[name] = got
    finally:
        server.shutdown()
        server.server_close()

    sys.path.insert(0, str(CS))
    import urllib.error
    from fetch import CheckedRedirects  # noqa: E402
    for target in ("http://127.0.0.1/admin", "http://169.254.169.254/latest/meta-data", "file:///etc/passwd"):
        try:
            CheckedRedirects(False).redirect_request(None, None, 302, "Found", {}, target)
            refused = False
        except urllib.error.URLError:
            refused = True
        check(refused, f"a redirect to {target.split('/')[2] or 'a local file'} is refused")


# ------------------------------------------------------------------ extraction

def phase_extraction(tmp: Path) -> None:
    """Small Word files and web pages built here, each with one thing the readers
    used to get wrong."""
    import zipfile
    print("\nextraction — Word line breaks, page breaks and notes; web page character sets")
    sys.path.insert(0, str(CS))
    from ingest import read_docx, read_html  # noqa: E402

    W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    run_ = lambda t: f'<w:r><w:t xml:space="preserve">{t}</w:t></w:r>'
    body = (
        f'<w:p>{run_("Section 4")}<w:r><w:br/></w:r>{run_("Termination")}</w:p>'
        f'<w:p>{run_("The fee is ")}<w:moveFrom>{run_("old moved text ")}</w:moveFrom>'
        f'{run_("payable monthly.")}</w:p>'
        f'<w:p>{run_("Before the break.")}<w:r><w:br w:type="page"/></w:r>{run_("After the break.")}</w:p>'
        f'<w:p>{run_("See the note.")}<w:r><w:footnoteReference w:id="1"/></w:r></w:p>')
    notes = (f'<w:footnotes {W}><w:footnote w:type="separator" w:id="-1"><w:p>{run_("---")}</w:p></w:footnote>'
             f'<w:footnote w:id="1"><w:p>{run_("Fees exclude tax.")}</w:p></w:footnote></w:footnotes>')
    docx = tmp / "breaks.docx"
    with zipfile.ZipFile(docx, "w") as z:
        z.writestr("word/document.xml", f"<w:document {W}><w:body>{body}</w:body></w:document>")
        z.writestr("word/footnotes.xml", notes)
    pages = read_docx(docx)
    text = "\n".join(pages)
    check("Section 4\nTermination" in text, "a Word line break separates words", repr(text[:80]))
    check("The fee is payable monthly." in text and "old moved text" not in text,
          "text a tracked change moved away is left out", repr(text[:200]))
    check(len(pages) >= 2 and "Before the break." in pages[0] and "After the break." not in pages[0]
          and pages[1].startswith("After the break."),
          "a page break inside a paragraph splits the page where it falls", repr(pages[:2]))
    check("Footnote 1. Fees exclude tax." in text and "---" not in text,
          "footnotes are read, separators are not", repr(pages[-1][:120]))

    page = "<html><body><p>Under \u00a7 12 the fee is \u00a3500 per caf\u00e9 seat.</p></body></html>"
    cases = {
        "an old page that names no character set": (page.encode("cp1252"), None),
        "a page whose <meta> names its character set":
            (page.replace("<html>", '<html><head><meta charset="windows-1252"></head>').encode("cp1252"), None),
        "a page whose server named its character set": (page.encode("latin-1"), "iso-8859-1"),
        "a UTF-8 page": (page.encode("utf-8"), None),
    }
    for name, (raw, declared) in cases.items():
        f = tmp / "charset.html"
        f.write_bytes(raw)
        got = read_html(f, declared)
        check("\u00a7 12 the fee is \u00a3500 per caf\u00e9 seat" in got, f"characters survive: {name}", repr(got[:80]))

    f = tmp / "aspnet.html"
    f.write_text('<html><body><form id="aspnetForm"><div><p>Rule 4.2. A party must serve the '
                 'notice within fourteen days.</p></div><button>Search</button></form></body></html>',
                 encoding="utf-8")
    got = read_html(f)
    check("must serve the notice within fourteen days" in got and "Search" not in got,
          "a page wrapped in one <form> keeps its text", repr(got[:80]))


# ------------------------------------------------------------------ phase 2

CASES = [
    # name,      source dir,          answer,                       corpus,  citations
    ("orion", EX / "orion-contracts", EX / "orion-termination.json", None, 12),
    ("fleet", EX / "fleet",        EX / "fleet-diligence.json",   "fleet", 407),
]


def ocr_installed() -> bool:
    r = subprocess.run([sys.executable, "-c", "import ocr; print(len(ocr.available_engines()))"],
                       cwd=str(CS), capture_output=True, text=True, encoding="utf-8")
    return r.stdout.strip() not in ("", "0")


def phase_integration(tmp: Path) -> None:
    print("\nintegration — the committed matters, end to end")
    have_ocr = ocr_installed()
    for name, src, answer, _, expected in CASES:
        if name == "orion" and not have_ocr:
            # its signature page is a scan; the no-OCR behaviour is checked under "scans"
            record(SKIP, "orion: end to end", "no OCR program installed for its scanned page")
            continue
        corpus = tmp / name
        code, out, err = run("ingest.py", str(src), "--corpus", str(corpus))
        if not check(code == 0 and out, f"{name}: ingests", err[-300:]):
            continue
        if name == "orion":
            check(out["ocr_documents"] == 1, "orion: the scanned counterpart is OCR'd",
                  f"ocr_documents={out['ocr_documents']}")
        check(not out["warnings"], f"{name}: ingests without warnings", str(out["warnings"])[:200])

        work = tmp / f"{name}.json"
        work.write_text(answer.read_text(encoding="utf-8"), encoding="utf-8")
        code, report, err = run("verify.py", str(work), "--corpus", str(corpus))
        if not check(code == 0 and report, f"{name}: verifies clean", err[-300:]):
            continue
        check(report["failed"] == 0, f"{name}: no failed citations", f"failed={report['failed']}")
        check(report["verified"] == expected, f"{name}: {expected} citations verified",
              f"got {report['verified']}")

        out_dir = tmp / f"{name}-report"
        code, rendered, err = run("render.py", str(work.with_suffix(".verified.json")),
                                  "--corpus", str(corpus), "-o", str(out_dir))
        if not check(code == 0 and rendered, f"{name}: renders", err[-300:]):
            continue
        check_js(out_dir / "index.html", f"{name}: report JavaScript parses")
        # without these, a report opened from disk or a plain server shows "—" as "â€""
        head = (out_dir / "index.html").read_text(encoding="utf-8")[:200]
        check(head.startswith("<!DOCTYPE html>") and '<meta charset="utf-8">' in head,
              f"{name}: report says it is UTF-8", head[:80])


def check_tesseract_lookup() -> None:
    """On Windows, Tesseract's installer doesn't always add it to PATH, so ocr.py also
    looks in its usual install folder. Run that lookup with every folder that has a
    tesseract in it taken off PATH, and it should still find it."""
    if os.name != "nt":
        record(SKIP, "tesseract is found off PATH on Windows", "not Windows")
        return
    default = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe"
    if not default.exists():
        record(SKIP, "tesseract is found off PATH on Windows", "not installed in its usual folder")
        return
    keep = [d for d in os.environ.get("PATH", "").split(os.pathsep)
            if d and not any((Path(d) / n).exists() for n in ("tesseract.exe", "tesseract"))]
    r = subprocess.run([sys.executable, "-c", "import ocr; print(ocr.tesseract_path())"],
                       cwd=str(CS), env=dict(os.environ, PATH=os.pathsep.join(keep)),
                       capture_output=True, text=True, encoding="utf-8")
    found = r.stdout.strip()
    check(found.lower() == str(default).lower(), "tesseract is found off PATH on Windows",
          f"found {found!r}; {r.stderr[-200:]}")


def phase_scans(tmp: Path) -> None:
    """Scanned pages are detected page by page. Two fixtures: five scans behind a
    typed cover sheet (should be treated as a scan), and a typed report with two
    image-only exhibits (shouldn't be, but ingest should warn about those pages)."""
    print("\nscans \u2014 per-page detection of image-only pages")
    corpus = tmp / "mixed"
    code, out, err = run("ingest.py", str(FIX / "corpus-mixed"), "--corpus", str(corpus), "--ocr", "off")
    if not check(code == 0 and out is not None, "mixed fixtures ingest", err[-300:]):
        return
    w = "\n".join(out["warnings"])
    check("exhibits-with-cover.pdf: no text layer" in w,
          "cover sheet over five scans is still a scan", w[:200])
    check("report-with-two-scans.pdf: 2 of 10 pages have no text layer" in w,
          "two image pages in a typed report are reported, not OCR'd", w[:200])

    # Following ingest's own advice on a file it has already read must do something:
    # an unchanged file is read again when this run asks for what the saved copy lacks.
    code, out, err = run("ingest.py", str(FIX / "corpus-mixed"), "--corpus", str(corpus),
                         "--ocr", "off", "--images")
    if check(code == 0 and out is not None, "asking for page images re-reads unchanged PDFs",
             err[-300:]) and check(out["ingested"] == 2, "both PDFs are read again for their images",
                                   f"ingested={out['ingested']} unchanged={out['unchanged']}"):
        index = json.loads((corpus / "index.json").read_text(encoding="utf-8"))
        check(all(d["images"] > 0 for d in index["docs"]), "the page images are made",
              str([d["images"] for d in index["docs"]]))
        _, out, _ = run("ingest.py", str(FIX / "corpus-mixed"), "--corpus", str(corpus),
                        "--ocr", "off", "--images")
        check(out and out["unchanged"] == 2, "a second identical run skips them",
              f"{out and (out['ingested'], out['unchanged'])}")
    sys.path.insert(0, str(CS))
    from argparse import Namespace
    from ingest import wants_more  # noqa: E402
    pdf = {"type": "pdf", "ocr": None, "images": 3, "scanned": False, "source": None}
    check(wants_more(pdf, None, Namespace(ocr="force", images=False)),
          "--ocr force re-reads a PDF that was never OCR'd")
    check(not wants_more({**pdf, "ocr": {"engine": "vision"}}, None, Namespace(ocr="force", images=False)),
          "--ocr force doesn't redo OCR that's already been done")
    check(wants_more({**pdf, "scanned": True}, None, Namespace(ocr="auto", images=False)),
          "a scan that couldn't be read is tried again")
    check_tesseract_lookup()

    # With no OCR program installed, a scan is skipped with a warning that says how to
    # install one, and the rest of the folder is still read.
    r = subprocess.run([sys.executable, str(CS / "ingest.py"), str(EX / "orion-contracts"),
                        "--corpus", str(tmp / "no-ocr")], capture_output=True, text=True,
                       encoding="utf-8", env=dict(os.environ, CITATIONS_NO_OCR="1"))
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError:
        out = None
    if check(r.returncode == 0 and out is not None,
             "with no OCR program, a folder with a scan in it still reads", (r.stderr + r.stdout)[-300:]):
        w = "\n".join(out["warnings"])
        check("no OCR program is installed" in w and "winget install" in w,
              "the scan is named, with how to install OCR", w[:300])
        check(out["documents"] == 4 and out["ocr_documents"] == 0,
              "the other documents are read normally", f"documents={out['documents']}")


def phase_numbering(tmp: Path) -> None:
    """Clause numbers that a PDF stores apart from their clauses are put back in front of
    them. Page 1 is laid out like a Word export where the reader lists every number at
    the bottom of the page. Page 2 has to come through exactly as before: two columns
    with a wrapped line that is just "3.", and a numbered list already in order."""
    print("\nnumbering — clause numbers go back in front of their clauses")
    corpus = tmp / "numbering"
    code, out, err = run("ingest.py", str(FIX / "corpus-numbering"), "--corpus", str(corpus))
    if not check(code == 0 and out is not None, "numbered-clause fixture ingests", err[-300:]):
        return
    pages = []
    for n in (1, 2):
        r = subprocess.run([sys.executable, str(CS / "search.py"), "--show", f"d1:{n}", "--plain",
                            "--corpus", str(corpus)], capture_output=True, text=True, encoding="utf-8")
        pages.append(r.stdout)
    one, two = pages
    check("12.1. This Agreement shall remain" in one and "13. General" in one,
          "a clause number is put back in front of its clause", one[-300:])
    check("13.1.\n" not in one and not one.rstrip().endswith("13.1."),
          "no list of numbers is left at the bottom of the page", one[-300:])
    check("described in Section\n3.\nThe Supplier" in two,
          "a wrapped \"3.\" in a two-column page stays where it was", two[:300])
    check("are:\n1.\ndeliver the Products" in two and "3. Payment" not in two,
          "a numbered list that is already in order is left alone", two[:400])


def phase_hybrid(tmp: Path) -> None:
    """A corpus that mixes files on disk with documents captured from the web. This
    is the usual setup: one index and one answer citing both kinds. The web document
    has to keep its provenance through verify and into the rendered page."""
    print("\nhybrid \u2014 local files and a captured web document in one corpus")
    corpus = tmp / "hybrid"
    code, out, err = run("ingest.py", str(FIX / "corpus-hybrid"), "--corpus", str(corpus))
    if not check(code == 0 and out is not None, "hybrid corpus ingests", err[-300:]):
        return
    check(out["documents"] == 2, "sidecar is metadata, not a third document", f"documents={out['documents']}")
    check(out["web_documents"] == 1, "the captured document is recognised as web-sourced",
          f"web_documents={out['web_documents']}")
    work = tmp / "hybrid-answer.json"
    work.write_text((FIX / "hybrid-answer.json").read_text(encoding="utf-8"), encoding="utf-8")
    code, rep, err = run("verify.py", str(work), "--corpus", str(corpus))
    if not check(code == 0 and rep, "answer citing both kinds verifies clean", err[-300:]):
        return
    check(rep["verified"] == 2 and rep["failed"] == 0, "both citations located",
          f"verified={rep['verified']} failed={rep['failed']}")
    out_dir = tmp / "hybrid-report"
    code, rendered, err = run("render.py", str(work.with_suffix(".verified.json")),
                              "--corpus", str(corpus), "-o", str(out_dir))
    if not check(code == 0 and rendered, "hybrid report renders", err[-300:]):
        return
    html = (out_dir / "index.html").read_text(encoding="utf-8")
    check(rendered.get("documents_listed") == 2, "Sources tab lists every document in the corpus, cited or not",
          f"listed={rendered.get('documents_listed')}")
    check("law.cornell.edu/uscode/text/26/152" in html and "2026-09-20" in html,
          "web provenance (URL and retrieval date) reaches the page")
    check("engagement-letter.md" in html, "the local file reaches the page by filename")

    # the same bytes saved again from the web: the record of when they were saved follows
    again = tmp / "hybrid-again"
    shutil.copytree(FIX / "corpus-hybrid", again)
    run("ingest.py", str(again), "--corpus", str(tmp / "hybrid-again-corpus"))
    sidecar = again / "irc-152-excerpt.html.source.json"
    meta = json.loads(sidecar.read_text(encoding="utf-8"))
    meta["retrieved_at"] = "2027-01-05T09:00:00Z"
    sidecar.write_text(json.dumps(meta), encoding="utf-8")
    _, out, err = run("ingest.py", str(again), "--corpus", str(tmp / "hybrid-again-corpus"))
    web = [d for d in (out or {}).get("docs", []) if d.get("url")]
    check(bool(web) and web[0]["retrieved"] == "2027-01-05T09:00:00Z",
          "a page saved again keeps its new retrieval date", str(web)[:200] or err[-200:])

    # a regulation page that opens with its section heading gets that as its title,
    # instead of the file name (eCFR pages end the heading with a full stop)
    sys.path.insert(0, str(CS))
    from ingest import title_for  # noqa: E402
    got = title_for(Path("title-29-0a237027.html"), ["\u00a7 825.114 Inpatient care.\n\nInpatient care means an overnight stay."])
    check(got == "\u00a7 825.114 Inpatient care", "a section heading is used as the title", f"got {got!r}")
    got = [title_for(Path(f), ["study on tests assessing the abilities important for the"]) for f in
           ("USCODE-2023-title42-chap21-subchapVI-sec2000e-5-c402f4ab.pdf", "CFR-2024-title26-vol1-sec1-152-1.pdf")]
    check(got == ["42 U.S.C. \u00a7 2000e-5", "26 C.F.R. \u00a7 1.152-1"],
          "govinfo Code and CFR files are named from the file name, not the page's first line", f"got {got!r}")
    from ingest import _clean_meta  # noqa: E402
    got = [_clean_meta(t) for t in ("2025 Publication 525", "Microsoft Word - MSA_v3.docx", "untitled", "MSA_final_v2")]
    check(got == ["2025 Publication 525", None, None, None], "a PDF's own title is used, and file-name titles are ignored", f"got {got!r}")
    got = title_for(Path("p525.pdf"), ["Future Developments\nbody"], "2025 Publication 525: Taxable and Nontaxable Income")
    check(got.startswith("2025 Publication 525"), "the PDF's own title beats the first line of the page", f"got {got!r}")


def phase_registry(tmp: Path) -> None:
    print("\nregistry — concurrent sessions must not lose each other's corpora")
    import importlib, os
    os.environ["CITATIONS_REGISTRY"] = str(tmp / "registry" / "corpora.json")
    sys.path.insert(0, str(CS))
    import _common
    importlib.reload(_common)
    try:
        # session A loads the empty registry, session B saves an entry, then A saves its stale copy
        stale = _common.load_registry()
        _common.save_registry({"corpora": {"b-corpus": {"path": str(tmp / "b")}}})
        stale["corpora"]["a-corpus"] = {"path": str(tmp / "a")}
        _common.save_registry(stale)
        now = _common.load_registry()["corpora"]
        check("a-corpus" in now and "b-corpus" in now,
              "a stale save merges instead of deleting another session's entry", str(sorted(now)))
        check(_common.forget_registry("b-corpus") and "b-corpus" not in _common.load_registry()["corpora"],
              "forget removes exactly the named entry")
        try:
            _common.corpus_root("no-such-corpus")
            check(False, "an unregistered bare name fails loudly instead of becoming ./name")
        except SystemExit as e:
            check("no corpus named" in str(e), "an unregistered bare name fails loudly instead of becoming ./name", str(e)[:120])
        # local files have "source": null, not a missing key, and that used to crash new/show
        code, out, err = run("corpus.py", "new", "local-docs", str(tmp / "local"),
                             "--describe", "files from this computer", "--from", str(FIX / "corpus"))
        check(code == 0 and out and out.get("registered") == "local-docs",
              "corpus new works on local files", err[-300:])
        code, out, err = run("corpus.py", "show", "local-docs")
        check(code == 0 and out and out.get("docs"), "corpus show lists local files", err[-300:])
        code, _, err = run("corpus.py", "list")
        check(code == 0, "corpus list works with a local-files corpus", err[-300:])
        code, out, err = run("corpus.py", "new", "no-folder-given")
        want = tmp / "registry" / "collections" / "no-folder-given" / ".citations"
        got = _common.load_registry()["corpora"].get("no-folder-given", {}).get("path")
        check(code == 0 and got == str(want.resolve()),
              "with no folder, a collection goes beside the registry", f"{got} {err[-200:]}")
    finally:
        del os.environ["CITATIONS_REGISTRY"]
        importlib.reload(_common)


def phase_encoding() -> None:
    """Every text file the scripts read or write says it's UTF-8. Without that, Windows
    uses its old code page: curly quotes and section signs crash, or quietly turn into
    the wrong characters. This reads the code rather than running it, so it also covers
    paths the other tests don't reach."""
    import ast
    print("\nencoding — every text read and write says UTF-8")
    root = SKILL.parent.parent.parent
    files = [*sorted(CS.glob("*.py")), Path(__file__), root / "evals" / "run.py"]
    bad = []
    for f in files:
        if not f.exists():
            continue
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
            owner = fn.value.id if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) else ""
            kw = {k.arg for k in node.keywords}
            if name in ("read_text", "write_text"):
                needs = True
            elif name in ("open", "fdopen") and owner in ("", "os", "io"):
                mode = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "mode"), None)
                needs = not (isinstance(mode, ast.Constant) and "b" in str(mode.value))
            elif name == "run" and owner == "subprocess":
                needs = any(k.arg in ("text", "universal_newlines") for k in node.keywords)
            else:
                continue
            if needs and "encoding" not in kw:
                bad.append(f"{f.name}:{node.lineno} {name}()")
    check(not bad, "encoding: no text read or write relies on the system's default encoding",
          ", ".join(bad[:8]))


def phase_plugin() -> None:
    """The repo installs as a Claude Code plugin. Its two manifests have to point at this
    skill, and neither may set a version: with one set, installs stay on the old copy
    until someone remembers to change it."""
    print("\nplugin — the repo installs as a Claude Code plugin")
    root = SKILL.parent.parent.parent
    try:
        plugin = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        market = json.loads((root / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        check(False, "plugin: both manifests load", str(e))
        return
    check(True, "plugin: both manifests load")
    entry = next((p for p in market.get("plugins", []) if p.get("name") == plugin.get("name")), None)
    check(entry is not None and entry.get("source") == "./",
          "plugin: the marketplace lists this repo as the plugin", str(market.get("plugins"))[:200])
    dirs = [root / d for d in plugin.get("skills", [])]
    check(any((d / SKILL.name / "SKILL.md").exists() for d in dirs),
          "plugin: its skills path leads to this SKILL.md", str(plugin.get("skills")))
    check("version" not in plugin and not (entry or {}).get("version"),
          "plugin: no version is pinned, so installs follow new commits")
    sys.path.insert(0, str(CS))
    import _common
    pins = [_common.PYMUPDF, *_common.PYOBJC]
    check(all("==" in p for p in pins), "plugin: every package it installs is pinned to one version", str(pins))
    readme = (root / "README.md").read_text(encoding="utf-8")
    check(all(p.split("==")[1] in readme for p in pins),
          "plugin: the README names the versions it installs", str(pins))
    body = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    front = body.split("---")[1]
    desc = " ".join(front.split("description: >", 1)[1].split("allowed-tools:", 1)[0].split())
    # disable-model-invocation would also stop the typed command working in Cowork, which
    # runs a typed skill by having Claude load it. The description keeps it typed-only.
    check("disable-model-invocation" not in front and "Run only when the user types /use-citations." in desc,
          "plugin: the skill runs only when typed, by its description, so typing it works in Cowork too",
          desc[-160:])
    started = " ".join(body.split("## How it is started", 1)[1].split("\n## ", 1)[0].split())
    check("stop here" in started and "answer their message as you normally would" in started,
          "plugin: if Claude loads it without the command being typed, it stops and answers normally")
    check('SK="${CLAUDE_SKILL_DIR}"' in body and "SK=~/" not in body,
          "plugin: SKILL.md finds its folder through ${CLAUDE_SKILL_DIR}, not a fixed path")


def phase_evals() -> None:
    """The public eval set should load and score. By my own rule it contains none
    of the questions I used while building the skill."""
    print("\nevals \u2014 the public question set")
    evals = SKILL.parent.parent.parent / "evals"
    qfile = evals / "questions.json"
    if not qfile.exists():
        record(SKIP, "evals: no question set present")
        return
    qs = json.loads(qfile.read_text(encoding="utf-8"))["questions"]
    check(len(qs) >= 24, f"evals: at least two dozen questions ({len(qs)})")
    check(all(q.get("source_url") and q.get("retrieved") for q in qs),
          "evals: every question records its public source and pull date")

    r = subprocess.run([sys.executable, str(evals / "run.py"), "list"], capture_output=True, text=True, encoding="utf-8")
    check(r.returncode == 0 and f"{len(qs)} questions" in r.stdout, "evals: harness lists the set")
    tmp_out = Path(tempfile.mkdtemp(prefix="evals-")) / "RESULTS.md"
    r = subprocess.run([sys.executable, str(evals / "run.py"), "score", "--out", str(tmp_out)],
                       capture_output=True, text=True, encoding="utf-8")
    check(r.returncode in (0, 1) and tmp_out.exists(), "evals: harness scores without touching the committed scorecard",
          r.stderr[-200:])
    check((evals / "RESULTS.md").exists(), "evals: committed RESULTS.md is present")


def check_js(page: Path, name: str) -> None:
    if not shutil.which("node"):
        record(SKIP, name, "node not installed")
        return
    html = page.read_text(encoding="utf-8")
    try:
        js = html.split("<script>\n(function(){", 1)[1].rsplit("})();\n</script>", 1)[0]
    except IndexError:
        check(False, name, "could not locate the page script")
        return
    tmp = page.parent / "_check.js"
    tmp.write_text("(function(){" + js + "})", encoding="utf-8")
    r = subprocess.run(["node", "--check", str(tmp)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    check(r.returncode == 0, name, r.stderr[:200])
    tmp.unlink(missing_ok=True)


# ------------------------------------------------------------------ phase 3

PRIV = SKILL.parent.parent.parent / "private" / "examples"
# The list of private answers to re-check, and how many citations each should verify,
# lives in private/examples/web-checks.json. I keep the names out of this file because
# they describe private questions. Without that file the phase skips, as it will on any
# other machine.
WEB_CHECKS = PRIV / "web-checks.json"


def phase_web() -> None:
    print("\nweb — captured corpora, if they are on this machine")
    sys.path.insert(0, str(CS))
    from _common import load_registry  # noqa: E402

    registered = load_registry()["corpora"]
    if not WEB_CHECKS.exists():
        record(SKIP, "no private web checks on this machine")
        return
    checks = json.loads(WEB_CHECKS.read_text(encoding="utf-8")).get("checks", [])
    for item in checks:
        name, answer, expected = item["corpus"], PRIV / item["answer"], item["citations"]
        if not answer.exists():
            record(SKIP, f"{name}: private answer not present on this machine")
            continue
        if name not in registered or not Path(registered[name]["path"], "index.json").exists():
            record(SKIP, f"{name}: not registered here")
            continue
        code, report, err = run("verify.py", str(answer), "--corpus", name)
        if not check(code == 0 and report, f"{name}: verifies clean", err[-300:]):
            continue
        check(report["verified"] == expected, f"{name}: {expected} citations verified",
              f"got {report['verified']}")


# ---------------------------------------------------------------------- main

def phase_followup(tmp: Path) -> None:
    print("\nfollow-up — a second question lands in the same report")
    corpus = tmp / "followup"
    code, _, err = run("ingest.py", str(FIX / "corpus"), "--corpus", str(corpus))
    if not check(code == 0, "fixture corpus ingests for the follow-up test", err[-200:]):
        return
    work = tmp / "fu"
    work.mkdir()
    answer = work / "answer.json"
    q1 = {"type": "claim", "text": "Either party can end the agreement on sixty days' notice.",
          "cites": [{"doc": "notice-provisions",
                     "quote": "Either party may terminate this Agreement for convenience upon sixty (60) days' prior written notice to the other party."}]}
    first = {"question": "What notice ends the agreement?", "summary": "Sixty days' notice, from either party.",
             "meta": {"title": "Ending the agreement", "report_id": "notice-test",
                      "searches": [{"q": "terminate for convenience", "for": "confirm"},
                                   {"q": "may not terminate", "for": "contradict"}]},
             "blocks": [q1], "gaps": []}
    answer.write_text(json.dumps(first), encoding="utf-8")
    code, _, err = run("verify.py", str(answer), "--corpus", str(corpus))
    code, out, err = run("render.py", str(answer.with_suffix(".verified.json")), "--corpus", str(corpus),
                         "-o", str(work / "report"))
    if not check(code == 0 and out, "first question renders", err[-300:]):
        return
    check(out.get("report") == "notice-test", "the report takes the name the answer gave it", f"got {out.get('report')}")
    check(out.get("follow_up", "").startswith("/use-citations follow-up notice-test"),
          "the render output gives the follow-up command")

    url = "https://claude.ai/artifact/TESTfollowup123"
    code, _, err = run("report.py", "record", str(work / "report"), "--url", url)
    check(code == 0, "the published link is recorded against the report", err[-200:])
    for ref in ("notice-test", url):
        code, found, err = run("report.py", "find", ref)
        check(code == 0 and found and found.get("answer") == str(answer.resolve()),
              f"the report is found by {'name' if ref == 'notice-test' else 'link'}", err[-200:])
    code, found, _ = run("report.py", "find", "no-such-report")
    check(code == 1 and found and found.get("candidates") is not None,
          "an unknown name fails and lists the reports that do exist")

    # the follow-up: the first question moves into "turns" and the second is appended
    q2 = {"type": "claim", "text": "Ending it early costs half the remaining commitment.",
          "cites": [{"doc": "notice-provisions",
                     "quote": "Customer shall pay an early termination fee equal to fifty percent (50%) of the remaining minimum commitment as of the effective date of termination."}]}
    two = {"meta": {k: v for k, v in first["meta"].items() if k != "searches"},
           "turns": [{"question": first["question"], "summary": first["summary"], "blocks": [q1],
                      "searches": first["meta"]["searches"], "gaps": []},
                     {"question": "And what does ending it early cost?", "summary": "Half the remaining commitment.",
                      "asked": "2026-09-22", "blocks": [q2],
                      "searches": [{"q": "early termination fee", "for": "confirm"}], "gaps": []}]}
    answer.write_text(json.dumps(two), encoding="utf-8")
    code, rep, err = run("verify.py", str(answer), "--corpus", str(corpus))
    if not check(code == 0 and rep, "a two-question answer verifies", err[-300:]):
        return
    ledger = json.loads(answer.with_suffix(".verified.json").read_text(encoding="utf-8"))["verification"]["ledger"]
    check([e["at"] for e in ledger] == ["block0", "block1"],
          "citation locations run on across questions", str([e["at"] for e in ledger]))
    check(any(w.get("at") == "turn1" and "none marked" in w["problem"] for w in rep["warning_details"]),
          "a follow-up with no search for contrary evidence is flagged on its own")
    code, out, err = run("render.py", str(answer.with_suffix(".verified.json")), "--corpus", str(corpus),
                         "-o", str(work / "report"))
    if not check(code == 0 and out, "the two-question report renders", err[-300:]):
        return
    check(out.get("report") == "notice-test" and out.get("questions") == 2,
          "the follow-up keeps the report's name", f"{out.get('report')}, {out.get('questions')} questions")
    _, found, _ = run("report.py", "find", "notice-test")
    check(found and found.get("questions") == 2 and found.get("url") == url,
          "the record shows two questions and keeps the link")

    v = json.loads(answer.with_suffix(".verified.json").read_text(encoding="utf-8"))
    v["turns"][1]["blocks"][0]["cites"][0]["quote"] += " And more."
    stale = work / "stale.verified.json"
    stale.write_text(json.dumps(v), encoding="utf-8")
    code, _, _ = run("render.py", str(stale), "--corpus", str(corpus), "-o", str(work / "stale"))
    check(code != 0, "a follow-up edited after checking is refused")

    other = tmp / "fu-other"
    other.mkdir()
    (other / "answer.json").write_text(json.dumps(first), encoding="utf-8")
    run("verify.py", str(other / "answer.json"), "--corpus", str(corpus))
    _, out, _ = run("render.py", str(other / "answer.verified.json"), "--corpus", str(corpus), "-o", str(other / "report"))
    check(out and out.get("report") == "notice-test-2", "a second report can't take a name in use",
          f"got {out and out.get('report')}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="citations-tests-") as td:
        tmp = Path(td)
        # render.py records every report it makes; keep test runs out of the real list
        os.environ["CITATIONS_REPORTS"] = str(tmp / "reports.json")
        phase_adversarial(tmp)
        phase_search(tmp)
        phase_integration(tmp)
        phase_scans(tmp)
        phase_numbering(tmp)
        phase_hybrid(tmp)
        phase_fetch(tmp)
        phase_extraction(tmp)
        phase_registry(tmp)
        phase_followup(tmp)
        phase_encoding()
        phase_plugin()
        phase_evals()
        phase_web()

    passed = sum(1 for s, _, _ in results if s == PASS)
    failed = [r for r in results if r[0] == FAIL]
    skipped = sum(1 for s, _, _ in results if s == SKIP)
    print(f"\n{passed} passed, {len(failed)} failed, {skipped} skipped")
    if failed:
        print("\nfailures:")
        for _, name, detail in failed:
            print(f"  ✗ {name}" + (f"\n      {detail}" if detail else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
