#!/usr/bin/env python3
"""
gdocs.py — Create and update formatted Google Docs from Markdown via gws CLI.

All Google API calls go through the `gws` CLI (subprocess). No pip dependencies.
Auth is handled by gws with GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND=file.
"""

import argparse
import json
import math
import os
import re
import subprocess
import sys
import time

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAX_REQUESTS_PER_BATCH = 150
BATCH_DELAY_SECONDS = 2
TABLE_POST_CREATE_DELAY = 3
LARGE_DOC_CHUNK_SIZE = 20_000  # bytes — chunk text inserts above this
MAX_RETRIES = 3
RETRY_BASE_DELAY = 2  # seconds; exponential backoff: 2, 4, 8

DEFAULT_FONT = "Arial"
DEFAULT_CODE_FONT = "Consolas"

BULLET_PRESETS = {
    "bullet": "BULLET_DISC_CIRCLE_SQUARE",
    "numbered": "NUMBERED_DECIMAL_ALPHA_ROMAN",
}

# ---------------------------------------------------------------------------
# gws API wrapper
# ---------------------------------------------------------------------------

def gws_api(path, params=None, body=None):
    """Call gws CLI and return parsed JSON response.

    Args:
        path: Space-separated gws command path, e.g. "docs documents create".
        params: Dict of query/path params passed via --params.
        body: Dict/list payload passed via --json.

    Returns:
        Parsed JSON from gws stdout.

    Raises:
        Exception on non-zero exit or unparseable output.
    """
    cmd = ["gws"] + path.split()
    env = {**os.environ, "GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND": "file"}
    if params:
        cmd.extend(["--params", json.dumps(params)])
    if body:
        cmd.extend(["--json", json.dumps(body)])

    result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if result.returncode != 0:
        _check_auth_error(result.stderr + " " + result.stdout)
        raise Exception(f"gws error: {result.stderr.strip()}")
    return json.loads(result.stdout)


def gws_api_retry(path, params=None, body=None):
    """gws_api with exponential-backoff retry (2s, 4s, 8s)."""
    last_err = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            return gws_api(path, params=params, body=body)
        except Exception as exc:
            last_err = exc
            if attempt < MAX_RETRIES:
                delay = RETRY_BASE_DELAY * (2 ** attempt)
                time.sleep(delay)
    _check_auth_error(str(last_err))
    raise last_err


def _check_auth_error(error_msg):
    """Check if an error is an auth failure and print helpful message."""
    auth_indicators = ["invalid_grant", "401", "token expired", "unauthorized"]
    if any(indicator in error_msg.lower() for indicator in auth_indicators):
        print(json.dumps({
            "status": "error",
            "error": "Google auth expired. Re-authenticate with:\n"
                     "  GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND=file gws auth login "
                     '--scopes "https://www.googleapis.com/auth/documents,'
                     'https://www.googleapis.com/auth/drive"'
        }), file=sys.stdout)
        sys.exit(10)  # Exit code 10 = auth error


# ---------------------------------------------------------------------------
# Markdown parser
# ---------------------------------------------------------------------------

# Regex patterns for inline formatting
RE_BOLD = re.compile(r"\*\*(.+?)\*\*(?!\*)")
RE_ITALIC = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
RE_INLINE_CODE = re.compile(r"`([^`]+)`")

# Block-level patterns
RE_HEADING = re.compile(r"^(#{1,4})\s+(.+)$")
RE_HR = re.compile(r"^---+\s*$")
RE_CODE_FENCE = re.compile(r"^```(\w*)$")
RE_BULLET = re.compile(r"^[-*+]\s+(.+)$")
RE_NUMBERED = re.compile(r"^\d+\.\s+(.+)$")
RE_TABLE_ROW = re.compile(r"^\|(.+)\|$")
RE_TABLE_SEP = re.compile(r"^\|[\s\-:|]+\|$")


def parse_inline_formats(text):
    """Extract inline bold, italic, code from *text* and return (plain, formats).

    Returns:
        (plain_text, [(start, end, type), ...]) where offsets are into plain_text.
    """
    # We process in a specific order: code first (so markers inside code are ignored),
    # then bold (** before * to avoid ambiguity), then italic.
    segments = []  # (original_start, original_end, plain_text_piece, fmt_type)

    # Step 1: find all code spans — these take priority
    code_spans = [(m.start(), m.end(), m.group(1), "code") for m in RE_INLINE_CODE.finditer(text)]

    # Step 2: remove code spans from text for bold/italic parsing
    # We'll work with a mask approach: build plain text incrementally
    # Actually, let's do a simpler multi-pass approach:
    # Parse all three, then resolve overlaps (code wins).

    bold_spans = [(m.start(), m.end(), m.group(1), "bold") for m in RE_BOLD.finditer(text)]
    # For italic, we need to avoid matching inside bold markers
    italic_spans = [(m.start(), m.end(), m.group(1), "italic") for m in RE_ITALIC.finditer(text)]

    # Build plain text by stripping markers left-to-right
    # We collect (orig_start, orig_end, replacement, type) sorted by position
    all_matches = []
    for m in RE_INLINE_CODE.finditer(text):
        all_matches.append((m.start(), m.end(), m.group(1), "code"))
    for m in RE_BOLD.finditer(text):
        inner = m.group(1)
        end = m.end()
        # Handle **bold *italic*** where non-greedy ** splits *** as **+*
        # If there's a * right after the match and extending creates valid italic inside
        if end < len(text) and text[end] == '*' and '*' in inner:
            extended = inner + '*'
            if list(RE_ITALIC.finditer(extended)):
                inner = extended
                end += 1
        all_matches.append((m.start(), end, inner, "bold"))
    for m in RE_ITALIC.finditer(text):
        all_matches.append((m.start(), m.end(), m.group(1), "italic"))

    # Sort by start position; on tie, longer match first (bold before italic)
    all_matches.sort(key=lambda x: (x[0], -(x[1] - x[0])))

    # Remove overlapping matches — earlier/longer wins, code always wins
    used = set()  # set of character indices already claimed
    filtered = []
    # First pass: code spans (highest priority)
    for s, e, repl, fmt in all_matches:
        if fmt == "code":
            overlap = any(i in used for i in range(s, e))
            if not overlap:
                filtered.append((s, e, repl, fmt))
                used.update(range(s, e))
    # Second pass: bold
    for s, e, repl, fmt in all_matches:
        if fmt == "bold":
            overlap = any(i in used for i in range(s, e))
            if not overlap:
                filtered.append((s, e, repl, fmt))
                used.update(range(s, e))
    # Third pass: italic
    for s, e, repl, fmt in all_matches:
        if fmt == "italic":
            overlap = any(i in used for i in range(s, e))
            if not overlap:
                filtered.append((s, e, repl, fmt))
                used.update(range(s, e))

    filtered.sort(key=lambda x: x[0])

    # Post-process: detect italic markers nested inside bold spans
    extra_nested = {}  # (orig_start, orig_end) -> [(rel_start, rel_end), ...]
    new_filtered = []
    for s, e, repl, fmt in filtered:
        if fmt == "bold":
            inner_matches = list(RE_ITALIC.finditer(repl))
            if inner_matches:
                new_repl = repl
                cumulative_offset = 0
                positions = []
                for im in inner_matches:
                    adj_start = im.start() - cumulative_offset
                    adj_end = im.end() - cumulative_offset
                    inner_text = im.group(1)
                    new_repl = new_repl[:adj_start] + inner_text + new_repl[adj_end:]
                    positions.append((adj_start, adj_start + len(inner_text)))
                    cumulative_offset += 2
                extra_nested[(s, e)] = positions
                new_filtered.append((s, e, new_repl, fmt))
            else:
                new_filtered.append((s, e, repl, fmt))
        else:
            new_filtered.append((s, e, repl, fmt))
    filtered = new_filtered

    # Build plain text and map format offsets
    plain = []
    formats = []
    pos = 0  # position in original text
    plain_pos = 0  # position in plain text

    for orig_start, orig_end, repl, fmt in filtered:
        # Append text before this match
        before = text[pos:orig_start]
        plain.append(before)
        plain_pos += len(before)

        # Append the replacement (inner text)
        fmt_start = plain_pos
        plain.append(repl)
        plain_pos += len(repl)
        fmt_end = plain_pos
        formats.append((fmt_start, fmt_end, fmt))

        # Add nested italic formats for bold spans
        if fmt == "bold" and (orig_start, orig_end) in extra_nested:
            for rel_start, rel_end in extra_nested[(orig_start, orig_end)]:
                formats.append((fmt_start + rel_start, fmt_start + rel_end, "italic"))

        pos = orig_end

    # Append remaining text
    plain.append(text[pos:])

    return "".join(plain), formats


def parse_markdown(md_text):
    """Parse markdown text into a list of block dicts.

    Returns:
        List of block dicts with keys: type, and type-specific fields.
    """
    lines = md_text.split("\n")
    blocks = []
    i = 0

    while i < len(lines):
        line = lines[i]

        # --- Code fence ---
        fence_match = RE_CODE_FENCE.match(line)
        if fence_match:
            lang = fence_match.group(1) or ""
            code_lines = []
            i += 1
            while i < len(lines) and not RE_CODE_FENCE.match(lines[i]):
                code_lines.append(lines[i])
                i += 1
            i += 1  # skip closing fence
            blocks.append({
                "type": "code_block",
                "text": "\n".join(code_lines),
                "lang": lang,
            })
            continue

        # --- Horizontal rule ---
        if RE_HR.match(line):
            blocks.append({"type": "horizontal_rule"})
            i += 1
            continue

        # --- Heading ---
        heading_match = RE_HEADING.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            raw = heading_match.group(2).strip()
            plain, formats = parse_inline_formats(raw)
            blocks.append({
                "type": "heading",
                "level": level,
                "text": plain,
                "formats": formats,
            })
            i += 1
            continue

        # --- Table ---
        table_match = RE_TABLE_ROW.match(line)
        if table_match:
            rows = []
            while i < len(lines) and RE_TABLE_ROW.match(lines[i]):
                # Skip separator rows (|---|---|)
                if RE_TABLE_SEP.match(lines[i]):
                    i += 1
                    continue
                cells = [c.strip() for c in lines[i].split("|")[1:-1]]
                rows.append(cells)
                i += 1
            # Pad rows to uniform column count
            if rows:
                max_cols = max(len(r) for r in rows)
                for row in rows:
                    while len(row) < max_cols:
                        row.append("")
            blocks.append({"type": "table", "rows": rows})
            continue

        # --- Bullet list item ---
        bullet_match = RE_BULLET.match(line)
        if bullet_match:
            raw = bullet_match.group(1)
            plain, formats = parse_inline_formats(raw)
            blocks.append({
                "type": "paragraph",
                "text": plain,
                "formats": formats,
                "list_type": "bullet",
            })
            i += 1
            continue

        # --- Numbered list item ---
        num_match = RE_NUMBERED.match(line)
        if num_match:
            raw = num_match.group(1)
            plain, formats = parse_inline_formats(raw)
            blocks.append({
                "type": "paragraph",
                "text": plain,
                "formats": formats,
                "list_type": "numbered",
            })
            i += 1
            continue

        # --- Blank line ---
        if line.strip() == "":
            blocks.append({"type": "blank"})
            i += 1
            continue

        # --- Paragraph (default) ---
        raw = line.strip()
        plain, formats = parse_inline_formats(raw)
        blocks.append({
            "type": "paragraph",
            "text": plain,
            "formats": formats,
        })
        i += 1

    return blocks


# ---------------------------------------------------------------------------
# Google Docs request builders
# ---------------------------------------------------------------------------

def hex_to_rgb(hex_color):
    """Convert hex color string (e.g. '2E75B6' or '#2E75B6') to RGB floats."""
    hex_color = hex_color.lstrip("#")
    return {
        "red": int(hex_color[0:2], 16) / 255,
        "green": int(hex_color[2:4], 16) / 255,
        "blue": int(hex_color[4:6], 16) / 255,
    }


def build_insert_text_request(text, index):
    """Build an insertText request."""
    return {
        "insertText": {
            "location": {"index": index},
            "text": text,
        }
    }


def build_paragraph_style_request(style_name, start, end):
    """Build updateParagraphStyle request for heading styles."""
    return {
        "updateParagraphStyle": {
            "range": {"startIndex": start, "endIndex": end},
            "paragraphStyle": {"namedStyleType": style_name},
            "fields": "namedStyleType",
        }
    }


def build_text_style_request(start, end, style, fields):
    """Build updateTextStyle request."""
    return {
        "updateTextStyle": {
            "range": {"startIndex": start, "endIndex": end},
            "textStyle": style,
            "fields": fields,
        }
    }


def build_bullet_request(start, end, preset):
    """Build createParagraphBullets request."""
    return {
        "createParagraphBullets": {
            "range": {"startIndex": start, "endIndex": end},
            "bulletPreset": preset,
        }
    }


def build_insert_table_request(rows, cols, index):
    """Build insertTable request."""
    return {
        "insertTable": {
            "rows": rows,
            "columns": cols,
            "location": {"index": index},
        }
    }


def build_insert_hr_request(index):
    """Build insertHorizontalRule request (inserts at a paragraph boundary)."""
    return {
        "insertText": {
            "location": {"index": index},
            "text": "\n",
        }
    }


# ---------------------------------------------------------------------------
# Segment/chunk helpers
# ---------------------------------------------------------------------------

def split_blocks_by_tables(blocks):
    """Split blocks into segments separated by tables.

    Returns list of segments, each being either:
        ("text", [blocks...])  — contiguous text blocks
        ("table", block)       — a single table block
    """
    segments = []
    current_text = []

    for block in blocks:
        if block["type"] == "table":
            if current_text:
                segments.append(("text", current_text))
                current_text = []
            segments.append(("table", block))
        else:
            current_text.append(block)

    if current_text:
        segments.append(("text", current_text))

    return segments


def chunk_text_blocks(text_blocks, max_bytes=LARGE_DOC_CHUNK_SIZE):
    """Split a list of text blocks into chunks that stay under max_bytes each."""
    chunks = []
    current = []
    current_size = 0

    for block in text_blocks:
        text = block.get("text", "")
        size = len(text.encode("utf-8"))
        if current and current_size + size > max_bytes:
            chunks.append(current)
            current = []
            current_size = 0
        current.append(block)
        current_size += size

    if current:
        chunks.append(current)

    return chunks


# ---------------------------------------------------------------------------
# Core formatting engine
# ---------------------------------------------------------------------------

def build_combined_text_and_formats(text_blocks, base_index, code_font, base_font):
    """Build a single text string and collect all formatting requests.

    Args:
        text_blocks: List of text block dicts (heading, paragraph, code_block, hr, blank).
        base_index: Starting index in the document.
        code_font: Font family for code.
        base_font: Default font family.

    Returns:
        (combined_text, format_requests, heading_ranges, hr_indices)
        - combined_text: the full string to insert
        - format_requests: list of Docs API request dicts for formatting
        - heading_ranges: list of (start, end, level) for heading color
        - hr_indices: list of indices where horizontal rules should go
    """
    parts = []
    format_requests = []
    heading_ranges = []
    hr_indices = []  # indices (relative to base_index) where HRs go
    pos = 0  # current position in combined text

    for block in text_blocks:
        btype = block["type"]

        if btype == "blank":
            parts.append("\n")
            pos += 1
            continue

        if btype == "horizontal_rule":
            # We'll insert an HR after the text insertion pass
            hr_indices.append(base_index + pos)
            # Still add a newline placeholder so subsequent indices are correct
            parts.append("\n")
            pos += 1
            continue

        if btype == "code_block":
            text = block["text"] + "\n"
            parts.append(text)
            # Apply code font to the entire code block
            start = base_index + pos
            end = start + len(text)
            format_requests.append(build_text_style_request(
                start, end,
                {"weightedFontFamily": {"fontFamily": code_font, "weight": 400}},
                "weightedFontFamily",
            ))
            pos += len(text)
            continue

        if btype == "heading":
            text = block["text"] + "\n"
            parts.append(text)
            start = base_index + pos
            end = start + len(text)
            level = block["level"]
            style_name = f"HEADING_{level}"
            format_requests.append(build_paragraph_style_request(style_name, start, end))
            heading_ranges.append((start, end, level))

            # Inline formats within heading
            for fmt_start, fmt_end, fmt_type in block.get("formats", []):
                abs_start = start + fmt_start
                abs_end = start + fmt_end
                _add_inline_format(format_requests, abs_start, abs_end, fmt_type, code_font)

            pos += len(text)
            continue

        if btype == "paragraph":
            text = block["text"] + "\n"
            parts.append(text)
            start = base_index + pos
            end = start + len(text)

            # List bullets
            list_type = block.get("list_type")
            if list_type == "bullet":
                format_requests.append(build_bullet_request(
                    start, end, BULLET_PRESETS["bullet"],
                ))
            elif list_type == "numbered":
                format_requests.append(build_bullet_request(
                    start, end, BULLET_PRESETS["numbered"],
                ))

            # Inline formats
            for fmt_start, fmt_end, fmt_type in block.get("formats", []):
                abs_start = start + fmt_start
                abs_end = start + fmt_end
                _add_inline_format(format_requests, abs_start, abs_end, fmt_type, code_font)

            pos += len(text)
            continue

    combined_text = "".join(parts)
    return combined_text, format_requests, heading_ranges, hr_indices


def _add_inline_format(requests_list, start, end, fmt_type, code_font):
    """Append formatting request(s) for a single inline span."""
    if fmt_type == "bold":
        requests_list.append(build_text_style_request(
            start, end, {"bold": True}, "bold",
        ))
    elif fmt_type == "italic":
        requests_list.append(build_text_style_request(
            start, end, {"italic": True}, "italic",
        ))
    elif fmt_type == "code":
        requests_list.append(build_text_style_request(
            start, end,
            {"weightedFontFamily": {"fontFamily": code_font, "weight": 400}},
            "weightedFontFamily",
        ))


# ---------------------------------------------------------------------------
# Batch sender
# ---------------------------------------------------------------------------

def send_batch_update(doc_id, requests):
    """Send batchUpdate, splitting into chunks of MAX_REQUESTS_PER_BATCH."""
    if not requests:
        return
    for i in range(0, len(requests), MAX_REQUESTS_PER_BATCH):
        batch = requests[i:i + MAX_REQUESTS_PER_BATCH]
        gws_api_retry(
            "docs documents batchUpdate",
            params={"documentId": doc_id},
            body={"requests": batch},
        )
        # Delay between batches (not after last)
        if i + MAX_REQUESTS_PER_BATCH < len(requests):
            time.sleep(BATCH_DELAY_SECONDS)


# ---------------------------------------------------------------------------
# Table handling
# ---------------------------------------------------------------------------

def insert_table(doc_id, table_block, insert_index):
    """Insert a table at the given index and format it.

    Returns the new end index after the table.
    """
    rows = table_block["rows"]
    if not rows:
        return insert_index

    num_rows = len(rows)
    num_cols = len(rows[0])

    # Insert the table
    send_batch_update(doc_id, [build_insert_table_request(num_rows, num_cols, insert_index)])

    # Wait for API to settle
    time.sleep(TABLE_POST_CREATE_DELAY)

    # GET the document to find cell start indices
    doc = gws_api_retry(
        "docs documents get",
        params={"documentId": doc_id},
    )

    # Find the table element that starts at or near insert_index
    table_element = _find_table_at_index(doc, insert_index)
    if not table_element:
        raise Exception("Could not find inserted table in document structure")

    # Collect cell inserts in reverse order to preserve indices
    cell_requests = []
    header_ranges = []

    for row_idx in range(num_rows - 1, -1, -1):
        row_data = rows[row_idx]
        table_row = table_element["table"]["tableRows"][row_idx]
        for col_idx in range(num_cols - 1, -1, -1):
            cell_text = row_data[col_idx] if col_idx < len(row_data) else ""
            if not cell_text:
                continue
            cell = table_row["tableCells"][col_idx]
            # Each cell has content → paragraph → elements; insert at paragraph start
            cell_start = cell["content"][0]["startIndex"]
            cell_requests.append(build_insert_text_request(cell_text, cell_start))

            # Track header row cells for bold
            if row_idx == 0:
                header_ranges.append((cell_start, cell_start + len(cell_text)))

    if cell_requests:
        send_batch_update(doc_id, cell_requests)

    # Bold header row
    if header_ranges:
        # Re-GET doc to get updated indices after cell text insertion
        doc = gws_api_retry(
            "docs documents get",
            params={"documentId": doc_id},
        )
        table_element = _find_table_at_index(doc, insert_index)
        if table_element:
            bold_requests = []
            first_row = table_element["table"]["tableRows"][0]
            for col_idx in range(num_cols):
                cell = first_row["tableCells"][col_idx]
                para = cell["content"][0]
                c_start = para["startIndex"]
                c_end = para["endIndex"]
                # Don't try to bold empty cells or just the newline
                if c_end - c_start > 1:
                    bold_requests.append(build_text_style_request(
                        c_start, c_end - 1,  # exclude trailing newline
                        {"bold": True}, "bold",
                    ))
            if bold_requests:
                send_batch_update(doc_id, bold_requests)

    # Find the end index of the table for subsequent inserts
    table_end = table_element["endIndex"]
    return table_end


def _find_table_at_index(doc, near_index):
    """Find a table element in the doc body at or near the given index."""
    body = doc.get("body", {})
    content = body.get("content", [])
    for element in content:
        if "table" in element:
            if element.get("startIndex", 0) >= near_index - 1:
                return element
    # Fallback: return last table
    for element in reversed(content):
        if "table" in element:
            return element
    return None


# ---------------------------------------------------------------------------
# Document operations
# ---------------------------------------------------------------------------

def get_doc_end_index(doc_id):
    """GET the document and return the body end index."""
    doc = gws_api_retry(
        "docs documents get",
        params={"documentId": doc_id},
    )
    body = doc.get("body", {})
    content = body.get("content", [])
    if content:
        return content[-1].get("endIndex", 1)
    return 1


def create_document(title):
    """Create a blank Google Doc and return (document_id, title)."""
    result = gws_api_retry(
        "docs documents create",
        body={"title": title},
    )
    doc_id = result["documentId"]
    doc_title = result.get("title", title)
    return doc_id, doc_title


def move_to_folder(doc_id, folder_id):
    """Move a document to a Drive folder."""
    # Use Drive API via gws to move the file
    try:
        gws_api_retry(
            "drive files update",
            params={"fileId": doc_id, "addParents": folder_id, "removeParents": "root"},
        )
    except Exception:
        # Non-fatal — doc is created, just not moved
        pass


def share_document(doc_id, email, role="writer"):
    """Share a document with an email address."""
    try:
        gws_api_retry(
            "drive permissions create",
            params={"fileId": doc_id},
            body={"type": "user", "role": role, "emailAddress": email},
        )
    except Exception:
        # Non-fatal — doc still exists
        pass


def apply_heading_colors(doc_id, heading_ranges, hex_color):
    """Apply foreground color to all heading ranges."""
    if not heading_ranges or not hex_color:
        return
    rgb = hex_to_rgb(hex_color)
    requests = []
    for start, end, _level in heading_ranges:
        requests.append(build_text_style_request(
            start, end - 1,  # exclude trailing newline
            {"foregroundColor": {"color": {"rgbColor": rgb}}},
            "foregroundColor",
        ))
    if requests:
        send_batch_update(doc_id, requests)


def insert_horizontal_rules(doc_id, hr_indices):
    """Style HR placeholder paragraphs with a thin bottom border.

    The Google Docs API does not expose insertHorizontalRule.
    Instead, we apply a thin bottom-border paragraph style to the
    newline placeholder that was inserted during the text pass.
    """
    if not hr_indices:
        return
    requests = []
    for idx in hr_indices:
        # The placeholder is a single newline at idx..idx+1
        # Apply a bottom border to the paragraph containing it
        requests.append({
            "updateParagraphStyle": {
                "range": {"startIndex": idx, "endIndex": idx + 1},
                "paragraphStyle": {
                    "borderBottom": {
                        "color": {"color": {"rgbColor": {"red": 0.6, "green": 0.6, "blue": 0.6}}},
                        "dashStyle": "SOLID",
                        "padding": {"magnitude": 1, "unit": "PT"},
                        "width": {"magnitude": 2, "unit": "PT"},
                    }
                },
                "fields": "borderBottom",
            }
        })
    if requests:
        send_batch_update(doc_id, requests)


# ---------------------------------------------------------------------------
# Main flows
# ---------------------------------------------------------------------------

def process_text_segment(doc_id, text_blocks, insert_index, code_font, base_font, heading_color):
    """Process a segment of text blocks: insert text, apply formatting.

    Returns:
        (new_end_index, heading_ranges) after insertion.
    """
    combined_text, format_requests, heading_ranges, hr_indices = build_combined_text_and_formats(
        text_blocks, insert_index, code_font, base_font,
    )

    if not combined_text:
        return insert_index, heading_ranges

    # Large doc chunking: if combined_text is huge, chunk the blocks
    text_bytes = len(combined_text.encode("utf-8"))
    if text_bytes > LARGE_DOC_CHUNK_SIZE:
        # Fall back to per-chunk insertion
        chunks = chunk_text_blocks(text_blocks)
        all_headings = []
        current_index = insert_index
        for chunk in chunks:
            current_index, chunk_headings = process_text_segment(
                doc_id, chunk, current_index, code_font, base_font, heading_color,
            )
            all_headings.extend(chunk_headings)
        return current_index, all_headings

    # Insert all text at once
    send_batch_update(doc_id, [build_insert_text_request(combined_text, insert_index)])

    # Apply formatting
    if format_requests:
        send_batch_update(doc_id, format_requests)

    # Insert horizontal rules (replaces placeholder newlines)
    insert_horizontal_rules(doc_id, hr_indices)

    new_end = insert_index + len(combined_text)
    return new_end, heading_ranges


def do_create(args):
    """Handle the 'create' subcommand."""
    # Read markdown content
    md_text = _get_markdown(args)

    # Create blank doc
    doc_id, doc_title = create_document(args.title)

    blocks_processed = 0
    tables_created = 0
    all_heading_ranges = []

    if md_text and md_text.strip():
        blocks = parse_markdown(md_text)
        blocks_processed = len(blocks)
        segments = split_blocks_by_tables(blocks)

        # Start inserting at index 1 (beginning of empty doc body)
        current_index = 1

        for seg_type, seg_data in segments:
            if seg_type == "text":
                code_font = getattr(args, "code_font", DEFAULT_CODE_FONT) or DEFAULT_CODE_FONT
                base_font = getattr(args, "font", DEFAULT_FONT) or DEFAULT_FONT
                heading_color = getattr(args, "heading_color", None)

                current_index, heading_ranges = process_text_segment(
                    doc_id, seg_data, current_index, code_font, base_font, heading_color,
                )
                all_heading_ranges.extend(heading_ranges)

            elif seg_type == "table":
                # GET doc for current end index before inserting table
                current_index = get_doc_end_index(doc_id) - 1
                current_index = insert_table(doc_id, seg_data, current_index)
                tables_created += 1

        # Apply heading colors as a final pass
        heading_color = getattr(args, "heading_color", None)
        if heading_color and all_heading_ranges:
            # Re-GET doc to get accurate indices after all insertions
            # Since HRs and tables may have shifted things, recalculate isn't feasible
            # for headings inserted before tables. Apply best-effort.
            apply_heading_colors(doc_id, all_heading_ranges, heading_color)

    # Move to folder if specified
    folder = getattr(args, "folder", None)
    if folder:
        move_to_folder(doc_id, folder)

    # Share with specified users
    share_list = getattr(args, "share", None) or []
    share_role = getattr(args, "share_role", "writer") or "writer"
    for email in share_list:
        share_document(doc_id, email, share_role)

    _output_success("create", doc_id, doc_title, blocks_processed, tables_created)


def do_insert(args):
    """Handle the 'insert' subcommand."""
    md_text = _get_markdown(args)
    if not md_text or not md_text.strip():
        _output_error("No content provided for insert")
        return

    doc_id = args.doc_id

    # Determine insert position
    position = getattr(args, "position", "end") or "end"
    if position == "end":
        insert_index = get_doc_end_index(doc_id) - 1
    elif position == "start":
        insert_index = 1
    else:
        # Numeric index
        try:
            insert_index = int(position)
        except ValueError:
            _output_error(f"Invalid position: {position}. Use 'start', 'end', or a number.")
            return

    blocks = parse_markdown(md_text)
    blocks_processed = len(blocks)
    tables_created = 0
    segments = split_blocks_by_tables(blocks)

    current_index = insert_index
    for seg_type, seg_data in segments:
        if seg_type == "text":
            current_index, _ = process_text_segment(
                doc_id, seg_data, current_index,
                DEFAULT_CODE_FONT, DEFAULT_FONT, None,
            )
        elif seg_type == "table":
            current_index = get_doc_end_index(doc_id) - 1
            current_index = insert_table(doc_id, seg_data, current_index)
            tables_created += 1

    # GET doc to retrieve title
    doc = gws_api_retry(
        "docs documents get",
        params={"documentId": doc_id},
    )
    doc_title = doc.get("title", "")

    _output_success("insert", doc_id, doc_title, blocks_processed, tables_created)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_markdown(args):
    """Get markdown content from --markdown file or --content string."""
    md_path = getattr(args, "markdown", None)
    content = getattr(args, "content", None)

    if md_path:
        try:
            with open(md_path, "r", encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            _output_error(f"Markdown file not found: {md_path}")
            sys.exit(1)
        except IOError as e:
            _output_error(f"Error reading file: {e}")
            sys.exit(1)
    elif content:
        return content
    return ""


def _output_success(operation, doc_id, title, blocks_processed, tables_created):
    """Print success JSON to stdout."""
    print(json.dumps({
        "status": "success",
        "operation": operation,
        "document_id": doc_id,
        "title": title,
        "url": f"https://docs.google.com/document/d/{doc_id}/edit",
        "blocks_processed": blocks_processed,
        "tables_created": tables_created,
    }))


def _output_error(message):
    """Print error JSON to stdout."""
    print(json.dumps({
        "status": "error",
        "error": message,
    }))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    """Build the argparse parser."""
    parser = argparse.ArgumentParser(
        description="Create and update Google Docs from Markdown via gws CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # --- create ---
    create_p = subparsers.add_parser("create", help="Create a new Google Doc")
    create_p.add_argument("--title", required=True, help="Document title")
    create_p.add_argument("--markdown", help="Path to markdown file")
    create_p.add_argument("--content", help="Inline markdown string")
    create_p.add_argument("--folder", help="Destination Google Drive folder ID")
    create_p.add_argument("--share", action="append", help="Email to share with (repeatable)")
    create_p.add_argument("--share-role", default="writer", choices=["reader", "writer"],
                          help="Permission role for shared users (default: writer)")
    create_p.add_argument("--font", default=DEFAULT_FONT, help=f"Base font (default: {DEFAULT_FONT})")
    create_p.add_argument("--code-font", default=DEFAULT_CODE_FONT,
                          help=f"Code font (default: {DEFAULT_CODE_FONT})")
    create_p.add_argument("--heading-color", help="Hex color for headings, e.g. 2E75B6")

    # --- insert ---
    insert_p = subparsers.add_parser("insert", help="Insert content into an existing doc")
    insert_p.add_argument("--doc-id", required=True, help="Target document ID")
    insert_p.add_argument("--markdown", help="Path to markdown file")
    insert_p.add_argument("--content", help="Inline markdown string")
    insert_p.add_argument("--position", default="end",
                          help="Insert position: end, start, or index number (default: end)")

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    try:
        if args.command == "create":
            do_create(args)
        elif args.command == "insert":
            do_insert(args)
    except Exception as exc:
        _output_error(str(exc))
        sys.exit(1)


if __name__ == "__main__":
    main()
