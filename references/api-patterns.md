# Google Docs API Patterns

Reference for constructing batchUpdate requests used by `gdocs.py`.

## Core API Flow

```bash
# 1. Create document
GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND=file \
  gws docs documents create --json '{"title": "My Doc"}'
# Returns: { "documentId": "abc123", ... }

# 2. Batch update (insert + format)
GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND=file \
  gws docs documents batchUpdate \
  --params '{"documentId": "abc123"}' \
  --json '{
    "requests": [ ... ]
  }'
```

## Request Types

### Insert Text
```json
{
  "insertText": {
    "location": { "index": 1 },
    "text": "Hello world\n"
  }
}
```
- Document starts at index 1
- Each newline is 1 character
- End of document: `body.content.last.endIndex - 1`

### Update Paragraph Style (Headings)
```json
{
  "updateParagraphStyle": {
    "range": { "startIndex": 1, "endIndex": 20 },
    "paragraphStyle": { "namedStyleType": "HEADING_1" },
    "fields": "namedStyleType"
  }
}
```
Named styles: `HEADING_1`, `HEADING_2`, `HEADING_3`, `HEADING_4`, `NORMAL_TEXT`, `TITLE`, `SUBTITLE`

### Update Text Style (Bold/Italic/Code)
```json
{
  "updateTextStyle": {
    "range": { "startIndex": 5, "endIndex": 15 },
    "textStyle": { "bold": true },
    "fields": "bold"
  }
}
```
TextStyle fields: `bold`, `italic`, `underline`, `strikethrough`, `fontSize`, `foregroundColor`, `weightedFontFamily`

Code font:
```json
{
  "updateTextStyle": {
    "range": { "startIndex": 1, "endIndex": 100 },
    "textStyle": { "weightedFontFamily": { "fontFamily": "Consolas" } },
    "fields": "weightedFontFamily"
  }
}
```

### Text Color
```json
{
  "updateTextStyle": {
    "range": { "startIndex": 1, "endIndex": 20 },
    "textStyle": {
      "foregroundColor": {
        "color": { "rgbColor": { "red": 0.18, "green": 0.46, "blue": 0.71 } }
      }
    },
    "fields": "foregroundColor"
  }
}
```
RGB values are 0.0–1.0 (divide hex by 255). `#2E75B6` → `r:46/255=0.18, g:117/255=0.46, b:182/255=0.71`

### Create Bullet List
```json
{
  "createParagraphBullets": {
    "range": { "startIndex": 50, "endIndex": 120 },
    "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE"
  }
}
```
Presets: `BULLET_DISC_CIRCLE_SQUARE`, `NUMBERED_DECIMAL_ALPHA_ROMAN`, `BULLET_ARROW_DIAMOND_DISC`

### Insert Table
```json
{
  "insertTable": {
    "rows": 3,
    "columns": 2,
    "location": { "index": 100 }
  }
}
```
Then insert text into each cell using `cell.startIndex + 1` as the insert location.

### Insert Horizontal Rule
```json
{
  "insertHorizontalRule": {
    "location": { "index": 50 }
  }
}
```

### Insert Page Break
```json
{
  "insertPageBreak": {
    "location": { "index": 50 }
  }
}
```

### Insert Inline Image
```json
{
  "insertInlineImage": {
    "location": { "index": 50 },
    "uri": "https://example.com/image.png",
    "objectSize": {
      "width": { "magnitude": 400, "unit": "PT" },
      "height": { "magnitude": 300, "unit": "PT" }
    }
  }
}
```
- URL must be publicly accessible
- 1 inch = 72 PT
- Can specify just width (auto-scales height)

### Update Document Style
```json
{
  "updateDocumentStyle": {
    "documentStyle": {
      "defaultHeaderId": "",
      "margin": { "top": 72, "bottom": 72, "left": 72, "right": 72 }
    },
    "fields": "margin"
  }
}
```

### Find and Replace
```json
{
  "replaceAllText": {
    "containsText": { "text": "PLACEHOLDER", "matchCase": false },
    "replaceText": "Actual Value"
  }
}
```

### Delete Content
```json
{
  "deleteContentRange": {
    "range": { "startIndex": 1, "endIndex": 100 }
  }
}
```

## Index Management

**Critical:** All indices shift after each insertion/deletion. When building multi-request batches:

1. **Insert text first** — build all text as one string, insert at one location
2. **Apply formatting second** — formatting ranges use the POST-insertion indices
3. **Process in reverse order** — when inserting at multiple positions, start from the end to avoid index shifting

### Calculating End Index
```bash
GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND=file \
  gws docs documents get --params '{"documentId":"abc123"}' \
  --format json | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['body']['content'][-1]['endIndex'])"
```

## Rate Limiting

- Max 300 requests per minute per document
- `gdocs.py` batches at 150 requests max with 2s delays
- On 429: exponential backoff (2s, 4s, 8s, 16s, then fail)

## Table Insertion Pattern

Tables require special handling — you can't insert text into table cells in the same batch as creating the table.

1. Create table (insertTable request)
2. GET document to find cell indices
3. Insert text into each cell (reverse order to preserve indices)
4. Bold header row (updateTextStyle for each header cell)
