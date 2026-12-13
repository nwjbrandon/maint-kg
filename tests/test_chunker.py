from kg.parse import MAX_TOKENS, Section, chunk, ntokens, parse_markdown

DOC = """# Incident Report IR-9999

**Report No.:** IR-9999
**Date/Time:** 2025-01-01 10:00

## Narrative
Short narrative.

## Actions Taken
- did a thing

## Root Cause
Unknown.
"""


def test_sections_by_heading():
    title, secs = parse_markdown(DOC)
    assert title == "Incident Report IR-9999"
    assert [s.title for s in secs] == ["Header", "Narrative", "Actions Taken", "Root Cause"]


def test_small_sections_are_merged():
    _, secs = parse_markdown(DOC)
    out = chunk(secs)
    assert len(out) < len(secs)
    assert "Short narrative." in "".join(c.text for c in out)
    assert "Unknown." in out[-1].text  # nothing dropped at the end


def test_large_sections_are_split_on_paragraphs():
    big = "\n\n".join(("word " * 120).strip() for _ in range(12))
    out = chunk([Section("Big", big)])
    assert len(out) > 1
    assert all(ntokens(c.text) <= MAX_TOKENS + 200 for c in out)
    assert sum(c.text.count("word") for c in out) == 12 * 120


def test_text_is_preserved_in_order():
    _, secs = parse_markdown(DOC)
    joined = " ".join(c.text for c in chunk(secs))
    assert joined.index("Narrative") < joined.index("Actions Taken") < joined.index("Root Cause")


def test_unwrap_bullets_joins_pdf_wrapped_items():
    from kg.parse import unwrap_bullets
    text = "## Actions Taken\n- switched the valve to a fixed position under\nsupervision.\n- Applied LOTO.\n"
    assert unwrap_bullets(text) == "## Actions Taken\n- switched the valve to a fixed position under supervision.\n- Applied LOTO.\n"
