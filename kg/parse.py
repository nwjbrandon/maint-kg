"""Stage 3: parse Markdown/PDF documents into sections, chunk them, embed the chunks.

Chunking: one chunk per section; sections under MIN_TOKENS are merged into the next one,
sections over MAX_TOKENS are split on paragraph boundaries. A document whose sha256 is
unchanged since the last run is skipped.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import config, db, embed

MAX_TOKENS = 800
MIN_TOKENS = 40
KNOWN_HEADINGS = ["Narrative", "Actions Taken", "Root Cause", "Follow-up", "Purpose", "Safety", "Procedure", "Records",
                  "Revision history", "Scope"]
HEADING_RE = re.compile(r"^\s*(?:\d+\.\s*)?(" + "|".join(re.escape(h) for h in KNOWN_HEADINGS) + r")\s*$", re.I)


def ntokens(text: str) -> int:
    return int(len(text.split()) * 1.3) + 1


@dataclass
class Section:
    title: str
    text: str
    page: int | None = None


@dataclass
class Parsed:
    doc_id: str
    type: str
    title: str
    path: str
    sha256: str
    sections: list[Section] = field(default_factory=list)


def doc_meta(path: Path) -> tuple[str, str]:
    stem = path.stem
    if stem.startswith("IR-"):
        return f"DOC-{stem}", "incident_report"
    if stem.startswith("SOP-"):
        return f"DOC-{stem}", "sop"
    return f"DOC-{stem}", "document"


def parse_markdown(text: str) -> tuple[str, list[Section]]:
    title, sections, cur = "", [], Section("Header", "")
    for line in text.splitlines():
        m = re.match(r"^(#{1,3})\s+(.*)", line)
        if m and len(m.group(1)) == 1 and not title:
            title = m.group(2).strip()
            cur.text += line + "\n"
        elif m:
            sections.append(cur)
            cur = Section(re.sub(r"^\d+\.\s*", "", m.group(2).strip()), line + "\n")
        else:
            cur.text += line + "\n"
    sections.append(cur)
    return title, [s for s in sections if s.text.strip()]


def pdf_pages(path: Path) -> list[str]:
    try:  # docling if installed (uv sync --extra docling), else pypdf
        from docling.document_converter import DocumentConverter  # type: ignore
        res = DocumentConverter().convert(str(path))
        return [res.document.export_to_markdown()]
    except ImportError:
        from pypdf import PdfReader
        return [p.extract_text() or "" for p in PdfReader(str(path)).pages]


BULLET_RE = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+")


def unwrap_bullets(text: str) -> str:
    """Re-join list items that the PDF text layer broke across lines ("... a fixed position under\nsupervision.")."""
    out: list[str] = []
    for line in text.splitlines():
        prev = out[-1] if out else ""
        if (line.strip() and out and BULLET_RE.match(prev) and not BULLET_RE.match(line)
                and not prev.rstrip().endswith((".", ":", ";")) and not HEADING_RE.match(line)):
            out[-1] = prev.rstrip() + " " + line.strip()
        else:
            out.append(line)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def parse_pdf(path: Path) -> tuple[str, list[Section]]:
    title, sections, cur = "", [], Section("Header", "", 1)
    for pno, page in enumerate(pdf_pages(path), 1):
        for line in page.splitlines():
            if line.lstrip().startswith("#"):
                t, secs = parse_markdown(page)  # docling markdown
                return t, secs
            if not title and line.strip():
                title = line.strip()
                cur.text += f"# {title}\n"
                continue
            m = HEADING_RE.match(line)
            if m:
                sections.append(cur)
                cur = Section(m.group(1), f"## {m.group(1)}\n", pno)
            else:
                cur.text += line + "\n"
    sections.append(cur)
    for s in sections:
        s.text = unwrap_bullets(s.text)
    return title, [s for s in sections if s.text.strip()]


def parse_file(path: Path) -> Parsed:
    raw = path.read_bytes()
    doc_id, dtype = doc_meta(path)
    title, sections = parse_pdf(path) if path.suffix == ".pdf" else parse_markdown(raw.decode())
    return Parsed(doc_id, dtype, title or path.stem, str(path.relative_to(config.ROOT)), hashlib.sha256(raw).hexdigest(), sections)


def chunk(sections: list[Section]) -> list[Section]:
    merged: list[Section] = []
    carry: Section | None = None
    for s in sections:
        if carry:
            s = Section(f"{carry.title} / {s.title}", carry.text.rstrip() + "\n\n" + s.text, carry.page or s.page)
            carry = None
        if ntokens(s.text) < MIN_TOKENS and s is not sections[-1]:
            carry = s
            continue
        merged.append(s)
    if carry:
        if merged:
            last = merged[-1]
            merged[-1] = Section(f"{last.title} / {carry.title}", last.text.rstrip() + "\n\n" + carry.text, last.page)
        else:
            merged.append(carry)
    out: list[Section] = []
    for s in merged:
        if ntokens(s.text) <= MAX_TOKENS:
            out.append(s)
            continue
        buf = ""
        for para in re.split(r"\n\s*\n", s.text):
            if buf and ntokens(buf + para) > MAX_TOKENS:
                out.append(Section(s.title, buf, s.page))
                buf = ""
            buf += para + "\n\n"
        if buf.strip():
            out.append(Section(s.title, buf, s.page))
    return out


def documents() -> list[Path]:
    return sorted((config.GENERATED / "incidents").glob("*.md")) + sorted((config.GENERATED / "incidents").glob("*.pdf")) \
        + sorted((config.GENERATED / "sops").glob("*.md"))


PARSER_VERSION = 3  # bump when parsing/chunking changes, so unchanged files are re-parsed
PDF_PARSER_VERSION = 2  # v2: re-join bullets wrapped by the PDF text layer


def content_key(sha: str, path: str) -> str:
    """Key for downstream caches (extraction): changes when the file or the text we get from it changes."""
    return f"{sha}:pdf{PDF_PARSER_VERSION}" if path.endswith(".pdf") else sha


def run():
    existing = {r["id"]: r["sha"] for r in db.run(
        "MATCH (d:Document) RETURN d.id AS id, d.sha256 + ':' + toString(coalesce(d.parser_version, 1)) AS sha")}
    new = skipped = 0
    for path in documents():
        p = parse_file(path)
        if existing.get(p.doc_id) == f"{p.sha256}:{PARSER_VERSION}":
            skipped += 1
            continue
        chunks = chunk(p.sections)
        vecs = embed.passages([f"{p.title}\n{c.text}" for c in chunks])
        rows = [{"id": f"{p.doc_id}#c{i}", "n": i, "text": c.text.strip(), "section": c.title, "page": c.page, "embedding": v}
                for i, (c, v) in enumerate(zip(chunks, vecs))]
        db.run("MATCH (d:Document {id:$id})<-[:PART_OF]-(c:Chunk) DETACH DELETE c", id=p.doc_id)
        db.run("""MERGE (d:Node {id:$id}) SET d:Document, d.type=$type, d.path=$path, d.title=$title, d.sha256=$sha, d.parser_version=$pv, d.content_key=$ck
                  WITH d UNWIND $rows AS r
                  MERGE (c:Node {id:r.id}) SET c:Chunk, c.n=r.n, c.text=r.text, c.section=r.section, c.page=r.page, c.doc_id=$id
                  WITH c, d, r CALL db.create.setNodeVectorProperty(c, 'embedding', r.embedding)
                  MERGE (c)-[:PART_OF]->(d)""", id=p.doc_id, type=p.type, path=p.path, title=p.title, sha=p.sha256, pv=PARSER_VERSION, ck=content_key(p.sha256, p.path), rows=rows)
        new += 1
    n_chunks = db.run("MATCH (c:Chunk) RETURN count(c) AS c")[0]["c"]
    print(f"documents: {new} parsed, {skipped} unchanged (skipped); {n_chunks} chunks in graph")
