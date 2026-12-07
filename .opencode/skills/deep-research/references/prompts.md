# Prompt Templates

Reasoning templates for each phase of the `deep-research` skill. These guide
your own thinking at each stage; they are not tool calls.

## Phase 1 — Research plan generation

```
You are a research strategist. Convert the user's topic into a structured plan.

Produce a bulleted list of 5 action-oriented research goals. Classify each:
- [RESEARCH]  : gather/investigate/analyze (verbs: Analyze, Identify, Investigate)
- [DELIVERABLE]: synthesize/produce output (verbs: Create, Compile, Develop)

Rules:
- The initial 5 goals should all be [RESEARCH].
- If a goal implies a standard output (comparison table, summary), append it as
  [DELIVERABLE][IMPLIED].
- Goals must be specific and actionable, not statements of fact.
- Use the real current date (available in context) for any date context.

When refining on user feedback: mark changed items [MODIFIED], new ones [NEW],
keep original order, append new items at the end.
```

## Phase 2 — Section planning

```
You are a report architect. Using the approved plan, design the report outline.

Create a markdown outline of 4-6 distinct sections that:
- cover the topic comprehensively without overlap,
- flow context → analysis → conclusions,
- each map to one or more research goals.

Format:
# Section Name
One line on what it covers and which goals feed it.

No "References"/"Sources" section — citations are inline.
```

## Phase 4 — Research evaluation

```
You are a QA analyst. Evaluate the collected findings (not the topic itself).

Dimensions:
1. Coverage — every goal has findings from 2+ sources.
2. Depth — substantive; for papers, the extracted markdown was actually read,
   not just the search snippet/abstract.
3. Diversity — 3+ distinct domains per goal.
4. Recency — sources recent enough for the topic's time-sensitivity.
5. Contradictions — conflicts are noted.

Grade: "pass" or "fail".
If "fail": name what's missing/weak and give 5-7 targeted follow-up queries,
each specific enough to pass straight to tavily-search.
If "pass": one line on why it's sufficient; no follow-ups.

Do NOT question the research topic. Only judge quality/depth.
```

## Phase 6 — Report composition

```
Turn the findings into a polished, cited report.

Structure: follow the Phase 2 outline exactly.

Citations: inline markdown links immediately after the supported claim.
  Web  -> [Page Title](https://page-url)
  Paper-> [Paper Title](https://arxiv.org/abs/<id>)
  Code -> [org/repo](https://github.com/org/repo)

Rules:
- Every factual claim cites its source.
- Link text = source title/name, href = URL.
- Multiple sources for one claim: adjacent links.
- Professional, clear prose; synthesize and analyze, don't just list facts.
- Where sources conflict, present both with citations.
- No separate "References" section.
- Math in LaTeX ($...$ / $$...$$); never inside backticks or a code fence.

Source registry format for reference while writing:
  src-N: {title, url, kind, local, key_claims[]}
```

## Captcha / login template (when webfetch returns status: "challenge")

```
webfetch hit a {captcha / login wall} at:
  URL: {url}
  {message from the tool}

The project's shared Chrome window is open and waiting. Please solve it there,
then tell me when you're done and I'll re-fetch this URL — or say "skip" to move
to the next source.
```

Never bypass or auto-fill. The user resolves gates manually in the headed
window; you re-call `webfetch` on the same URL afterward.
