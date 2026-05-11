# Google Docs Skill for OpenClaw

Create professionally formatted Google Docs from Markdown using the Google Docs API.

## What It Does

- **Markdown → Google Docs** with full formatting: headings (H1-H4), bold, italic, inline code, code blocks, bullet/numbered lists, tables with bold headers, and horizontal rules
- Uses `gws` CLI for API operations (batchUpdate for formatting)
- Works alongside `gog` CLI for read, share, and export operations
- Standard library only — no pip dependencies
- Rate limiting, retries, and chunking for large documents

## Quick Start

```bash
# Create a formatted Google Doc from a Markdown file
python3 scripts/gdocs.py create \
  --title "My Document" \
  --markdown ./content.md \
  --heading-color 2E75B6 \
  --share user@example.com
```

## Supported Markdown

| Feature | Syntax | Result |
|---------|--------|--------|
| Heading 1-4 | `# Text` through `#### Text` | Google Docs heading styles |
| Bold | `**text**` | Bold text |
| Italic | `*text*` | Italic text |
| Bold + Italic | `**bold and *italic***` | Nested formatting |
| Inline code | `` `text` `` | Consolas font |
| Code blocks | ` ``` ` fences | Consolas font block |
| Bullet list | `- item` or `* item` | Bulleted list |
| Numbered list | `1. item` | Numbered list |
| Table | `\| col \| col \|` | Real Google Docs table with bold headers |
| Horizontal rule | `---` | Paragraph border divider |

## Requirements

- Python 3.12+ (standard library only)
- [gws](https://github.com/googleworkspace-cli/gws) CLI — authenticated with Docs and Drive scopes
- (Optional) [gog](https://github.com/steipete/gogcli) CLI — for read/share/export operations

## Authentication

```bash
GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND=file \
  gws auth login --scopes "https://www.googleapis.com/auth/documents,https://www.googleapis.com/auth/drive"
```

## Usage

### Create a New Document

```bash
# From a Markdown file
python3 scripts/gdocs.py create \
  --title "Project Proposal" \
  --markdown ./proposal.md

# From inline Markdown
python3 scripts/gdocs.py create \
  --title "Quick Note" \
  --content "# Heading\n\nParagraph with **bold**."

# With options
python3 scripts/gdocs.py create \
  --title "Report" \
  --markdown ./report.md \
  --heading-color 2E75B6 \
  --folder FOLDER_ID \
  --share teammate@company.com \
  --share-role writer \
  --font Arial \
  --code-font Consolas
```

### Insert Into Existing Document

```bash
python3 scripts/gdocs.py insert \
  --doc-id DOCUMENT_ID \
  --markdown ./additional-content.md
```

### Read, Share, Export (via gog/gws CLIs)

```bash
# Read
GOG_KEYRING_PASSWORD=$(cat ~/.config/gog/keyring_password.txt) \
  gog docs cat DOC_ID --account you@example.com

# Share
gog drive share DOC_ID --email user@example.com --role writer --account you@example.com

# Export to PDF
gog docs export DOC_ID --format pdf --output ./output.pdf --account you@example.com
```

## How It Works

1. **Parse Markdown** → structured blocks (headings, paragraphs, tables, code, lists)
2. **Build API requests** → Google Docs batchUpdate JSON
3. **Insert text** in one batch, then **apply formatting** (heading styles, bold, italic, code font)
4. **Insert tables** as a separate pass (create table → fill cells → bold headers)
5. **Rate limiting** — 150 requests per batch, 2s delays, exponential backoff on errors

## Why gws?

The Google Docs API's `batchUpdate` endpoint is required for formatting (applying heading styles, bold, italic, code font, creating tables with styled headers). `gws` exposes this full API. `gog` provides simpler CRUD operations (create blank doc, read, share, export) but doesn't support batchUpdate.

## License

MIT
