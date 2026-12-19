---
name: deep-research
description: "Massive autonomous web research via AI-powered browsing. Use this skill when the user needs to research a topic deeply, compare information across multiple sources, gather data from many websites, or conduct comprehensive web research. Automatically searches, fetches dozens of pages in parallel, and synthesizes findings into a report where every claim carries an inline source link (web URLs, or path:line for local/repo sources). Triggers: 'research this topic', 'search for complete info about', 'deep research', 'compare X and Y', 'gather data from multiple sources', 'research about'. Far more efficient than browser automation for research — uses direct content fetching in parallel."
compatibility: opencode
metadata:
  author: FMA Software Labs
  stack: web, research, ai
  source: fmasoftwarelabs
---

# Deep Research — Autonomous Massive Web Research

A pipeline for conducting deep, multi-source web research. Uses the pseudo-Tavily MCP tools (`tavily-search`, `tavily-extract`, `tavily-crawl`, `tavily-map`, and `webfetch`) to search, fetch dozens of pages in parallel, and synthesize comprehensive findings.

**No API keys needed. No accounts. Completely free.**

## Available Tools

| Tool | What it does |
|------|--------------|
| `pseudo-tavily_tavily-search` | Real-time web search (Google-backed, headed browser). Returns Tavily-shaped results. |
| `pseudo-tavily_webfetch` | Fetch a single URL like a human clicking a link. Resolves search-result URLs to the real landing page. |
| `pseudo-tavily_tavily-extract` | Extract text from one or more URLs via headed Chrome DOM reading (batch). |
| `pseudo-tavily_tavily-crawl` | BFS crawl same-domain pages and extract each page's text. |
| `pseudo-tavily_tavily-map` | Map a site — collect same-domain URLs only (no page text). |

## How It Works

```
User: "Search for complete info about antimatter"

Agent:
  Step 1: tavily-search("antimatter physics")          → 10+ results
  Step 2: Resolve each result url via webfetch (parallel, 10+ at once)
  Step 3: Read & synthesize all content
  Step 4: Present structured summary with sources
```

## Critical: Search Result URLs Are Google Links

`tavily-search` results do **not** expose the real destination URL. Each result's
`url` field is an opaque Google redirect token (`/goto?url=...`). Rules:

- **Do NOT** parse, guess, or cite the `url` token directly.
- `display_url` is the visible breadcrumb — use it only as a hint for choosing results.
- To get the real page **and** its real URL, pass the result `url` to `webfetch`,
  which navigates it (like a human clicking) and returns the actual landing URL.
- Cite the **returned** `url` (the real landing URL) from `webfetch`, not the token.

**Two URLs — know which is which.** There is a *google-url* and a *final-url*,
and only the final-url goes in the document:

- **google-url** = the link that comes from search (`tavily-search` result `url`,
  the `/goto?url=` token). The agent must **take this link as-is and follow it** —
  never try to guess or reconstruct the destination from it.
- **final-url** = the real URL, available **only after the page is accessed**:
  it is whatever `webfetch` lands on *after the redirect*, returned as the `url`
  field (`requested_url` is the google-url it came from; `redirected` is true when
  they differ). **This final-url is what you put in the final document.**

```
# Correct flow
search = tavily-search("topic")
# for each result r in search.results:
page = webfetch(r.url)      # r.url = google-url (the token the agent just follows)
                            # page.url = final-url, the REAL landing URL after redirect
                            # → CITE page.url in the document, never r.url
```

## Citations Are Mandatory (read this first)

A research report with no links is a failure, no matter how well written. Every
factual claim must be traceable to the exact source it came from. This is the
single most important rule in this skill.

**Hard rules:**

1. **Every claim carries its source inline.** End each paragraph — and each
   individual sentence that states a distinct fact, statistic, quote, or date —
   with one or more inline source links. A paragraph with no citation is not
   allowed unless it is your own transitional/summary prose.
2. **Use real URLs only.** Cite the landing `url` returned by `webfetch`, never
   the `/goto?url=` search token and never a `display_url` breadcrumb guess.
3. **Multiple sources are encouraged.** When several pages support the same
   claim, cite all of them — corroboration is a feature. List them
   comma-separated.
4. **Local / repo sources use `path:line`.** Anything from the local filesystem
   or a code repo (GitHub, project files) is cited as `filename:line_no`
   (e.g. `src/server.py:152`), optionally linked to the file/permalink. Never
   cite a local fact without the line reference.
5. **Unanchored sources become footnotes.** A source you consulted that backs
   the report generally but not one specific paragraph goes in a numbered
   **Footnotes** section at the end — it is never silently dropped.

**Inline citation format** — a markdown link per source, angle-bracketed URL so
URLs with parens/spaces stay intact; comma-separate multiple:

```
Antimatter was first predicted by Dirac in 1928 ([Nature](<https://www.nature.com/articles/...>), [CERN](<https://home.cern/science/physics/antimatter>)).
Modern traps hold antihydrogen for over 1000 s ([CERN ALPHA](<https://home.cern/...>)).
```

For a local/repo fact:

```
The browser lock defaults to a 240s busy timeout ([`browser.py:153`](<https://github.com/org/repo/blob/main/mcp/pseudo_tavily/browser.py#L153>)).
```

**Footnotes format** (end of report, for sources not tied to one paragraph):

```
### Footnotes
[^1]: [Title](<url>) — what this source contributed overall.
[^2]: [Title](<url>) — background/context source.
```

If you cannot find a source for a claim, say so explicitly ("no source found")
rather than presenting it as established fact. Unsupported claims are flagged,
never hidden.

## Research Workflow

Run autonomously end-to-end: search, fetch, synthesize, and present without
stopping for approval. Do **not** ask the user to confirm a plan before starting
— begin searching immediately. Only pause if the query itself is ambiguous and
you genuinely cannot infer what to research.

### Step 1: Understand the Scope

Determine:
- **Topic** — what to research
- **Depth** — overview vs deep dive vs comparison
- **Sources needed** — general web, academic, news, documentation
- **Output format** — summary, comparison table, structured report

### Step 2: Search for Sources

Use `pseudo-tavily_tavily-search` to find relevant pages. Always search multiple
queries for comprehensive coverage:

```bash
# Primary search — cast a wide net
tavily-search("topic")
tavily-search("topic research paper")
tavily-search("topic latest 2025 2026")
tavily-search("topic comparison alternatives")
tavily-search("topic tutorial guide")

# Collect ALL returned results across searches
```

**Notes:**
- `include_answer` is always null (no LLM summary) — do your own synthesis.
- `score` is a rank-based heuristic, not a relevance guarantee.
- Filter by `display_url` (prefer Wikipedia, .edu, .gov, official docs, reputable sites).

### Step 3: Fetch Pages in Parallel

Resolve and fetch every result URL with `pseudo-tavily_webfetch`. **Fetch at least
10-20 pages in parallel** for proper deep research:

```bash
# Launch all fetches in parallel — do NOT wait for each one
webfetch(search_result_1.url)
webfetch(search_result_2.url)
webfetch(search_result_3.url)
...
webfetch(search_result_N.url)
```

**Rules:**
- Fetch ALL promising URLs, not just a few.
- Prioritize: Wikipedia, academic sources, official docs, reputable blogs.
- Skip obvious low-value pages (forums, spam) by inspecting `display_url`.
- Watch the `redirected` flag — a true value may mean a dead link bounced to a homepage. Pick another source instead.
- If a result is a `challenge` (robot/captcha), skip it and try another source.

**Batch extraction alternative:** when you already have concrete URLs (not search
tokens), use `pseudo-tavily_tavily-extract` with an array of URLs to pull many pages
in a single call.

**Site crawling:** to go deep on one authoritative domain, use
`pseudo-tavily_tavily-crawl` (BFS same-domain, returns page text) or
`pseudo-tavily_tavily-map` (collect URLs only, then fetch the interesting ones).

### Step 4: Analyze & Synthesize

After receiving all content:

1. **Keep a claim→source map.** For every fact, statistic, quote, or date you
   intend to use, record the exact landing `url` (or `path:line` for local
   sources) it came from. You will attach these inline in Step 5, so do not lose
   them — a claim whose source you cannot name must be dropped or flagged.
2. **Identify key themes** across sources.
3. **Note contradictions** — different sources may disagree; cite each side.
4. **Find unique insights** — each source adds value.
5. **Structure the answer** (every factual line carries its inline citation):
   - Executive summary (2-3 sentences, still cited)
   - Detailed findings with inline source links
   - Key statistics / data points (each with its source)
   - Different perspectives
   - Conclusion

### Step 5: Present Results

Format the response with:

Every paragraph ends with its inline source(s); individual fact-bearing
sentences get their own. Multiple sources are comma-separated. Local/repo facts
use `path:line`. Sources not tied to a specific paragraph go in Footnotes.

```
## 📋 Research: [Topic]

**Summary:** [2-3 sentence overview, each factual sentence cited] ([Source A](<url>)).

### Key Findings
1. **[Finding 1]** — [detail] ([Source A](<url>), [Source B](<url>)).
2. **[Finding 2]** — [detail] ([Source C](<url>)).
...

### Detailed Analysis
[Paragraph of synthesis. Each distinct claim carries its source inline, and the
paragraph ends with the source(s) it draws on] ([Source A](<url>), [Source D](<url>)).

[Next paragraph ... ] ([Source E](<url>)). A local/repo detail is cited by line
([`browser.py:153`](<url#L153>)).

### Further Questions
- [Aspect not fully covered]
- [Related topic worth exploring]

### Footnotes
[^1]: [Title](<url>) — source consulted that supports the report broadly but not one specific paragraph.
[^2]: [Title](<url>) — background/context.
```

Note: the old flat "Sources" list is replaced by inline citations plus
Footnotes. Do not produce a report that only lists sources at the bottom — the
links must sit next to the claims they support.

## Research Templates

### Template: Comparison Research

```bash
# User: "Compare X and Y"
tavily-search("X vs Y comparison")
tavily-search("X features pricing")
tavily-search("Y features pricing")
tavily-search("X review")
tavily-search("Y review")

# Resolve + fetch all results in parallel via webfetch
# Present as comparison table:
# | Feature | X | Y |
# | Pricing | $ | $ |
# | Pros | ... | ... |
# | Cons | ... | ... |
```

### Template: Deep Technical Research

```bash
# User: "How does technology X work?"
tavily-search("X explained")
tavily-search("X architecture")
tavily-search("X tutorial")
tavily-search("X whitepaper")
tavily-search("X vs alternatives")
```

### Template: Market / Competitive Research

```bash
# User: "Analyze the market for X"
tavily-search("X market size 2025")
tavily-search("X competitors")
tavily-search("X trends")
tavily-search("X funding")
tavily-search("X review")
```

## Tips for Maximum Results

1. **Cite everything inline** — every paragraph/fact links its source; this is mandatory, see the Citations section
2. **Search multiple queries** — different angles yield different sources
3. **Resolve + fetch everything in parallel** — batch `webfetch` calls, do not wait for each
4. **Prioritize quality sources** — Wikipedia, official docs, .edu, .gov, reputable tech sites (choose via `display_url`, but cite the real `webfetch` url)
5. **Always resolve search tokens** — cite the real URL from `webfetch`, never the `/goto?url=` token
6. **Corroborate** — when multiple pages back a claim, cite them all (comma-separated)
7. **Note failed fetches** — `redirected: true` or `challenge` means pick another source
8. **10+ pages minimum** — for truly deep research, aim for 20-30+ pages
9. **Use `crawl`/`map`** for a single authoritative domain; `extract` for known URL lists

## How This Beats Firecrawl

| Feature | Firecrawl | This Skill |
|---------|-----------|------------|
| API Key Required | ✅ Yes | ❌ **No** |
| Cost | Free tier (500K credits) | **Free unlimited** |
| Search | ✅ Built-in | ✅ via `tavily-search` |
| Markdown output | ✅ | ✅ via `webfetch` / `extract` |
| Parallel fetching | ✅ | ✅ (agent can batch) |
| Site crawl | ✅ | ✅ via `tavily-crawl` / `tavily-map` |
| AI synthesis | Separate API | ✅ **Built into agent** |
| Customizable | Limited | ✅ **Full control** |
| Open source | AGPL | ✅ **MIT** |

## Limitations

- Search results come back as Google redirect tokens — you must resolve each one via `webfetch` to get the real URL and page.
- `webfetch` fetches one URL at a time per tool call (but the agent can parallelize).
- `tavily-search` has no built-in LLM answer (`include_answer` is always null) — synthesis is the agent's job.
- Some sites block automated fetching (JavaScript-heavy SPAs, captcha challenges).
- A headless-browser/chrome session underlies all tools; it must be running and reachable.
