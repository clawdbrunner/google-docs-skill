---
name: google-docs
description: "Create, edit, and format Google Docs with professional quality. Supports Markdown-to-Docs conversion with headings, bold, italic, code blocks, tables, bullet/numbered lists, horizontal rules, and images. Uses gws/gog for auth."
category: productivity
version: 1.0.0
---

# Google Docs Skill

Create professionally formatted Google Docs from Markdown using `gws` / `gog` for authentication and the Google Docs API for formatting.

## When to Use

- User wants to create a Google Doc (not a Word doc or PDF)
- User wants to share a document via Google Drive link
- User says "Google Doc", "Google Drive doc", "shared doc"
- Collaborative editing is needed (multiple people commenting/editing)
- User wants to export to PDF/DOCX from Google Docs

## Quick Start

```bash
# Create a formatted Google Doc from a Markdown file
python3 ~/clawd/skills/google-docs/scripts/gdocs.py create \
  --title "My Document" \
  --markdown ./content.md

# Create from inline Markdown string
python3 ~/clawd/skills/google-docs/scripts/gdocs.py create \
  --title "My Document" \
  --content "# Heading\n\nParagraph with **bold**."

# Create and share with someone
python3 ~/clawd/skills/google-docs/scripts/gdocs.py create \
  --title "My Document" \
  --markdown ./content.md \
  --share user@example.com
```

## Supported Markdown

| Feature | Syntax | Result |
|---------|--------|--------|
| Heading 1 | `# Text` | HEADING_1 (24pt, bold) |
| Heading 2 | `## Text` | HEADING_2 (20pt, bold) |
| Heading 3 | `### Text` | HEADING_3 (16pt, bold) |
| Heading 4 | `#### Text` | HEADING_4 (14pt, bold) |
| Bold | `**text**` | Bold text |
| Italic | `*text*` | Italic text |
| Inline code | `` `text` `` | Consolas font |
| Code block | ` ``` ` fences | Consolas font block |
| Bullet list | `- item` or `* item` | Bulleted list |
| Numbered list | `1. item` | Numbered list |
| Table | `\| col \| col \|` | Real Google Docs table with bold headers |
| Horizontal rule | `---` | Page-width divider |
| Image | `![alt](url)` | Inline image (URL must be publicly accessible) |
| Link | `[text](url)` | Clickable hyperlink |

## Commands

### create — New Document from Markdown

```bash
python3 ~/clawd/skills/google-docs/scripts/gdocs.py create \
  --title "Document Title" \
  --markdown ./input.md \        # From file
  [--folder FOLDER_ID] \          # Destination folder
  [--share email@example.com] \   # Share with (can repeat)
  [--share-role writer|reader] \  # Share role (default: writer)
  [--font "Arial"] \              # Base font (default: Arial)
  [--code-font "Consolas"] \      # Code font (default: Consolas)
  [--heading-color "2E75B6"]      # Hex color for headings (default: none/black)
```

### insert — Add Content to Existing Doc

```bash
python3 ~/clawd/skills/google-docs/scripts/gdocs.py insert \
  --doc-id DOCUMENT_ID \
  --markdown ./content.md \       # Markdown to insert
  [--position end|start|INDEX]    # Where to insert (default: end)
```

### read — Read Document Content

```bash
# Using gog (simpler)
GOG_KEYRING_PASSWORD=$(cat ~/.config/gog/keyring_password.txt) \
  gog docs cat DOC_ID --account clawd@chrisbrunner.com --json

# Using gws (full API)
GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND=file \
  gws docs documents get --params '{"documentId":"DOC_ID"}'
```

### share — Share a Document

```bash
GOG_KEYRING_PASSWORD=$(cat ~/.config/gog/keyring_password.txt) \
  gog drive share DOC_ID --email user@example.com --role writer --account clawd@chrisbrunner.com
```

### export — Export to PDF/DOCX

```bash
GOG_KEYRING_PASSWORD=$(cat ~/.config/gog/keyring_password.txt) \
  gog docs export DOC_ID --format pdf --output ./output.pdf --account clawd@chrisbrunner.com
```

## Formatting Quality Guide

To produce documents comparable to our docx skill output, follow these patterns:

### Document Structure
```
Title (H1, large, colored)
Subtitle (italic, gray)
--- (horizontal rule)
Body content with H2/H3 sections
Tables for comparisons
Code blocks with Consolas font
```

### Table Formatting
- Header row: bold text
- Body rows: normal text
- Google Docs tables auto-size columns
- Keep tables under 5 columns for readability

### Code Blocks
- Use fenced code blocks with language hints
- Rendered in Consolas (monospace) font
- Avoid very wide lines — wrap at 80 chars

### Headings
- H1: Document title (use once)
- H2: Major sections
- H3: Subsections
- H4: Details within subsections

## Authentication

Uses our existing gws/gog auth. No separate OAuth setup needed.

**If tokens are expired**, re-auth:
```bash
# gog
GOG_KEYRING_PASSWORD=$(cat ~/.config/gog/keyring_password.txt) \
  gog auth add clawd@chrisbrunner.com --services docs,drive

# gws
GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND=file \
  gws auth login --scopes "https://www.googleapis.com/auth/documents,https://www.googleapis.com/auth/drive"
```

## Error Handling

| Error | Cause | Fix |
|-------|-------|-----|
| `invalid_grant` | Token expired | Re-auth (see above) |
| `403` | Insufficient permissions | Check sharing permissions |
| `400` with index errors | Stale document indices | Re-read document before editing |
| Rate limit (429) | Too many API calls | Script auto-retries with backoff |

## Implementation Notes

The helper script (`scripts/gdocs.py`) handles:
1. **Markdown parsing** → structured blocks (headings, paragraphs, tables, code, lists)
2. **API request building** → Google Docs batchUpdate JSON
3. **Chunking** → splits large documents into API-safe batches (max 150 requests per batch)
4. **Rate limiting** → 2s delay between batches, exponential backoff on 429
5. **Table insertion** → creates real Google Docs tables with bold headers
6. **Formatting pass** → applies heading styles, bold, italic, code font after text insertion

The script calls `gws docs documents batchUpdate` for each batch, using our existing gws auth. No additional dependencies beyond Python 3.12+ (standard library only — no pip installs).

## Comparison with Other Skills

| Need | Use This Skill | Use docx Skill |
|------|---------------|----------------|
| Google Doc (shared/collaborative) | ✅ google-docs | ❌ |
| Word doc (.docx file) | ❌ | ✅ docx |
| Export to PDF from doc | ✅ (built-in) | ✅ (via LibreOffice) |
| Offline delivery (email attachment) | ❌ | ✅ |
| Real-time collaboration | ✅ | ❌ |
| Complex formatting (headers/footers, page numbers) | ⚠️ Limited | ✅ Full control |

## References

- `references/api-patterns.md` — Google Docs API batchUpdate request patterns
- `references/markdown-guide.md` — Full Markdown syntax reference with examples
