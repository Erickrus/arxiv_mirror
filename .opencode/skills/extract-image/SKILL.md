---
name: Paper Media Tools
description: On-demand tools for discussing an arXiv paper — (1) extract information from a figure/image via vision (DeepSeek-Flash), (2) export any other PDF to markdown + images, (3) download a referenced arXiv paper. Use ONLY when a question needs a specific image, or needs a related/referenced PDF the current markdown does not cover. The current paper's markdown links images as ../images/<paper_id>/<name>.png; the real path from the project root is chat/images/<paper_id>/<name>.png.
metadata:
  opencode/autoinvoke: false
---

# Paper Media Tools

These are on-demand helpers for discussing the current paper. Each call is slow
and (for the vision tool) costs money, so invoke a tool ONLY when a question
genuinely needs it. Never pre-process, batch, or run them speculatively.

Run everything from the project root with `python3.12`.

## 1. Extract information from an image

The paper's figures are PNG files under `chat/images/<paper_id>/`. You cannot see
images directly. This tool runs a vision model over one image, on demand, and
returns the extracted information as text.

**This call costs money and is slow — invoke it only when a question genuinely
needs the contents of a specific image.** Do not pre-extract or batch images.

## When to use

- The user asks what a figure/chart/diagram shows, or to read values/labels/axes
  from it, or to transcribe an equation that appears as an image.
- The surrounding markdown text does not already answer the question.

## How to use

Run from the project root:

```bash
python3.12 chat/extract_image.py <image_path> "<what to extract>" [--max-dim N]
```

- `<image_path>`: real path from the project root, e.g.
  `chat/images/1706.03762/1706.03762v7.pdf-0003-00.png`. If the markdown shows
  `![](../images/1706.03762/foo.png)`, the real path is
  `chat/images/1706.03762/foo.png`.
- `"<what to extract>"`: craft this dynamically for exactly what the user needs —
  e.g. "Transcribe every axis label, legend entry, and data value", or
  "Describe the architecture and how the blocks connect", or
  "Read all text and equations verbatim".
- `--max-dim N` (optional): the script downscales the image so its longest side is
  at most N pixels before sending it, to control cost. Default is 1024. Use a
  larger value (e.g. `--max-dim 2048`) only when fine detail (small text, dense
  numbers) matters and 1024 was not enough.

The script prints the extracted text to stdout. Fold that into your answer, and
use LaTeX for any math and a markdown table for any tabular data you read off.

### Cost guidance

Start at the default resolution. Re-run at a higher `--max-dim` only if the first
pass missed detail the user explicitly needs. Never run this on images the
question does not ask about.

## 2. Export another PDF to markdown + images

When a question needs the full text or figures of a PDF other than the current
paper (for example a related work you have downloaded), convert it to markdown:

```bash
python3.12 chat/pdf_to_md.py <pdf_path> [--out-md PATH] [--img-dir DIR]
```

It prints the markdown path and image directory. Read the markdown; its image
links are relative to the markdown file, and you can run tool (1) on any of those
images if you need to read a figure. By default output lands next to the PDF.

## 3. Download a referenced arXiv paper

When the user asks about a paper that the current one cites, fetch that paper's
PDF, then use tool (2) to read it:

```bash
python3.12 chat/fetch_arxiv.py <arxiv_id_or_url> [--out DIR]
```

- Accepts a bare id (`1706.03762`, `2301.00001v2`), an old-style id
  (`math.AG/0601001`), or a full `arxiv.org` URL.
- Prints the local PDF path (default `chat/refs/<id>.pdf`). Re-downloading an id
  already present is a no-op.

Typical chain for a referenced paper:

```bash
PDF=$(python3.12 chat/fetch_arxiv.py 1706.03762)
python3.12 chat/pdf_to_md.py "$PDF"
```

Then read the resulting markdown and, if needed, run tool (1) on its figures.
Only do this when the user actually asks about the referenced work — downloading
and converting is slow, so don't fetch citations speculatively.
