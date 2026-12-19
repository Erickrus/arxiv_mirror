# Personal Research Platform

## Overview

A self-hosted **arXiv mirror + AI research loop** that turns papers into
conversations, conversations into research, and research back into code — all on
one local server (`http://localhost:9000`). In one tree it holds mirrored arXiv
papers, any other PDF you throw at it, exported web pages, a per-paper AI chat, a
free deep-research engine, and the code repos the papers point to — every paper,
its discussion, its cited sources, and its code side by side.

Most tools solve one slice of the problem: a reference manager, a PDF reader, a
chatbot, a search API, a code editor — each in its own silo. The friction is in
the handoffs: download a paper, read it in a viewer, jump to a chatbot to ask
questions (re-pasting context), search the web to chase a citation, clone the
repo, and bounce between five windows. This platform collapses those handoffs into
one loop — **the paper is already the context**. Open a paper, ask about it, have
the agent fetch the work it cites, search the web, and clone the code, without
ever leaving the tree.

```
      ┌──────────────────────────────────────────────────────────┐
      │                                                          │
   PDF / paper   ──►   mirror   ──►   markdown + figures         │
   (arxiv, misc)      (tornado)      (exported pages)            │
      │                                                          │
      ▼                                                          │
   chat with a paper  ──►  opencode agent  ──►  deep research    │
   (opencode ACP)          (DeepSeek)          (pseudo-tavily)   │
      │                                                          │
      ▼                                                          │
   clone / read / run code  ──►  workspace/   ──►  new knowledge │
      │                                       (often a paper)    │
      └──────────────────────────────────────────────────────────┘
```

- **Closed loop, not a pipeline** — knowledge flows paper → chat → research →
  code → new paper, and every step is connected, so nothing you learn is lost.
- **Radically cheap** — built on **DeepSeek + opencode**: the chat agent is
  DeepSeek-V4 Pro (`deepseek/deepseek-v4-pro`), **web search is free** (a real
  browser, no search API key), and **vision is on-demand** — DeepSeek-Flash is
  called only when a figure is actually needed, so the whole loop costs pennies.
- **It reads figures, not just text** — the agent can't see images natively, so it
  locates the figure, calls the vision model with a purpose-built prompt
  (transcribe text, read a chart's axes/trend, identify the image type), and folds
  the answer back in — an assistant that reads papers *including their figures*.
- **You own it** — self-hosted, local files, no lock-in, no per-seat subscription,
  works offline for everything already mirrored.

<img src='https://github.com/Erickrus/personal_research_platform/blob/main/img/index.png?raw=true' width=800px>

<img src='https://github.com/Erickrus/personal_research_platform/blob/main/img/chat.png?raw=true' width=800px>
---

## Capabilities

- **arXiv mirror** — mirrors abstract pages (`abs/`) and PDFs (`pdf/`), served
  through a faithful arXiv-styled web UI with search, sort, and a per-paper
  visit "heat" indicator.
- **Everything is a document** — one registry (`docs.json`) indexes three kinds of
  content under stable ids: `arxiv` papers, standalone `pdf`s, and exported web
  `page`s (`misc/<title>/index.md` + images).
- **Chat with a paper** — every paper has a split-view chat at `/chat/<id>` backed
  by a dedicated `opencode` ACP process. The paper is exported to markdown +
  figures (`pymupdf4llm`) once, then the agent reads it and answers with LaTeX
  math, validated mermaid diagrams, and on-demand figure extraction via a vision
  model (DeepSeek-Flash, `chat/extract_image.py`) — so it reads images, not just
  text.
- **Deep research** — a `pseudo-tavily` MCP server (`mcp/pseudo_tavily/`) drives a
  real, headed Chrome through Google search, page fetch, extract, crawl and map —
  Tavily-shaped results with **no API key and no cloud**. The bundled
  `deep-research` skill orchestrates dozens of parallel fetches into a sourced
  report.
- **Code workspace** — the chat agent clones referenced repos into `workspace/<org>/<repo>`
  (mirroring the GitHub URL structure) so paper discussion and code inspection
  happen in the same tree.
- **Text-to-speech** — read paper or chat text aloud (Google TTS proxied through
  the server; auto language detection).
- **Import / export** — export any conversation as markdown
  (`/chat/<id>/export`), or import a saved `grok.com` conversation
  (`chat/import_grok.py`).

---

## The loop, step by step

1. **Collect** — drop PDFs into `pdf/` (arxiv) or `misc/` (anything else), or save
   a web page's markdown+images into `misc/<title>/`. On startup (when online) the
   platform syncs abstracts from arxiv.org and scans for new documents.
2. **Read** — browse the index at `/`, open a paper's abstract (`/abs/<id>.html`),
   its PDF (`/pdf/<id>`), or a rendered page (`/doc/<id>`).
3. **Chat** — hit the chat bubble. The backend exports the paper to markdown +
   figures and primes a fresh `opencode` agent with the paper context.
4. **Research** — ask "what does related work X say?" The agent can fetch a cited
   paper (`chat/fetch_arxiv.py`), export it (`chat/pdf_to_md.py`), extract a figure
   (`chat/extract_image.py`), or run a full deep-research pass via the
   pseudo-tavily tools.
5. **Code** — ask it to clone the repo a paper describes; it lands in `workspace/`
   and the agent inspects/builds there.
6. **Re-enter** — whatever you learn (a new paper, a blog, a repo) drops back into
   the mirror, and the loop starts again.

---

## Directory layout

```
arxiv_mirror/
├── personal_research_platform.py   # Tornado app (mirror + chat UI, port 9000)
├── docs_registry.py / docs.json    # single source of truth for all documents
├── abs/  pdf/  misc/               # mirrored abstracts, PDFs, exported pages
├── chat/                           # paper-chat backend, UI, export/import tools
├── mcp/pseudo_tavily/              # free web-search MCP server (headed Chrome)
├── .opencode/skills/               # deep-research + extract-image agent skills
├── workspace/                      # cloned repos (<org>/<repo>), paper→code
└── static/                         # arXiv assets + chat vendor libs
```

---

## Running it

```bash
# 1. install deps (requires Python 3.12)
python3.12 -m pip install -r requirements.txt

# 2. authenticate opencode for DeepSeek (chat backend)
opencode auth login        # choose "DeepSeek", paste your API key

# 3. optional: vision key for figure extraction
cp .env.example .env       # fill in DEEPSEEK_API_KEY

# 4. run the platform
python3.12 personal_research_platform.py
# → http://localhost:9000
```

Full prerequisites (Python 3.12, Node/npm, `opencode`, `agent-browser`, headed
Chrome, optional `127.0.0.1:7890` proxy) and a verification checklist are in
**[`installation.md`](installation.md)**.
