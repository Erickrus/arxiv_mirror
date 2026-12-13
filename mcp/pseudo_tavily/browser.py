"""Browser engine for pseudo-tavily.

Every browser action shells out to the `agent-browser` CLI against a dedicated,
headed Chrome session named "pseudo_tavily" that uses a private user-data-dir
(``.chrome-profile``). On the first launch of a fresh instance we copy the
login state (cookies / logins / preferences) out of the user's real Chrome
``Default`` profile so Google treats us as already signed in. Caches are
skipped so the copy stays small and fast.

No LLM is involved anywhere: search results and page text are extracted purely
by walking the DOM via ``agent-browser eval``.
"""

import functools
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse

# ── Paths / constants ──────────────────────────────────────────────────────
# Session name is overridable so multiple server instances don't collide on the
# same Chrome session / user-data-dir. Each distinct session gets its own
# profile dir (".chrome-profile" for the default, ".chrome-profile-<name>"
# otherwise), keeping concurrent sessions fully isolated.
SESSION = os.environ.get("PSEUDO_TAVILY_SESSION", "pseudo_tavily")
_PKG_DIR = os.path.dirname(os.path.abspath(__file__))
if SESSION == "pseudo_tavily":
    PROFILE_DIR = os.path.join(_PKG_DIR, ".chrome-profile")
else:
    PROFILE_DIR = os.path.join(_PKG_DIR, ".chrome-profile-" + re.sub(r"[^A-Za-z0-9_.-]", "_", SESSION))
CHROME_ROOT = os.path.expanduser(
    "~/Library/Application Support/Google/Chrome"
)
_DEFAULT_SRC = os.path.join(CHROME_ROOT, "Default")

# Durable record of which tab is "ours" so a restarted server can re-adopt the
# same working tab instead of starting blind. Per-session so instances don't
# clobber each other's state. The live browser is always the source of truth;
# this file only speeds up picking our tab among whatever is open.
if SESSION == "pseudo_tavily":
    STATE_FILE = os.path.join(_PKG_DIR, ".tab-state.json")
else:
    STATE_FILE = os.path.join(
        _PKG_DIR, ".tab-state-" + re.sub(r"[^A-Za-z0-9_.-]", "_", SESSION) + ".json"
    )
# Stable label we pin on our canonical tab; survives id churn and lets us
# recognize our tab across restarts even when the saved id is stale.
CANONICAL_LABEL = "pt_main"

# Files/dirs that carry login state and are worth copying from Default.
_LOGIN_STATE_ITEMS = [
    "Cookies",
    "Cookies-journal",
    "Login Data",
    "Login Data-journal",
    "Login Data For Account",
    "Web Data",
    "Web Data-journal",
    "Preferences",
    "Secure Preferences",
    "Local Storage",
    "Session Storage",
    "Network",  # newer Chrome keeps Cookies under Default/Network/
    "Trust Tokens",
    "Affiliation Database",
]

# Within copied dirs (e.g. Network/), skip these heavy cache subtrees.
_SKIP_DIRNAMES = {
    "Cache",
    "Code Cache",
    "GPUCache",
    "DawnCache",
    "DawnGraphiteCache",
    "DawnWebGPUCache",
    "GraphiteDawnCache",
    "CacheStorage",
    "ScriptCache",
    "component_crx_cache",
    "ShaderCache",
}

AGENT_BROWSER = os.environ.get("AGENT_BROWSER_BIN", "agent-browser")

# Default google result-extraction timeout budget.
_NAV_TIMEOUT_MS = 25000

# ── Local proxy auto-detection ──────────────────────────────────────────────
# If a local proxy is listening on 127.0.0.1:7890 we route Chrome through it,
# otherwise we use the direct network. The probe result is cached (the proxy is
# assumed stable) so we don't TCP-probe on every launch. Detection is passive;
# we never start or configure the proxy.
import socket  # noqa: E402

PROXY_HOST = os.environ.get("PSEUDO_TAVILY_PROXY_HOST", "127.0.0.1")
PROXY_PORT = int(os.environ.get("PSEUDO_TAVILY_PROXY_PORT", "7890"))
PROXY_URL = os.environ.get("PSEUDO_TAVILY_PROXY_URL") or (
    "http://%s:%d" % (PROXY_HOST, PROXY_PORT)
)
_PROXY_TTL = float(os.environ.get("PSEUDO_TAVILY_PROXY_TTL", "300"))  # seconds
_PROXY_PROBE_TIMEOUT = float(os.environ.get("PSEUDO_TAVILY_PROXY_PROBE_TIMEOUT", "0.4"))

_proxy_cache = {"at": 0.0, "up": False}


def proxy_available():
    """Cached TCP probe of the local proxy. True if reachable."""
    now = time.time()
    if now - _proxy_cache["at"] < _PROXY_TTL:
        return _proxy_cache["up"]
    up = False
    try:
        with socket.create_connection((PROXY_HOST, PROXY_PORT), _PROXY_PROBE_TIMEOUT):
            up = True
    except OSError:
        up = False
    _proxy_cache["at"] = time.time()
    _proxy_cache["up"] = up
    return up


# ── PDF download / extraction config ────────────────────────────────────────
# PDFs can't be read from Chrome's DOM, so webfetch downloads them over HTTP
# (through the detected proxy) and extracts text with PyMuPDF. Downloads land
# in the project's existing arxiv mirror dir when it exists, so an already
# mirrored paper is reused instead of re-downloaded.
_PROJECT_ROOT = os.path.abspath(os.path.join(_PKG_DIR, "..", ".."))
_MIRROR_PDF_DIR = os.path.join(_PROJECT_ROOT, "pdf")
PDF_DIR = os.environ.get(
    "PSEUDO_TAVILY_PDF_DIR",
    _MIRROR_PDF_DIR if os.path.isdir(_MIRROR_PDF_DIR) else os.path.join(_PKG_DIR, "downloads"),
)
_ARXIV_PDF_RE = re.compile(r"arxiv\.org/(?:pdf|abs)/([0-9]{4}\.[0-9]{4,5}(?:v[0-9]+)?)", re.I)


def _proxies():
    """requests-style proxy mapping when the local proxy is up, else None."""
    if proxy_available():
        return {"http": PROXY_URL, "https": PROXY_URL}
    return None


class BrowserError(RuntimeError):
    """Raised when an agent-browser command fails."""


# ── Single-browser serialization ────────────────────────────────────────────
# All tools drive ONE headed Chrome (one session, one profile, one active tab),
# and Chrome genuinely cannot service two navigations/evals at once. FastMCP
# runs each sync tool in its own worker thread and dispatches requests
# concurrently, so without a lock two overlapping calls (e.g. a deep-research
# search fan-out, or a search overlapping a webfetch) would stomp on the same
# tab and hang until the client gives up with "-32001 request timed out".
#
# We serialize at the public-entry granularity: one tool call holds the lock for
# its whole open→fill→press→wait→eval sequence, so it is atomic against other
# tool calls. A reentrant lock lets composed calls nest freely on one thread
# (crawl_site → map_site + extract_url → fetch_page) without self-deadlock.
# Concurrent callers queue; a caller that waits past PSEUDO_TAVILY_BUSY_TIMEOUT
# gets a clean "busy" error instead of wedging the browser or hanging the client.
_BROWSER_LOCK = threading.RLock()
_BUSY_TIMEOUT = float(os.environ.get("PSEUDO_TAVILY_BUSY_TIMEOUT", "240"))


def serialized(fn):
    """Run ``fn`` while holding the single-browser lock (bounded wait)."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not _BROWSER_LOCK.acquire(timeout=_BUSY_TIMEOUT):
            raise BrowserError(
                "pseudo-tavily browser busy with another request "
                "(waited %ss); retry shortly." % _BUSY_TIMEOUT
            )
        try:
            return fn(*args, **kwargs)
        finally:
            _BROWSER_LOCK.release()

    return wrapper


# ── agent-browser subprocess wrapper ───────────────────────────────────────
def _base_cmd():
    cmd = [
        AGENT_BROWSER,
        "--session", SESSION,
        "--profile", PROFILE_DIR,
        "--headed",
    ]
    # Route through the local proxy when detected (cached probe). The proxy only
    # takes effect on the launch that first creates the session; once the daemon
    # is running agent-browser ignores launch flags, which is fine — the running
    # Chrome keeps whatever proxy it started with.
    if proxy_available():
        cmd += ["--proxy", PROXY_URL]
    return cmd


def _run(args, timeout=60, check=True):
    """Run an agent-browser subcommand; return CompletedProcess.

    A subprocess timeout is converted to BrowserError so that best-effort
    callers (``check=False``) can swallow it the same way they swallow other
    agent-browser failures. Some commands (e.g. ``wait --load networkidle`` on
    a Google results page that never goes idle) are expected to time out.
    """
    env = dict(os.environ)
    env["AGENT_BROWSER_HEADED"] = "1"  # headless is never allowed here
    cmd = _base_cmd() + list(args)
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, env=env
        )
    except subprocess.TimeoutExpired:
        if check:
            raise BrowserError(
                "agent-browser %s timed out after %ss" % (" ".join(args[:2]), timeout)
            )
        # best-effort caller: synthesize an empty result so it can continue
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="timeout")
    if check and proc.returncode != 0:
        raise BrowserError(
            "agent-browser %s failed (exit %d): %s"
            % (" ".join(args[:2]), proc.returncode, (proc.stderr or proc.stdout).strip())
        )
    return proc


def _eval(js, timeout=60):
    """Run JS in the page and return the parsed JSON result.

    agent-browser `eval` prints the value; we request JSON by wrapping the
    expression so booleans/objects round-trip cleanly.
    """
    proc = _run(["eval", js, "--json"], timeout=timeout)
    out = (proc.stdout or "").strip()
    if not out:
        return None
    try:
        parsed = json.loads(out)
    except json.JSONDecodeError:
        return out
    # agent-browser --json wraps eval as
    #   {"success":true,"data":{"origin":<url>,"result":<value>},"error":null}
    if isinstance(parsed, dict) and "data" in parsed and "success" in parsed:
        data = parsed.get("data")
        if isinstance(data, dict) and "result" in data:
            return data["result"]
        return data
    return parsed


# ── Session detection ──────────────────────────────────────────────────────
def _session_running():
    """True if a 'pseudo_tavily' agent-browser session is already alive."""
    try:
        proc = subprocess.run(
            [AGENT_BROWSER, "session", "list", "--json"],
            capture_output=True, text=True, timeout=15,
        )
    except Exception:
        return False
    if proc.returncode != 0:
        return False
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return False
    sessions = (data.get("data") or {}).get("sessions") or []
    return SESSION in sessions


# ── Profile copy (login state only) ────────────────────────────────────────
def _copytree_filtered(src, dst):
    """Recursive copy of a dir, skipping cache subtrees. Best-effort per file."""
    os.makedirs(dst, exist_ok=True)
    for name in os.listdir(src):
        if name in _SKIP_DIRNAMES:
            continue
        s = os.path.join(src, name)
        d = os.path.join(dst, name)
        try:
            if os.path.isdir(s):
                _copytree_filtered(s, d)
            else:
                shutil.copy2(s, d)
        except (OSError, shutil.Error):
            # Locked SQLite / permission issues: skip, keep going.
            pass


def copy_profile():
    """Overwrite .chrome-profile with login state from the real Default profile.

    Copies `Local State` (holds the os_crypt key reference) to the profile root
    and the login-state items into `<PROFILE_DIR>/Default/`. Caches are skipped.
    """
    # Fresh start: remove any stale profile so we truly overwrite.
    if os.path.isdir(PROFILE_DIR):
        shutil.rmtree(PROFILE_DIR, ignore_errors=True)
    os.makedirs(os.path.join(PROFILE_DIR, "Default"), exist_ok=True)

    # Local State (Chrome root level).
    ls_src = os.path.join(CHROME_ROOT, "Local State")
    if os.path.isfile(ls_src):
        try:
            shutil.copy2(ls_src, os.path.join(PROFILE_DIR, "Local State"))
        except (OSError, shutil.Error):
            pass

    # Per-item login state under Default/.
    dst_default = os.path.join(PROFILE_DIR, "Default")
    for item in _LOGIN_STATE_ITEMS:
        s = os.path.join(_DEFAULT_SRC, item)
        if not os.path.exists(s):
            continue
        d = os.path.join(dst_default, item)
        if os.path.isdir(s):
            _copytree_filtered(s, d)
        else:
            try:
                shutil.copy2(s, d)
            except (OSError, shutil.Error):
                pass


# ── Lifecycle ──────────────────────────────────────────────────────────────
def ensure_browser():
    """Ensure a headed Chrome session is up. Copy profile only for new instances."""
    if _session_running():
        return  # reuse existing instance; do NOT recopy the profile
    copy_profile()
    # Launch headed, staged on about:blank. open with no url stays on blank.
    _run(["open"], timeout=90)


def close_browser():
    """Close the session (used by tests/teardown)."""
    try:
        _run(["close"], check=False)
    except Exception:
        pass


# ── Durable tab state ───────────────────────────────────────────────────────
def _load_state():
    """Read the persisted tab state, or {} if absent/corrupt."""
    try:
        with open(STATE_FILE, "r") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(tab_id):
    """Persist the canonical tab id (best-effort; never raises)."""
    try:
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"tab_id": tab_id, "label": CANONICAL_LABEL,
                       "updated_at": time.time()}, f)
        os.replace(tmp, STATE_FILE)
    except OSError:
        pass


def _list_tabs():
    """Return the live tab list [{tabId,label,url,active,...}], [] on failure."""
    proc = _run(["tab", "list", "--json"], timeout=15, check=False)
    try:
        d = json.loads((proc.stdout or "{}").strip() or "{}")
    except json.JSONDecodeError:
        return []
    tabs = (d.get("data") or {}).get("tabs") if isinstance(d, dict) else None
    return tabs if isinstance(tabs, list) else []


def _is_disposable(tab):
    """True if a tab is one WE plausibly leaked and may close on reconcile.

    Conservative on purpose: only blank tabs and Google surfaces (home,
    /search, the /sorry interstitial) count. A page the user opened themselves
    (some article, their mail, etc.) is left untouched.
    """
    url = (tab.get("url") or "").lower()
    if url in ("", "about:blank", "chrome://newtab/"):
        return True
    return "google." in url


def _switch(ref):
    """Switch to a tab by id or label; return True on success."""
    p = _run(["tab", str(ref)], timeout=15, check=False)
    return p.returncode == 0


def _tab_matches(tab, ref):
    """True if a tab dict corresponds to the given id-or-label ref."""
    return ref and (tab.get("tabId") == ref or tab.get("label") == ref)


def _pick_canonical(tabs, saved):
    """Choose which live tab should be our canonical one, by priority.

    1. the saved tab (id or label) if still alive;
    2. our labelled tab if present;
    3. any Google tab that has a query box (an active results/home page);
    4. the active tab;
    5. None -> caller must create one.
    """
    saved_id = (saved or {}).get("tab_id")
    for t in tabs:
        if _tab_matches(t, saved_id):
            return t
    for t in tabs:
        if t.get("label") == CANONICAL_LABEL:
            return t
    for t in tabs:
        if "google." in (t.get("url") or "").lower():
            return t
    for t in tabs:
        if t.get("active"):
            return t
    return tabs[0] if tabs else None


def check_status():
    """Read-only snapshot of the browser/tab situation. Mutates nothing."""
    running = _session_running()
    if not running:
        return {"session_running": False, "tab_count": 0,
                "canonical_tab": None, "canonical_url": "", "extra_tabs": []}
    tabs = _list_tabs()
    saved = _load_state()
    chosen = _pick_canonical(tabs, saved)
    chosen_id = chosen.get("tabId") if chosen else None
    extras = [t.get("tabId") for t in tabs if t.get("tabId") != chosen_id]
    return {
        "session_running": True,
        "tab_count": len(tabs),
        "canonical_tab": chosen_id,
        "canonical_url": (chosen.get("url") if chosen else "") or "",
        "extra_tabs": extras,
        "saved_tab": saved.get("tab_id"),
    }


def soft_restart():
    """Reconcile live browser state down to a single canonical tab.

    The live ``tab list`` is the source of truth; the saved state file only
    helps pick which existing tab is ours. We adopt one tab, close the leftover
    disposable tabs (blank/Google surfaces) from any prior buggy run, and
    persist the adopted tab's id. A tab the user opened themselves is left
    alone. Returns the resulting :func:`check_status` snapshot.
    """
    ensure_browser()
    tabs = _list_tabs()
    saved = _load_state()
    chosen = _pick_canonical(tabs, saved)

    if chosen is None:
        # Nothing usable: create our labelled tab from scratch.
        p = _run(["tab", "new", "--label", CANONICAL_LABEL], timeout=30, check=False)
        try:
            d = json.loads((p.stdout or "{}").strip() or "{}")
            chosen_id = (d.get("data") or {}).get("tabId")
        except json.JSONDecodeError:
            chosen_id = None
        _save_state(chosen_id or CANONICAL_LABEL)
        return check_status()

    chosen_id = chosen.get("tabId")
    _switch(chosen_id)
    # Close only the leftover tabs that are plausibly ours; keep user tabs.
    for t in tabs:
        if t.get("tabId") == chosen_id:
            continue
        if _is_disposable(t):
            _run(["tab", "close", t.get("tabId")], timeout=15, check=False)
    _switch(chosen_id)
    _save_state(chosen_id)
    return check_status()


# Run the reconcile exactly once per process, lazily, under the browser lock.
_reconciled = False


def _ensure_reconciled():
    global _reconciled
    if _reconciled:
        return
    with _BROWSER_LOCK:
        if _reconciled:
            return
        try:
            soft_restart()
        except Exception:
            pass
        _reconciled = True


# ── Tab health / peek ──────────────────────────────────────────────────────
def _current_url():
    """Best-effort current URL, '' if the tab is gone/unreachable."""
    try:
        proc = _run(["get", "url", "--json"], timeout=15, check=False)
        data = json.loads((proc.stdout or "{}").strip() or "{}")
        if isinstance(data, dict):
            return data.get("data") or ""
    except Exception:
        pass
    return ""


@serialized
def tab_info():
    """Peek at the active tab: {url, title, tabs}. Safe to call anytime."""
    ensure_browser()
    info = {"url": "", "title": "", "tabs": []}
    try:
        info["url"] = _current_url()
        p = _run(["get", "title", "--json"], timeout=15, check=False)
        d = json.loads((p.stdout or "{}").strip() or "{}")
        info["title"] = d.get("data") or ""
        pt = _run(["tab", "list", "--json"], timeout=15, check=False)
        dt = json.loads((pt.stdout or "{}").strip() or "{}")
        info["tabs"] = (dt.get("data") or dt) if isinstance(dt, (dict, list)) else []
    except Exception:
        pass
    return info


def _ensure_live_tab():
    """Make sure our single canonical tab is the active, controllable page.

    agent-browser auto-reconnects to its daemon, but the active pointer can
    drift (or the tab can be closed). We first try to re-select our canonical
    tab — by saved id, then by label — so we keep operating on ONE tab instead
    of spawning a new blank each time (the old behaviour that leaked
    ``(blank + google) × N`` tabs). Only if nothing usable remains do we create
    a fresh labelled tab, and persist it.
    """
    if _current_url():
        return
    # Active pointer is dead/empty: try to return to our known tab.
    saved_id = (_load_state() or {}).get("tab_id")
    if saved_id and _switch(saved_id) and _current_url():
        return
    if _switch(CANONICAL_LABEL) and _current_url():
        return
    # Nothing to re-adopt: create our labelled tab and record it.
    p = _run(["tab", "new", "--label", CANONICAL_LABEL], timeout=30, check=False)
    try:
        d = json.loads((p.stdout or "{}").strip() or "{}")
        new_id = (d.get("data") or {}).get("tabId")
    except json.JSONDecodeError:
        new_id = None
    if new_id:
        _save_state(new_id)
    if not _current_url():
        # Last resort: relaunch the session on about:blank.
        _run(["open"], timeout=90, check=False)


# ── Helpers ────────────────────────────────────────────────────────────────
def _registrable(host):
    """Crude eTLD+1 for same-site checks (good enough for common TLDs)."""
    parts = (host or "").lower().split(".")
    if len(parts) <= 2:
        return ".".join(parts)
    # handle co.uk / com.cn style two-level public suffixes
    two_level = {"co", "com", "org", "net", "gov", "edu", "ac"}
    if parts[-2] in two_level and len(parts) >= 3:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _dismiss_consent():
    """Best-effort click of Google's 'before you continue' consent button."""
    js = r"""
(() => {
  const txts = ['accept all','i agree','accept','agree','reject all'];
  const btns = Array.from(document.querySelectorAll('button, [role=button], input[type=submit]'));
  for (const b of btns) {
    const t = (b.innerText || b.value || '').trim().toLowerCase();
    if (txts.some(x => t === x || t.startsWith(x))) { b.click(); return true; }
  }
  return false;
})()
"""
    try:
        return bool(_eval(js, timeout=15))
    except BrowserError:
        return False


# JS that scrapes the Google results page into [{title,url,content,cite}].
#
# Modern Google wraps each organic result link as
# ``https://www.google.com/goto?url=<opaque token>`` — the real destination is
# NOT in the href and is NOT recoverable from the page. We deliberately do NOT
# try to reconstruct it (the old <cite>-breadcrumb parsing fabricated truncated,
# often 404/redirecting URLs like "github.com/04_gqa/README" or "arxiv.org/abs").
# A human never reads the URL off the page — they click the link and see where
# they land. So ``url`` here is the *navigable* google href; the caller resolves
# the true destination by actually opening it (see fetch_page). ``cite`` is the
# visible breadcrumb text, kept only as a human-readable hint for choosing which
# result to open — never treated as the real URL.
_GOOGLE_EXTRACT_JS = r"""
(() => {
  const out = [];
  const seen = new Set();
  // Only skip Google's own chrome (sign-in, policies, image/news tabs, etc.);
  // the /goto? and /url? result wrappers are explicitly allowed through.
  const chrome = /accounts\.google|policies\.google|support\.google|\/preferences|\/setprefs|\/advanced_search/i;

  const anchors = Array.from(document.querySelectorAll('a')).filter(a => a.querySelector('h3'));
  for (const a of anchors) {
    const ghref = a.href || '';
    if (!ghref || chrome.test(ghref)) continue;
    const h3 = a.querySelector('h3');
    const title = (h3 ? h3.innerText : '').trim();
    if (!title) continue;

    // climb to the result container
    let block = a;
    for (let i = 0; i < 5 && block.parentElement; i++) block = block.parentElement;

    const citeEl = block ? block.querySelector('cite') : null;
    const cite = (citeEl ? citeEl.innerText : '').trim();

    let content = '';
    if (block) {
      const clone = block.cloneNode(true);
      clone.querySelectorAll('h3, cite').forEach(n => n.remove());
      content = (clone.innerText || '').replace(/\s+/g, ' ').trim();
    }
    if (content.length > 600) content = content.slice(0, 600);

    // Dedup on the navigable href (the only stable per-result key we have).
    const key = ghref.split('#')[0];
    if (seen.has(key)) continue;
    seen.add(key);
    // url = the navigable google link; the real destination is resolved by
    // opening it. cite is a display-only hint, NOT a usable URL.
    out.push({ title, url: ghref, content, cite });
  }
  return out;
})()
"""


def _on_google_with_box():
    """True if the current tab is already a Google page with a usable query box.

    Lets consecutive searches reuse the open Google tab (home or results)
    instead of re-navigating to the home page every time.
    """
    cur = _current_url()
    if isinstance(cur, dict):
        cur = cur.get("url") or ""
    if "google." not in (cur or "").lower():
        return False
    try:
        has_box = _eval(
            "(() => !!document.querySelector('textarea[name=q], input[name=q]'))()",
            timeout=10,
        )
    except BrowserError:
        return False
    return bool(has_box)


@serialized
def _results_page_ready(timeout_ms=9000):
    """Poll until the current tab shows organic result anchors (a>h3).

    More reliable than waiting on the word "results" or networkidle: those can
    pass on the home page or an interstitial, whereas an ``a > h3`` means the
    organic results list has actually rendered. Returns True once seen.
    """
    deadline = time.time() + max(timeout_ms, 0) / 1000.0
    while True:
        try:
            n = _eval("(() => document.querySelectorAll('a h3').length)()", timeout=10)
        except BrowserError:
            n = 0
        if isinstance(n, (int, float)) and n > 0:
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.4)


@serialized
def search(query, max_results=10, lang=None, time_range=None, topic="general"):
    """Run a Google search in headed Chrome and return [{title,url,content}].

    We navigate to google.com's home page and type into the search box, then
    press Enter — the way a person searches. Hitting ``/search?q=`` URLs
    directly reliably triggers Google's "unusual traffic" robot check, so that
    path is deliberately avoided.
    """
    ensure_browser()
    _ensure_reconciled()
    _ensure_live_tab()

    # Reuse the one shared tab the way a human would, in priority order:
    #   1. Already on a Google page with a query box → just retype into it.
    #   2. Not on Google (e.g. we fetched an article into this tab) → step BACK
    #      in history; a prior search left the Google results page (which has a
    #      box) one hop back, so Back returns to it without a fresh page load.
    #   3. Still no box (no history, or Back landed somewhere else) → load the
    #      google.com home page as a last resort.
    # This keeps the session on a single tab and avoids re-navigating to the
    # home page every call.
    if not _on_google_with_box():
        _run(["back"], timeout=20, check=False)
        if not _on_google_with_box():
            _run(["open", "https://www.google.com/"], timeout=90)
    _dismiss_consent()

    # Find the search box and type the query (the human way).
    box = "textarea[name=q], input[name=q]"
    try:
        _run(["wait", box], timeout=20, check=False)
        _run(["click", box], timeout=15, check=False)  # focus so Enter submits
        _run(["fill", box, query], timeout=20)
    except BrowserError:
        # Fallback: focus then keyboard-type (no selector).
        _run(["click", box], timeout=15, check=False)
        _run(["keyboard", "type", query], timeout=20, check=False)
    _run(["press", "Enter"], timeout=20, check=False)

    # Submit reliably: pressing Enter can be swallowed by the autocomplete
    # dropdown or lost when focus isn't on the box, leaving us on the home page
    # with no results. If we're not on a /search page shortly after Enter,
    # submit the form directly — exactly what clicking the "Google Search"
    # button does (same navigation, still no direct /search?q= URL typed in).
    if not _results_page_ready(1500):
        _eval(
            "(() => { const e=document.querySelector('textarea[name=q],input[name=q]');"
            " if (e && e.form) { e.form.submit(); return true; } return false; })()",
            timeout=10,
        )

    # Wait for actual organic result anchors (a>h3) to render — not just the
    # word "results" or networkidle, which can pass on a blank/interstitial page.
    _results_page_ready(9000)
    try:
        _run(["wait", "--load", "networkidle"], timeout=20, check=False)
    except BrowserError:
        pass
    _dismiss_consent()

    results = _eval(_GOOGLE_EXTRACT_JS, timeout=45) or []
    if not isinstance(results, list):
        results = []
    return results


# ── Extract ────────────────────────────────────────────────────────────────
_EXTRACT_TEXT_JS = r"""
(() => {
  const pick = document.querySelector('main, article, [role=main]') || document.body;
  const title = document.title || '';
  let text = (pick.innerText || document.body.innerText || '').replace(/\n{3,}/g, '\n\n').trim();
  return { title, text };
})()
"""

_EXTRACT_LINKS_JS = r"""
(() => Array.from(document.querySelectorAll('a[href]'))
  .map(a => a.href)
  .filter(h => /^https?:/i.test(h)))()
"""


@serialized
def extract_url(url, timeout=90):
    """Navigate to url in headed Chrome and return {url,title,raw_content}.

    Thin wrapper over :func:`fetch_page` (text mode) so the tavily-extract /
    -crawl tools and the webfetch tool share one navigation+extraction path and
    one browser. ``raw_content`` is Tavily's field name for the page text; a
    challenge page surfaces as a BrowserError to keep callers' error handling
    unchanged.
    """
    data = fetch_page(url, fmt="text", max_chars=0, timeout=timeout)
    return {
        "url": data["url"],
        "title": data.get("title", ""),
        "raw_content": data.get("content", ""),
    }


class ChallengeError(BrowserError):
    """Raised when a robot/captcha challenge needs human interaction.

    The headed Chrome window is left open on the challenge so the user can
    solve it by hand, then retry the same URL.
    """


_CHALLENGE_SIGNS = (
    "verify you are human",
    "are you a robot",
    "i'm not a robot",
    "i am not a robot",
    "please complete the security check",
    "checking your browser before accessing",
    "needs to review the security of your connection",
    "unusual traffic",
    "press and hold",
    "captcha",
    "hcaptcha",
    "recaptcha",
    "cf-challenge",
)


def _is_challenge(url, text):
    """Heuristic: short page dominated by a bot-verification prompt."""
    t = (text or "").lower()
    if not t:
        return False
    return len(t) < 2500 and any(s in t for s in _CHALLENGE_SIGNS)


def _get_html_body(timeout=45):
    """Return the page's <body> inner HTML via agent-browser."""
    proc = _run(["get", "html", "body", "--json"], timeout=timeout, check=False)
    try:
        d = json.loads((proc.stdout or "{}").strip() or "{}")
        if isinstance(d, dict):
            return d.get("data") or ""
    except json.JSONDecodeError:
        return (proc.stdout or "")
    return ""


# ── PDF handling ─────────────────────────────────────────────────────────────
def _looks_like_pdf_url(url):
    """Heuristic: does this URL point at a PDF (by path or arxiv pattern)?"""
    u = (url or "").lower().split("#")[0].split("?")[0]
    return u.endswith(".pdf") or bool(_ARXIV_PDF_RE.search(url or ""))


def _mirror_path_for(url):
    """If the URL is an arxiv paper already in the local pdf/ mirror, return it."""
    m = _ARXIV_PDF_RE.search(url or "")
    if not m:
        return None
    arxiv_id = m.group(1)
    exact = os.path.join(PDF_DIR, arxiv_id + ".pdf")
    if os.path.isfile(exact):
        return exact
    # Versionless id given but a versioned file exists (or vice-versa): match prefix.
    base = re.sub(r"v[0-9]+$", "", arxiv_id)
    try:
        for name in sorted(os.listdir(PDF_DIR)):
            if name.endswith(".pdf") and re.sub(r"v[0-9]+$", "", name[:-4]) == base:
                return os.path.join(PDF_DIR, name)
    except OSError:
        pass
    return None


def _download_pdf(url, timeout=90):
    """Download a PDF over HTTP (proxy-aware) and return (path, from_cache).

    arxiv papers reuse the local mirror when present; otherwise the file is
    saved into PDF_DIR named by arxiv id, or by URL basename for non-arxiv PDFs.
    """
    import requests  # local import: only needed for PDF fetches

    cached = _mirror_path_for(url)
    if cached:
        return cached, True

    m = _ARXIV_PDF_RE.search(url or "")
    if m:
        fname = m.group(1) + ".pdf"
        # normalise abs/ URLs to the pdf endpoint
        dl_url = "https://arxiv.org/pdf/" + m.group(1)
    else:
        base = os.path.basename(urllib.parse.urlparse(url).path) or "download.pdf"
        fname = base if base.lower().endswith(".pdf") else base + ".pdf"
        dl_url = url

    os.makedirs(PDF_DIR, exist_ok=True)
    dest = os.path.join(PDF_DIR, fname)
    try:
        resp = requests.get(
            dl_url, timeout=timeout, proxies=_proxies(),
            headers={"User-Agent": "Mozilla/5.0 (pseudo-tavily webfetch)"},
            stream=True,
        )
        resp.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)
    except Exception as e:  # requests.RequestException + OSError
        raise BrowserError("PDF download failed for %s: %s" % (dl_url, e))
    return dest, False


def fetch_pdf(url, max_chars=200000, timeout=90):
    """Download a PDF (if needed) and return its local path + metadata.

    webfetch does NOT extract PDF text itself — the project already owns that
    (chat/pdf_to_md.py → markdown + images via pymupdf4llm). This only makes
    the file available locally (reusing the pdf/ mirror when present) and hands
    back ``saved_path`` for the system to process. ``content`` is left empty;
    ``max_chars`` is accepted for signature parity but unused.
    """
    path, from_cache = _download_pdf(url, timeout=timeout)
    return {
        "url": url,
        "requested_url": url,
        "title": os.path.basename(path),
        "format": "pdf",
        "kind": "pdf",
        "content": "",          # extraction is handled downstream by the system
        "truncated": False,
        "saved_path": path,
        "from_cache": from_cache,
        "via": "mirror" if from_cache else (
            ("proxy %s:%d" % (PROXY_HOST, PROXY_PORT)) if proxy_available() else "direct"
        ),
    }


@serialized
def fetch_page(url, fmt="text", max_chars=200000, timeout=90):
    """Load url in the shared headed Chrome and return rendered content.

    fmt: "text" (readable text, default) or "html" (<body> HTML).
    Raises ChallengeError if a robot/captcha page is detected, leaving the
    window open for the user to solve it manually.

    PDF URLs (including arxiv) can't be read from Chrome's DOM, so they are
    downloaded over HTTP and text-extracted instead of being opened in the
    browser. HTML "fmt" is ignored for PDFs.
    """
    if _looks_like_pdf_url(url):
        return fetch_pdf(url, max_chars=max_chars, timeout=timeout)

    ensure_browser()
    _ensure_reconciled()
    _ensure_live_tab()

    # Navigate the link in the SINGLE shared tab (never open a new one), then
    # read where we actually LAND. The real destination is never parsed from
    # the href or the page — a Google result href is an opaque
    # ``/goto?url=<token>`` that only resolves by navigating it (and any URL can
    # redirect). ``final_url`` is therefore whatever Chrome ended up on, not
    # what we guessed. We deliberately do NOT ``tab new``/``tab close`` around
    # the fetch: that cycle used to move the daemon's active-tab pointer off the
    # Google results tab, so the next search could no longer see it and spawned
    # a fresh blank + Google tab, leaking ``(blank + google) × N`` tabs over a
    # long-lived server. Reusing the one tab keeps the session at a single tab;
    # the next search simply re-navigates it to google.com (see search()).
    challenge = False
    try:
        _run(["open", url], timeout=timeout)
        try:
            _run(["wait", "--load", "networkidle"], timeout=30, check=False)
        except BrowserError:
            pass

        cur = _current_url()
        if isinstance(cur, dict):
            cur = cur.get("url") or ""
        final_url = cur or url
        data = _eval(_EXTRACT_TEXT_JS, timeout=45) or {}
        text = (data.get("text") or "") if isinstance(data, dict) else ""
        title = (data.get("title") or "") if isinstance(data, dict) else ""

        if _is_challenge(final_url, text):
            # Leave the tab OPEN so the user can solve the captcha by hand.
            challenge = True
            raise ChallengeError(
                "Robot/captcha challenge detected at %s. The Chrome window is "
                "open and waiting — solve the challenge by hand, then call "
                "webfetch again for the same URL." % final_url
            )

        content = _get_html_body(timeout=45) if fmt == "html" else text
        truncated = False
        if max_chars and len(content) > max_chars:
            content = content[:max_chars]
            truncated = True
        return {
            "url": final_url,          # the REAL page we landed on
            "requested_url": url,      # what was asked for (differs on redirect)
            "redirected": final_url.split("#")[0] != url.split("#")[0],
            "title": title,
            "format": fmt,
            "content": content,
            "truncated": truncated,
            "via": ("proxy %s:%d" % (PROXY_HOST, PROXY_PORT)) if proxy_available() else "direct",
        }
    finally:
        # Single shared tab: nothing to close. On a challenge the tab is left on
        # the challenge page for the user to solve by hand; otherwise it stays
        # on the fetched page and the next search re-navigates it to Google.
        pass


def _page_links(url, timeout=90):
    """Open url and return the list of absolute http(s) links on the page."""
    ensure_browser()
    _run(["open", url], timeout=timeout)
    try:
        _run(["wait", "--load", "networkidle"], timeout=20, check=False)
    except BrowserError:
        pass
    links = _eval(_EXTRACT_LINKS_JS, timeout=30) or []
    return links if isinstance(links, list) else []


def _match_paths(path, select_paths, exclude_paths):
    """Apply Tavily-style path include/exclude regex lists."""
    for pat in (exclude_paths or []):
        try:
            if re.search(pat, path):
                return False
        except re.error:
            pass
    if select_paths:
        for pat in select_paths:
            try:
                if re.search(pat, path):
                    return True
            except re.error:
                pass
        return False
    return True


@serialized
def map_site(url, max_depth=1, max_breadth=20, limit=50,
             allow_external=False, select_paths=None, exclude_paths=None):
    """BFS crawl collecting URLs (no page text). Returns ordered unique list."""
    ensure_browser()
    _ensure_reconciled()
    start = urllib.parse.urlparse(url)
    base_reg = _registrable(start.netloc)
    seen = set()
    ordered = []
    frontier = [(url, 0)]
    seen.add(url.split("#")[0])
    while frontier and len(ordered) < limit:
        current, depth = frontier.pop(0)
        ordered.append(current)
        if depth >= max_depth:
            continue
        try:
            links = _page_links(current)
        except BrowserError:
            continue
        added = 0
        for link in links:
            if added >= max_breadth or len(ordered) + len(frontier) >= limit:
                break
            clean = link.split("#")[0]
            if clean in seen:
                continue
            p = urllib.parse.urlparse(clean)
            if not allow_external and _registrable(p.netloc) != base_reg:
                continue
            if not _match_paths(p.path, select_paths, exclude_paths):
                continue
            seen.add(clean)
            frontier.append((clean, depth + 1))
            added += 1
    return ordered[:limit]


@serialized
def crawl_site(url, max_depth=1, max_breadth=20, limit=50,
               allow_external=False, select_paths=None, exclude_paths=None):
    """Like map_site but also extract page text for each visited URL."""
    urls = map_site(url, max_depth=max_depth, max_breadth=max_breadth,
                    limit=limit, allow_external=allow_external,
                    select_paths=select_paths, exclude_paths=exclude_paths)
    results = []
    for u in urls:
        try:
            data = extract_url(u)
            results.append({"url": u, "raw_content": data.get("raw_content", "")})
        except BrowserError as e:
            results.append({"url": u, "raw_content": "", "error": str(e)})
    return results


if __name__ == "__main__":
    # Tiny CLI for manual testing: python3.12 browser.py search "query"
    cmd = sys.argv[1] if len(sys.argv) > 1 else "ensure"
    if cmd == "ensure":
        ensure_browser()
        print("browser up; profile at", PROFILE_DIR)
    elif cmd == "search":
        print(json.dumps(search(sys.argv[2], 5), indent=2, ensure_ascii=False))
    elif cmd == "extract":
        print(json.dumps(extract_url(sys.argv[2]), indent=2, ensure_ascii=False))
    elif cmd == "map":
        print(json.dumps(map_site(sys.argv[2]), indent=2, ensure_ascii=False))
    elif cmd == "crawl":
        print(json.dumps(crawl_site(sys.argv[2]), indent=2, ensure_ascii=False))



