"""Pseudo-Tavily MCP server (stdio).

Exposes Tavily-compatible tools — ``tavily-search``, ``tavily-extract``,
``tavily-map``, ``tavily-crawl`` — but fulfils them by driving a real, headed
Chrome through ``agent-browser`` instead of calling Tavily's cloud. Responses
match Tavily's JSON shape so this is a drop-in replacement for callers that
only need the standard fields.

No LLM is used: results and page text come purely from DOM extraction, so
``include_answer`` is always null and ``instructions`` (crawl) is ignored.

Also exposes ``webfetch`` — load one URL in the same headed Chrome and return
its rendered text (or HTML), pausing for the user if a robot/captcha check
appears.

Run:
    python3.12 mcp/pseudo_tavily/server.py
"""

import time
import uuid
from typing import List, Optional, Union

from mcp.server.fastmcp import FastMCP

try:
    from . import browser  # when imported as a package
except ImportError:  # when run as a script
    import browser  # type: ignore

mcp = FastMCP("pseudo-tavily")


def _request_id() -> str:
    return str(uuid.uuid4())


def _score(i: int) -> float:
    return max(round(1.0 - i * 0.05, 3), 0.0)


def _apply_domain_filters(results, include_domains, exclude_domains):
    if not include_domains and not exclude_domains:
        return results
    out = []
    for r in results:
        url = r.get("url", "")
        if include_domains and not any(d.lower() in url.lower() for d in include_domains):
            continue
        if exclude_domains and any(d.lower() in url.lower() for d in exclude_domains):
            continue
        out.append(r)
    return out


@mcp.tool(
    name="tavily-search",
    description=(
        "Real-time web search via a headed Chrome/Google session. Returns "
        "Tavily-shaped results. IMPORTANT: each result's `url` is a navigable "
        "Google link (an opaque /goto?url= token), NOT the destination — Google "
        "hides the real URL. Do not parse or guess it. To get the real page and "
        "its real URL, pass that `url` to `webfetch`, which navigates it (like a "
        "human clicking the link) and returns the actual landing URL to cite. "
        "`display_url` is the visible breadcrumb, a hint for choosing results "
        "only. NOTE: include_answer is always null (no LLM); score is a "
        "rank-based heuristic. CONCURRENCY: a single shared Chrome serves all "
        "tools, so this request may be QUEUED behind another in-flight tool "
        "call and only runs once the browser is free (up to a 240s wait)."
    ),
)
def tavily_search(
    query: str,
    search_depth: str = "basic",
    topic: str = "general",
    max_results: int = 10,
    time_range: Optional[str] = None,
    include_domains: Optional[List[str]] = None,
    exclude_domains: Optional[List[str]] = None,
    include_answer: Union[bool, str] = False,
    include_raw_content: Union[bool, str] = False,
    include_images: bool = False,
    language: Optional[str] = None,
    country: Optional[str] = None,
) -> dict:
    t0 = time.time()
    raw = browser.search(
        query,
        max_results=max_results,
        lang=language,
        time_range=time_range,
        topic=topic,
    )
    raw = _apply_domain_filters(raw, include_domains, exclude_domains)[: max(max_results, 0) or None]

    results = []
    for i, r in enumerate(raw):
        entry = {
            "title": r.get("title", ""),
            # url is the NAVIGABLE Google result link (an opaque /goto?url=token).
            # The real destination is NOT in it and must not be parsed/guessed —
            # pass this url to webfetch, which navigates it and returns the real
            # landing url to cite. ``display_url`` is Google's visible breadcrumb,
            # a human-readable hint for choosing results (not a usable URL).
            "url": r.get("url", ""),
            "display_url": r.get("cite", ""),
            "content": r.get("content", ""),
            "score": _score(i),
            "raw_content": None,
        }
        if include_raw_content:
            try:
                entry["raw_content"] = browser.extract_url(entry["url"]).get("raw_content", "")
            except browser.BrowserError:
                entry["raw_content"] = None
        results.append(entry)

    return {
        "query": query,
        "answer": None,  # no LLM
        "images": [],
        "results": results,
        "response_time": round(time.time() - t0, 3),
        "request_id": _request_id(),
    }


@mcp.tool(
    name="tavily-extract",
    description=(
        "Extract page content from one or more URLs using headed Chrome DOM "
        "reading (no LLM). Returns Tavily-shaped extract results. CONCURRENCY: "
        "a single shared Chrome serves all tools, so this request may be QUEUED "
        "behind another in-flight tool call and only runs once the browser is "
        "free (up to a 240s wait)."
    ),
)
def tavily_extract(
    urls: Union[str, List[str]],
    extract_depth: str = "basic",
    include_images: bool = False,
    format: str = "text",
) -> dict:
    t0 = time.time()
    url_list = [urls] if isinstance(urls, str) else list(urls)
    results, failed = [], []
    for u in url_list:
        try:
            data = browser.extract_url(u)
            results.append(
                {
                    "url": u,
                    "raw_content": data.get("raw_content", ""),
                    "images": [],
                }
            )
        except browser.BrowserError as e:
            failed.append({"url": u, "error": str(e)})
    return {
        "results": results,
        "failed_results": failed,
        "response_time": round(time.time() - t0, 3),
        "request_id": _request_id(),
    }


@mcp.tool(
    name="tavily-map",
    description=(
        "Map a website: BFS crawl collecting same-domain URLs (no page text, "
        "no LLM). Returns Tavily-shaped map results. CONCURRENCY: a single "
        "shared Chrome serves all tools, so this request may be QUEUED behind "
        "another in-flight tool call and only runs once the browser is free "
        "(up to a 240s wait)."
    ),
)
def tavily_map(
    url: str,
    max_depth: int = 1,
    max_breadth: int = 20,
    limit: int = 50,
    select_paths: Optional[List[str]] = None,
    exclude_paths: Optional[List[str]] = None,
    allow_external: bool = False,
) -> dict:
    t0 = time.time()
    urls = browser.map_site(
        url,
        max_depth=max_depth,
        max_breadth=max_breadth,
        limit=limit,
        allow_external=allow_external,
        select_paths=select_paths,
        exclude_paths=exclude_paths,
    )
    return {
        "base_url": url,
        "results": urls,
        "response_time": round(time.time() - t0, 3),
        "request_id": _request_id(),
    }


@mcp.tool(
    name="tavily-crawl",
    description=(
        "Crawl a website: BFS same-domain pages and extract each page's text "
        "via headed Chrome DOM reading. 'instructions' is accepted but ignored "
        "(no LLM). Returns Tavily-shaped crawl results. CONCURRENCY: a single "
        "shared Chrome serves all tools, so this request may be QUEUED behind "
        "another in-flight tool call and only runs once the browser is free "
        "(up to a 240s wait); a crawl itself holds the browser for its whole "
        "multi-page run."
    ),
)
def tavily_crawl(
    url: str,
    max_depth: int = 1,
    max_breadth: int = 20,
    limit: int = 50,
    instructions: Optional[str] = None,
    select_paths: Optional[List[str]] = None,
    exclude_paths: Optional[List[str]] = None,
    extract_depth: str = "basic",
    allow_external: bool = False,
) -> dict:
    t0 = time.time()
    results = browser.crawl_site(
        url,
        max_depth=max_depth,
        max_breadth=max_breadth,
        limit=limit,
        allow_external=allow_external,
        select_paths=select_paths,
        exclude_paths=exclude_paths,
    )
    return {
        "base_url": url,
        "results": results,
        "response_time": round(time.time() - t0, 3),
        "request_id": _request_id(),
    }


@mcp.tool(
    name="webfetch",
    description=(
        "Fetch a single URL by opening it in a NEW tab in the SAME real, headed "
        "Chrome session used by the tavily-* tools (shared profile, with proxy "
        "auto-detection at 127.0.0.1:7890) — like a human clicking a link. "
        "Accepts either a direct URL or a tavily-search result `url` (the opaque "
        "/goto? link); it navigates and lands on the real page. The result's "
        "`url` is the REAL landing URL (what to cite), `requested_url` is what "
        "was asked for, and `redirected` is true when they differ (e.g. a dead "
        "link bounced to a homepage). Returns the rendered page as readable text "
        "(default) or <body> HTML. If the page is an error/404 or clearly off "
        "the requested topic, that shows in the returned title/content/redirected "
        "— pick another source rather than citing it. If a robot/captcha check "
        "appears, it stops (status='challenge') and leaves the tab open for you "
        "to solve by hand, then retry the same URL. "
        "PDF URLs (including arxiv /abs/ or /pdf/ links) are downloaded over "
        "HTTP instead of opened in the browser and saved to the project's pdf/ "
        "mirror (an already-mirrored paper is reused). webfetch does NOT "
        "extract PDF text itself — the project's own pipeline (pdf_to_md) "
        "handles that; the result gives kind='pdf', saved_path, and from_cache "
        "so the system can process the file. content is empty for PDFs. "
        "No LLM involved. CONCURRENCY: a single shared Chrome serves all tools, "
        "so this request may be QUEUED behind another in-flight tool call and "
        "only runs once the browser is free (up to a 240s wait)."
    ),
)
def webfetch(
    url: str,
    format: str = "text",
    max_chars: int = 200000,
    timeout_ms: int = 90000,
) -> dict:
    t0 = time.time()
    fmt = "html" if format == "html" else "text"
    try:
        data = browser.fetch_page(
            url,
            fmt=fmt,
            max_chars=max_chars if max_chars and max_chars > 0 else 0,
            timeout=max(timeout_ms, 1000) / 1000.0,
        )
    except browser.ChallengeError as e:
        return {
            "url": url,
            "status": "challenge",
            "message": str(e),
            "content": "",
            "response_time": round(time.time() - t0, 3),
            "request_id": _request_id(),
        }
    data["status"] = "ok"
    data["response_time"] = round(time.time() - t0, 3)
    data["request_id"] = _request_id()
    return data


@mcp.tool(
    name="check-status",
    description=(
        "Report the shared headed-Chrome session's current tab situation "
        "WITHOUT changing anything: whether the session is running, how many "
        "tabs are open, which one is the canonical working tab and its URL, and "
        "any extra tabs. Pass reconcile=true to also COLLAPSE the session back "
        "to a single canonical tab — it closes leftover blank/Google tabs from "
        "a prior run (never tabs you opened yourself) and persists the chosen "
        "tab to disk so a server restart re-adopts it instead of starting "
        "blind. Reconcile also runs automatically on the first search/fetch "
        "after startup; this tool just lets you trigger or inspect it on demand."
    ),
)
def check_status(reconcile: bool = False) -> dict:
    t0 = time.time()
    info = browser.soft_restart() if reconcile else browser.check_status()
    info["reconciled"] = bool(reconcile)
    info["response_time"] = round(time.time() - t0, 3)
    info["request_id"] = _request_id()
    return info


if __name__ == "__main__":
    mcp.run()
