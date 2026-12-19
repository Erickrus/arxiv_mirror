# Installation

This project is an **arXiv mirror with an AI chat assistant**. It has three moving parts:

1. **A Tornado web server** (`personal_research_platform.py`) — mirrors arXiv abstracts + PDFs and serves the web UI on `http://localhost:9000`.
2. **An `opencode` chat backend** — one headless opencode ACP process per paper, driven by `chat/chat_manager.py` + `chat/acp_client.py`.
3. **A headed-Chrome "agent browser"** — the `pseudo-tavily` MCP server (`mcp/pseudo_tavily/`) that does real web search / page fetching through Chrome for deep-research.

These instructions target **macOS** (the paths below are macOS-specific).

---

## Prerequisites

| Tool | Version | How it's used |
|------|---------|---------------|
| Python **3.12** | 3.12.x | The server runtime (`tornado`, `pymupdf4llm`, etc.) |
| Node.js + npm | 18+ (24 tested) | `opencode` and `agent-browser` are npm globals |
| Google Chrome | any recent | Headed browser behind the search/fetch tools |
| (optional) local proxy | — | Auto-detected at `127.0.0.1:7890` |

> **Python 3.12 is required.** The default `python3` here is 3.14, which has no
> `tornado` build. Always use `python3.12` explicitly.

---

## 1. Python runtime + dependencies

Install Python 3.12 (Homebrew) and the project packages:

```bash
# Python 3.12 (if not already installed)
brew install python@3.12

# Dependencies — MUST use python3.12
python3.12 -m pip install -r requirements.txt
```

`requirements.txt` contains: `tornado`, `requests`, `beautifulsoup4`, `tqdm`,
`pymupdf4llm==2.2`, `openai`, `mcp`.

- `pymupdf4llm` ships `pymupdf`, which is what exports PDFs to markdown/images.
- `mcp` is the Model Context Protocol SDK used by the `pseudo-tavily` server.
- `openai` is the client used by `chat/extract_image.py` to call DeepSeek-Flash
  vision (OpenAI-compatible endpoint).

---

## 2. opencode

The chat backend spawns opencode via its ACP interface
(`opencode acp --cwd … --port …`).

```bash
npm install -g opencode-ai
```

### 2a. Authenticate the DeepSeek provider

The chat agent uses model `deepseek/deepseek-v4-pro` (hard-coded in
`chat/chat_manager.py`), so opencode needs a **deepseek** provider with a valid
API key:

```bash
opencode auth login
# choose "DeepSeek", paste your DeepSeek API key
```

This writes to `~/.local/share/opencode/auth.json`:

```json
{ "deepseek": { "type": "api", "key": "sk-…" } }
```

(If you use other providers too, e.g. OpenRouter, add them the same way. Only
`deepseek` is required for this project.)

> Note: this key is **separate** from the project's `.env` `DEEPSEEK_API_KEY`
> (see §4) — that one is read directly by `chat/extract_image.py`, not by opencode.

### 2b. Verify

```bash
opencode --version   # 1.19.0 in the reference install
```

---

## 3. agent-browser

The `pseudo-tavily` tools drive Chrome through the `agent-browser` CLI.

```bash
npm install -g agent-browser        # npm (as installed here)
# or:  brew install agent-browser    # Homebrew alternative
```

Verify:

```bash
agent-browser --version   # 0.27.1 in the reference install
```

---

## 4. Headed Chrome + the pseudo-tavily session

Search and page-fetching run against a **real, headed Chrome** with a dedicated
profile (`mcp/pseudo_tavily/.chrome-profile`). On first launch the server copies
login state (cookies, logins, preferences) out of your normal Chrome `Default`
profile so Google treats the session as signed in.

Requirements:

1. **Google Chrome installed** and (recommended) signed in to Google — otherwise
   search may hit bot/captcha walls. The profile it copies is at
   `~/Library/Application Support/Google/Chrome/Default`.
2. **(Optional) a local proxy** on `127.0.0.1:7890`. The browser auto-detects it
   and routes Chrome through it when present; it never starts or configures the
   proxy itself. If you don't use one, it goes direct.

The whole thing is wired up in the project's `opencode.json`, which registers the
MCP server so opencode (and the deep-research skill) can call it:

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "pseudo-tavily": {
      "type": "local",
      "command": ["python3.12", "mcp/pseudo_tavily/server.py"],
      "enabled": true,
      "timeout": 600000
    }
  }
}
```

`command` runs from the project root, so keep the relative path `mcp/...` intact.

---

## 5. Environment: `.env` (DeepSeek vision key)

`chat/extract_image.py` reads `DEEPSEEK_API_KEY` to call DeepSeek-Flash vision
(the chat agent can't see images itself, so it shells out to this script). Copy
the template and fill in the key:

```bash
cp .env.example .env
# edit .env:
#   DEEPSEEK_API_KEY=sk-…
```

> The key is looked up from the environment first, then from `./.env`. Keep `.env`
> out of version control / deployments — the repo ships `.env.example` instead.

---

## 6. Run the server

```bash
python3.12 personal_research_platform.py
```

On startup it:

- checks arxiv.org reachability (runs `install()` + `sync_abs()` when online),
- launches the Tornado app on port **9000**,
- prints `arxiv.org mirror is running: http://localhost:9000`.

Open http://localhost:9000 — the abstract/PDF mirror is served there, and each
paper has a **chat** view at `/chat/<paper_id>`.

The first time you open a chat for a paper, the backend:

1. exports that paper's PDF to markdown + images (`pymupdf4llm`), then
2. spawns an opencode ACP process and primes it with the paper context.

---

## 7. Verification checklist

- [ ] `python3.12 --version` → 3.12.x
- [ ] `python3.12 -m pip show tornado pymupdf4llm mcp` → all installed
- [ ] `opencode --version` and `opencode auth list` shows `deepseek`
- [ ] `agent-browser --version`
- [ ] Chrome signed in to Google (for search)
- [ ] `python3.12 personal_research_platform.py` runs without import errors
- [ ] http://localhost:9000 loads, and a paper chat returns an answer

---

## Troubleshooting

**`ModuleNotFoundError: No module named 'tornado'`**
You ran the wrong interpreter. Use `python3.12`, not `python3` (3.14).

**`opencode: command not found`**
Install it: `npm install -g opencode-ai`, and make sure npm's global bin is on `$PATH`.

**Chat answers come back empty / hang**
The agent needs the `deepseek` provider logged in (`opencode auth login`). Long
turns are expected — the prompt timeout is generous (`ACP_PROMPT_TIMEOUT`, default
1800 s).

**Search returns nothing / captcha walls**
The pseudo-tavily Chrome session isn't signed in, or the local proxy isn't up.
Make sure Chrome's `Default` profile is signed in to Google and (if you use one)
the proxy on `127.0.0.1:7890` is running.

**`DEEPSEEK_API_KEY not set` when the agent extracts a figure**
Copy `.env.example` → `.env` and fill in the key (§5).
