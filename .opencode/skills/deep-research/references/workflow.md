# Workflow Reference

Detailed per-phase instructions for the `deep-research` skill, wired to the
arxiv_mirror standard tools. Read SKILL.md first for the overview and the
tool-mapping table.

## The tools, concretely

- **`tavily-search`** (MCP) — args: `query`, `max_results`, `search_depth`
  ("basic"|"advanced"), `topic`, `time_range`, `include_domains`,
  `exclude_domains`. Returns `{results: [{title, url, content, score}], ...}`.
- **`webfetch`** (MCP) — args: `url`, `format` ("text"|"html"), `max_chars`,
  `timeout_ms`. For HTML: returns rendered text. For a PDF/arXiv URL: downloads
  to `pdf/` and returns `{kind:"pdf", saved_path, from_cache, content:""}`. On a
  gate: `{status:"challenge", message}`.
- **`chat/pdf_to_md.py <pdf>`** — prints `markdown: <path>` and `images: <dir>`.
- **`chat/extract_image.py <img> "<prompt>" [--max-dim N]`** — prints extracted
  text from one figure (vision model; slow, costs money).
- **`git clone --depth 1 <url> workspace/<org>/<repo>`** — code, on demand.

## Session model

There is ONE persistent headed Chrome behind the MCP, shared by `webfetch` and
`tavily-*`. You never open or close it. Consecutive `tavily-search` calls reuse
the already-open Google page (the server types the new query into the existing
search box instead of reloading), so searching is cheap. Don't try to manage the
browser yourself.

## Phase 3 — Research, detailed flow

### Step 1 — Queries

Per `[RESEARCH]` goal, write 4-5 queries that are specific, come from different
angles (academic / industry / news / technical), and carry a date qualifier for
time-sensitive topics. Today's date is available in context — use the real year.

### Step 2 — Search

Call `tavily-search` with the query. Use `search_depth:"advanced"` and a higher
`max_results` (8-10) for hard or broad goals; "basic" is fine for simple ones.
Use `include_domains`/`exclude_domains` to steer (e.g. `include_domains:
["arxiv.org"]` for a literature sweep, or exclude noisy domains).

Read the returned `content` snippets to decide which 3-5 `url`s are worth
opening. Prefer diverse domains and recent material; skip video/social/shopping.

### Step 3 — Read pages

For each chosen result, call `webfetch` with its `url`. Pull the title and the
returned text into your notes as a source. If `webfetch` returns
`status:"challenge"`:

1. Relay its `message` and the URL to the user.
2. Tell them to solve the captcha/login in the open Chrome window.
3. STOP and WAIT. Never try to bypass it.
4. When they confirm, call `webfetch` on the same URL again and continue.

For very long pages, raise `max_chars`, or fetch once and extract the parts you
need from the returned text.

### Step 4 — Papers (the standard chain)

When a result is an arXiv (`/abs/` or `/pdf/`) or `.pdf` URL:

```bash
# 1. webfetch downloads it — note saved_path from the tool result, e.g. pdf/2310.06825.pdf
#    (from_cache:true means it was already in the mirror; nothing re-downloaded)

# 2. Convert to markdown + figures with the project tool:
python3.12 chat/pdf_to_md.py "pdf/2310.06825.pdf"
#    -> markdown: pdf/2310.06825.md   images: pdf/2310.06825_images

# 3. Read the markdown for the text you need.
```

Record the paper as a source with `kind: paper`, the arXiv abs URL, and
`local: pdf/<id>.md`. Convert a paper only when a goal needs its contents.

### Step 5 — Figures (on demand)

If a goal depends on what a specific figure/chart/equation image shows (the
markdown text alone doesn't answer it):

```bash
python3.12 chat/extract_image.py "pdf/2310.06825_images/<name>.png" \
  "Transcribe every axis label, legend entry, and numeric value"
```

Start at default `--max-dim 1024`; only re-run at `--max-dim 2048` if the first
pass missed detail the question needs. One figure at a time, only when needed.

### Step 6 — Code (on demand)

When a goal needs to read a referenced project's source:

```bash
# mirror the repo URL path under workspace/
git clone --depth 1 https://github.com/<org>/<repo>.git workspace/<org>/<repo>
```

Then read files with the normal file tools (Read/Grep/Glob). Record it as a
source with `kind: code` and the repo URL. Never clone outside `workspace/`;
never clone a repo you don't actually need to read.

### Step 7 — Source registry

Maintain one growing registry; keep IDs sequential across all phases:

```
src-3:
  title: "Mistral 7B"
  url: https://arxiv.org/abs/2310.06825
  kind: paper
  local: pdf/2310.06825.md
  key_claims:
    - "Uses grouped-query attention for faster inference"
    - "Outperforms Llama 2 13B on all benchmarks tested"
```

## Phase 4 — Evaluation criteria

1. **Coverage** — every goal has findings from 2+ sources.
2. **Depth** — findings are substantive (for papers, you actually read the
   extracted markdown, not just the abstract snippet).
3. **Diversity** — 3+ distinct domains per goal.
4. **Recency** — sources recent enough for the topic.
5. **Contradictions** — conflicts between sources are noted.

All five met → "pass". Otherwise "fail" with 5-7 targeted follow-up queries
aimed at the specific weak spots (a goal lacking depth, a single-source claim, a
missing recent angle).

## Phase 5 — Refinement rules

1. Reuse the same tools and the same (already-open) browser session.
2. Run every follow-up query; don't skip.
3. Per query, open at least 2 NEW urls (don't revisit).
4. Extend the registry with new IDs.
5. Re-evaluate right after. Still failing → NEW queries (don't repeat), try
   `site:` operators, tighter keywords, or explicit date ranges. Max 3 cycles.

## Phase 6 — Citation rules

Every factual claim gets an inline markdown link right after it:

```markdown
Grouped-query attention cut inference cost materially
[Mistral 7B](https://arxiv.org/abs/2310.06825).
```

- Papers → arXiv abs URL. Code → repo URL. Web → page URL.
- Multiple sources for one claim → adjacent links.
- No separate "References" section. Prose should synthesize, not just list.
