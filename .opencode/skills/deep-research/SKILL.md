---
name: deep-research
description: Deep, multi-source research that uses this project's standard data pipeline — searches and reads the web through the pseudo-tavily MCP (tavily-search + webfetch), downloads arXiv/PDF papers into pdf/ and extracts them with chat/pdf_to_md.py, reads figures on demand with chat/extract_image.py, and clones referenced code into workspace/<org>/<repo>. Composes a cited report. Use when the user wants thorough research on a topic that may span web pages, papers, and code.
metadata:
  opencode/autoinvoke: false
---

# Deep Research (arxiv_mirror edition)

Multi-source research rewired to the arxiv_mirror conventions. Instead of
driving a browser directly, every remote and local step goes through the tools
this project already standardizes on:

| Need | Tool (the one standard way) |
| --- | --- |
| Web search | `tavily-search` (pseudo-tavily MCP) |
| Read a web page | `webfetch` (pseudo-tavily MCP) — headed Chrome, proxy-aware, captcha-pause |
| Download an arXiv/PDF paper | `webfetch` on the PDF/abs URL → saved under `pdf/` |
| PDF → markdown + figures | `python3.12 chat/pdf_to_md.py <pdf_path>` |
| Read a figure/chart/equation | `python3.12 chat/extract_image.py <image_path> "<what>"` |
| Get referenced code | `git clone <url> workspace/<org>/<repo>` |

All of these are already set up in the project. Do NOT invent a parallel path
(no raw `requests`, no raw `agent-browser` scraping, no cloning outside
`workspace/`). The pseudo-tavily MCP handles proxy detection, the shared headed
Chrome session, captcha pauses, and PDF downloads for you.

## When to use

Use this when the user asks for thorough, cited research that benefits from
reading several sources — web pages, arXiv papers, and sometimes the actual
code of a referenced project. For a single quick lookup, just call
`tavily-search` or `webfetch` directly without this whole workflow.

## Workflow overview

Six phases. Phases 1, 2, 4, 6 are reasoning (no tools). Phases 3 and 5 call the
MCP/CLI tools above.

1. **Plan** — agree on 5 research goals with the user
2. **Structure** — design the report outline
3. **Research** — search, read pages, download+extract papers, clone code
4. **Evaluate** — grade coverage/depth, find gaps
5. **Refine** — follow-up searches (loop, max 3 cycles)
6. **Compose** — write the cited report

See [references/workflow.md](references/workflow.md) for the detailed per-phase
tool calls and [references/prompts.md](references/prompts.md) for reasoning
templates.

## Phase 1: Research planning

When the user gives a topic:

1. Generate 5 action-oriented research goals as a bulleted list.
2. Classify each `[RESEARCH]` (gather/analyze) or `[DELIVERABLE]` (synthesize/output).
3. Present to the user for approval or refinement.
4. Iterate until the user says to proceed ("looks good", "run it", "go ahead").

Do NOT start researching until the user approves the plan.

## Phase 2: Report structure

Design a markdown outline of 4-6 sections covering the topic without overlap,
flowing from context → analysis → conclusions. Present briefly, then proceed.
No separate "References" section — citations are inline.

## Phase 3: Research

For each `[RESEARCH]` goal, generate 4-5 specific queries (multiple angles,
date qualifiers for recent topics). Then, per query:

### Search (pseudo-tavily MCP)

Call the `tavily-search` tool with the query (set `max_results` ~8,
`search_depth` "advanced" for hard topics). It returns Tavily-shaped results
with `title`, `url`, `content` (snippet), and a rank `score`.

Pick the 3-5 best organic results — diverse domains, relevant, recent. Skip
video/social/shopping junk.

### Read a page (pseudo-tavily MCP)

Call `webfetch` with the result `url` to get the rendered page text. `webfetch`
runs the project's shared headed Chrome, routes through the local proxy when
present, and **pauses for you if a captcha/login appears** — when it returns
`status: "challenge"`, relay its message to the user, wait for them to solve it
in the open window, then call `webfetch` again for the same URL.

### Papers (arXiv / PDF) — download, then extract with the tool

When a source is an arXiv link or a `.pdf` URL, `webfetch` does NOT scrape it in
the browser. It downloads the file into `pdf/` (reusing the mirror if the paper
is already there) and returns `kind: "pdf"`, `saved_path`, and `from_cache`,
with empty `content`. Extraction is a separate, deliberate tool step:

```bash
# webfetch already saved the PDF to pdf/<id>.pdf and returned saved_path.
python3.12 chat/pdf_to_md.py "pdf/<id>.pdf"
# prints: markdown: <path>.md   images: <dir>
```

Read the generated markdown for the paper's text. Only convert a paper when a
goal actually needs its contents — don't batch or pre-convert.

### Figures — read on demand with the image tool

You cannot see images directly. When a question needs what a specific figure,
chart, or equation-image shows, run the vision tool on that one image:

```bash
python3.12 chat/extract_image.py "<image_path_from_pdf_to_md>" "<what to extract>"
```

Craft the prompt for exactly what's needed ("transcribe axis labels and values",
"describe how the architecture blocks connect", "read the equation verbatim").
This call is slow and costs money — use it only for figures a question depends
on, never speculatively. Fold the result into your notes (LaTeX for math,
markdown tables for tabular data).

### Code — clone on demand into workspace/

When a goal requires inspecting a referenced project's actual code (not just
citing it), clone it into `workspace/<org>/<repo>`, mirroring the repo URL:

```bash
# https://github.com/huggingface/trl.git  ->  workspace/huggingface/trl
git clone --depth 1 https://github.com/huggingface/trl.git workspace/huggingface/trl
```

Then read files locally with the normal file tools. Never clone outside
`workspace/`, and only clone when the code genuinely needs inspecting — cite the
URL alone if reading the source isn't required.

### Track every source

Keep a running registry as you go:

```
src-1:
  title: "..."
  url: https://...            # for papers use the arXiv abs URL; for code the repo URL
  kind: web | paper | code
  local: pdf/<id>.pdf.md | workspace/<org>/<repo> | (none)
  key_claims:
    - "..."
```

## Phase 4: Evaluation

After all searches, grade the findings:

- **Coverage** — each goal has findings from 2+ sources
- **Depth** — substantive, not surface-level
- **Diversity** — 3+ distinct domains per goal
- **Recency** — sources recent enough for the topic
- **Contradictions** — conflicts noted

Grade "pass" or "fail". On "fail", generate 5-7 follow-up queries targeting the
specific gaps.

## Phase 5: Refinement (max 3 cycles)

If evaluation fails, run the follow-up queries through the SAME tools
(`tavily-search` → `webfetch`, plus PDF/image/clone as needed). Visit new URLs,
add new sources to the registry, then re-evaluate. Stop when grade = "pass" or
after 3 cycles.

## Phase 6: Composition

Write the report to the Phase 2 outline. Cite every factual claim inline:

```markdown
The method cut error 40% [Paper Title](https://arxiv.org/abs/1234.56789).
```

For papers cite the arXiv abs URL; for code cite the repo URL. No separate
references section. Output to the user, or write to a file if they asked.

## Notes on the standard pipeline

- One Chrome window / profile is shared across `webfetch` and the `tavily-*`
  tools — searches reuse the open Google page, so consecutive searches are fast.
- Proxy at `127.0.0.1:7890` is auto-detected (cached); nothing to configure.
- PDFs always land in `pdf/`; extraction is always `chat/pdf_to_md.py`; figures
  always `chat/extract_image.py`; code always `workspace/<org>/<repo>`. Keeping
  to these means the data is where the rest of the project expects it.
- There is no explicit "close the browser" step — the session is persistent and
  reused by design. Leave it open.
