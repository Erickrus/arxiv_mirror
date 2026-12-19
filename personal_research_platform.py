VERSION = "2.0"
VERSION_DATE = "2026-12-06"

import os
import sys
import glob
import json
import random
import requests
import time
import tornado.ioloop
import tornado.web
import tqdm


from bs4 import BeautifulSoup

static_dir = "static"
abs_dir = "abs"
pdf_dir = "pdf"

# ── Paper chat (opencode-backed) ──
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "chat"))
import chat_manager  # noqa: E402
import docs_registry  # noqa: E402

CHAT_UI_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chat", "ui.html")
chat_mgr = chat_manager.ChatManager()


def _load_abs_repo():
    abs_repo = os.path.join(abs_dir, "abs.json")
    if os.path.exists(abs_repo):
        with open(abs_repo, "r") as f:
            data = json.loads(f.read())
        # migrate old format: {"file": "title"} -> {"file": {"title": ..., "added": ...}}
        migrated = False
        for key, val in list(data.items()):
            if isinstance(val, str):
                data[key] = {"title": val, "added": time.strftime("%Y-%m-%d %H:%M:%S")}
                migrated = True
        if migrated:
            _save_abs_repo(data)
        return data
    return {}


def _save_abs_repo(data):
    abs_repo = os.path.join(abs_dir, "abs.json")
    with open(abs_repo, "w") as f:
        f.write(json.dumps(data, indent=2, ensure_ascii=False))


def get_title(html_file):
    data = _load_abs_repo()
    if html_file in data:
        return data[html_file]["title"]
    entry = {"title": _get_title_direct(html_file), "added": time.strftime("%Y-%m-%d %H:%M:%S")}
    data[html_file] = entry
    _save_abs_repo(data)
    return entry["title"]


def get_added_time(html_file):
    data = _load_abs_repo()
    if html_file in data:
        return data[html_file].get("added", "2000-01-01 00:00:00")
    return "2000-01-01 00:00:00"

def _get_title_direct(html_file):
    with open(html_file, 'r', encoding='utf-8') as file:
        html_content = file.read()
    soup = BeautifulSoup(html_content, 'html.parser')
    title_element = soup.find(class_="title")
    if title_element:
        return title_element.get_text(strip=True).replace("Title:"," ")
    else:
        return ""

class PDFHandler(tornado.web.RequestHandler):
    def get(self, doc_id):
        # resolve from the registry first (serves misc pdfs too), else glob pdf/
        root = os.path.dirname(os.path.abspath(__file__))
        pdf_path = None
        doc = docs_registry.get_doc(doc_id)
        if doc and doc.get("source"):
            full = os.path.join(root, doc["source"])
            if full.lower().endswith(".pdf") and os.path.exists(full):
                pdf_path = full
        if not pdf_path:
            pdf_base_path = os.path.join(pdf_dir, doc_id)
            pdf_files = list(sorted(glob.glob(f"{pdf_base_path}*.pdf")))
            if pdf_files:
                pdf_path = sorted(pdf_files)[-1]
        if not pdf_path:
            self.set_status(404)
            self.write("PDF not found.")
            return
        with open(pdf_path, "rb") as f:
            self.set_header("Content-Type", "application/pdf")
            self.write(f.read())


class DocPageHandler(tornado.web.RequestHandler):
    """Read view: renders the doc's normalized markdown (all three kinds)."""

    def get(self, doc_id):
        md_path, _img_dir = chat_manager.ensure_markdown(doc_id)
        with open(md_path, "r", encoding="utf-8", errors="ignore") as f:
            md = f.read()
        # image links are stored relative to chat/md/ as ../images/<id>/;
        # rewrite to the served /chat/images/<id>/ path for the browser
        md = md.replace(f"../images/{doc_id}/", f"/chat/images/{doc_id}/")
        doc = docs_registry.get_doc(doc_id) or {}
        title = tornado.escape.xhtml_escape(doc.get("title") or doc_id)
        source = doc.get("source", "")
        kind = doc.get("kind", "")
        src_html = ""
        if kind == "page" and source.startswith("http"):
            src_html = (f'<a class="btn" href="{tornado.escape.xhtml_escape(source)}" '
                        f'target="_blank">Open original &#8599;</a>')
        elif kind in ("arxiv", "pdf"):
            src_html = f'<a class="btn" href="/pdf/{doc_id}">PDF</a>'
        html = README_HTML
        embed = self.get_argument("embed", None) is not None
        header = "" if embed else README_HEADER
        header = header.replace("%%TITLE%%", title)
        header = header.replace("%%DOC_ID%%", tornado.escape.xhtml_escape(doc_id))
        header = header.replace("%%SRC_HTML%%", src_html)
        html = html.replace("%%HEADER%%", header)
        html = html.replace("%%TITLE%%", title)
        html = html.replace("%%DOC_ID%%", tornado.escape.xhtml_escape(doc_id))
        html = html.replace("%%MD_JSON%%", json.dumps(md))
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.finish(html)

def get_browse_version():
    browse_dir = os.path.join(static_dir, "browse")
    if os.path.isdir(browse_dir):
        versions = [d for d in os.listdir(browse_dir)
                    if not d.startswith(".") and os.path.isdir(os.path.join(browse_dir, d))]
        if versions:
            return versions[0]
    return "0.3.4"


def get_header():
    v = get_browse_version()
    return f'''
<link rel="stylesheet" type="text/css" media="screen" href="/static/browse/{v}/css/arXiv.css" />

<div class="columns is-vcentered is-hidden-mobile" id="cu-identity" style="">
    <div class="column"></div>

    <div class="column">
        <h1 align="center" style="margin:0; display:inline-block; line-height:1.5; color:#fff; font-size:1.2rem;">
            Personal Research Platform
            <a id="sort-toggle" href="#"
               style="color:#fff; margin-left:6px; text-decoration:none; font-size:0.8rem;">
               &#9660;
            </a>
        </h1>
    </div>

    <div class="column"></div>
</div>

<div id="header" class="is-hidden-mobile">
    <a aria-hidden="true" href="#"></a>
    <div class="header-breadcrumbs is-hidden-mobile">
        <a href="/"><img src="/static/browse/{v}/images/arxiv-logo-one-color-white.svg" alt="arxiv logo" style="height:40px;"></a> <span>></span> Abstracts
    </div>
    <div class="search-block level-right">
        <form class="level-item mini-search" method="GET" action="https://arxiv.org/search">
            <div class="field has-addons">
                <div class="control">
                    <input class="input is-small" type="text" name="query" placeholder="Search..." aria-label="Search term or terms">
                    <p class="help"><a href="https://info.arxiv.org/help">Help</a> | <a href="https://arxiv.org/search/advanced">Advanced Search</a></p>
                </div>
            </div>
        </form>
    </div>
</div>
'''

stats_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "visits.json")


def load_visits():
    if not os.path.exists(stats_file):
        with open(stats_file, "w") as f:
            f.write("{}")
    with open(stats_file, "r") as f:
        return json.loads(f.read())


def record_visit(paper_id):
    # legacy name kept for compatibility; visits now live in docs.json
    return docs_registry.record_visit(paper_id)


CHAT_ICON_SNIPPET = '''
<a href="/chat/{paper_id}" id="paper-chat-fab" title="Chat with this paper"
   style="position:fixed; right:22px; bottom:22px; z-index:9999;
          width:56px; height:56px; border-radius:50%; background:#b31b1b;
          color:#fff; display:flex; align-items:center; justify-content:center;
          box-shadow:0 3px 12px rgba(0,0,0,.3); text-decoration:none; font-size:26px;">
  &#128172;
</a>
<a href="/chat/{paper_id}" class="abs-button"
   style="display:inline-block; margin:8px 0; background:#b31b1b; color:#fff;
          border-radius:6px; padding:6px 12px; text-decoration:none; font-size:14px;">
  &#128172; Chat with this paper
</a>
'''


README_HEADER = '''<header>
  <a href="/" title="Index">&larr;</a>
  <span class="title">%%TITLE%%</span>
  %%SRC_HTML%%
  <a class="btn" href="/chat/%%DOC_ID%%">&#128172; Chat</a>
</header>
'''


README_HTML = '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%%TITLE%%</title>
<link rel="icon" href="/favicon.ico">
<link rel="stylesheet" href="/static/vendor/chat/default.min.css">
<style>
  :root { --fg:#1a1a1a; --bg:#fafafa; --accent:#b31b1b; --border:#e5e7eb; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
         color:var(--fg); background:var(--bg); }
  header { position:sticky; top:0; z-index:5; background:var(--accent); color:#fff;
           padding:10px 16px; display:flex; align-items:center; gap:10px; }
  header a { color:#fff; text-decoration:none; }
  header .title { font-size:15px; font-weight:600; flex:1; overflow:hidden;
                  text-overflow:ellipsis; white-space:nowrap; }
  header .btn { background:rgba(255,255,255,.15); color:#fff;
                border:1px solid rgba(255,255,255,.4); border-radius:6px;
                padding:5px 10px; font-size:13px; cursor:pointer; }
  #content { max-width:780px; margin:0 auto; padding:24px 20px 80px; line-height:1.6; }
  #content img { max-width:100%; height:auto; }
  #content pre { background:#f6f8fa; border:1px solid var(--border); padding:10px;
                 border-radius:8px; overflow-x:auto; }
  #content code { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:13px; }
  #content :not(pre) > code { background:#eef0f2; padding:1px 5px; border-radius:4px; }
  #content pre code.hljs { background:transparent; padding:0; }
  #content table { border-collapse:collapse; }
  #content td, #content th { border:1px solid var(--border); padding:6px 10px; }
  #content blockquote { border-left:4px solid var(--border); margin-left:0;
                        padding-left:12px; color:#555; }
</style>
</head>
<body>
%%HEADER%%
<div id="content"></div>
<script>window.__MD__ = %%MD_JSON%%;</script>
<script src="/static/vendor/chat/marked.min.js"></script>
<script>
  window.MathJax = { tex:{inlineMath:[['$','$'],['\\(','\\)']],
                          displayMath:[['$$','$$'],['\\[','\\]']]},
                     svg:{fontCache:'global'},
                     startup:{typeset:false} };
</script>
<script src="/static/vendor/chat/tex-mml-svg.js"></script>
<script src="/static/vendor/chat/highlight.min.js"></script>
<script>
  var el = document.getElementById('content');
  el.innerHTML = marked.parse(window.__MD__);
  if (window.hljs) {
    el.querySelectorAll('pre code').forEach(function(b){
      try { window.hljs.highlightElement(b); } catch (e) {}
    });
  }
  if (window.MathJax && MathJax.typesetPromise) { MathJax.typesetPromise([el]).catch(function(){}); }
</script>
</body>
</html>
'''


class AbsPageHandler(tornado.web.RequestHandler):
    """Serves a mirrored abstract page, recording the visit and injecting a chat
    icon at serve time. The on-disk HTML is never modified."""

    def get(self, path):
        if not path.endswith(".html"):
            # non-HTML asset under /abs/ (rare) — serve raw bytes
            full = os.path.join(abs_dir, path)
            if not os.path.isfile(full):
                self.set_status(404)
                self.finish("Not found")
                return
            with open(full, "rb") as f:
                self.finish(f.read())
            return

        paper_id = os.path.basename(path).replace(".html", "")
        full = os.path.join(abs_dir, path)
        if not os.path.isfile(full):
            self.set_status(404)
            self.finish("Not found")
            return

        with open(full, "r", encoding="utf-8") as f:
            html = f.read()
        snippet = CHAT_ICON_SNIPPET.format(paper_id=paper_id)
        # inject right after the title if present, else before </body>
        marker = '<h1 class="title'
        idx = html.find(marker)
        if idx != -1:
            end = html.find("</h1>", idx)
            if end != -1:
                insert_at = end + len("</h1>")
                html = html[:insert_at] + snippet + html[insert_at:]
            else:
                html = _inject_before_body(html, snippet)
        else:
            html = _inject_before_body(html, snippet)

        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.finish(html)


def _inject_before_body(html, snippet):
    lower = html.lower()
    pos = lower.rfind("</body>")
    if pos == -1:
        return html + snippet
    return html[:pos] + snippet + html[pos:]


class AbsHandler(tornado.web.RequestHandler):
    def get(self):
        # 1. Get current sort mode
        sort_mode = self.get_argument("sort", "name")
        if sort_mode not in {"name", "mtime"}:
            sort_mode = "name"

        # 2. Determine next sort mode (for toggle)
        next_sort = "mtime" if sort_mode == "name" else "name"

        # 3. Load + sort docs from the registry (skip legacy orphans w/o a kind)
        items = []
        for doc_id, e in docs_registry.load_docs().items():
            if not e.get("kind"):
                continue
            items.append({
                "id": doc_id,
                "kind": e.get("kind"),
                "title": e.get("title") or doc_id,
                "added": e.get("added", "2000-01-01 00:00:00"),
                "visits": len(e.get("visits", [])),
                "source": e.get("source", ""),
            })
        if sort_mode == "name":
            items.sort(key=lambda d: d["id"].lower(), reverse=True)
        else:
            items.sort(key=lambda d: d["added"], reverse=True)

        # 4. Inject toggle script
        toggle_js = f'''
        <script>
        document.addEventListener("DOMContentLoaded", function() {{
            const toggle = document.getElementById("sort-toggle");
            toggle.addEventListener("click", function(e) {{
                e.preventDefault();
                const url = new URL(window.location);
                url.searchParams.set("sort", "{next_sort}");
                window.location = url;
            }});
        }});
        </script>
        '''

        # 5. Render
        counts = {d["id"]: d["visits"] for d in items}
        max_count = max(counts.values()) if counts else 1
        existing_chats = {c["paper_id"] for c in chat_manager.list_chats()}

        def heat_indicator(count):
            if count == 0:
                return '<span style="display:inline-block; width:1.2em; text-align:center;"> </span>'
            level = count / max_count
            if level <= 0.25:
                color = "#4dabf7"
            elif level <= 0.5:
                color = "#ffd43b"
            elif level <= 0.75:
                color = "#ff922b"
            else:
                color = "#f03e3e"
            bars = "▏▎▍▌▋▊▉█"
            idx = min(int(level * (len(bars) - 1)), len(bars) - 1)
            return f'<span style="display:inline-block; width:1.2em; text-align:center; color:{color};">{bars[idx]}</span>'

        def read_link(d):
            if d["kind"] == "arxiv":
                return f"/abs/{d['id']}.html"
            if d["kind"] == "pdf":
                return f"/pdf/{d['id']}"
            return f"/doc/{d['id']}"

        def source_link(d):
            s = d["source"]
            if d["kind"] == "page" and s.startswith("http"):
                return (f' <a href="{tornado.escape.xhtml_escape(s)}" target="_blank" '
                        f'style="text-decoration:none;" title="open original">&#8599;</a>')
            if d["kind"] == "pdf":
                return (f' <a href="/pdf/{d["id"]}" style="text-decoration:none;" '
                        f'title="open PDF">&#128196;</a>')
            return ""

        row_css = '''
        <style>
          #paper-list li { position:relative; padding:1px 0; }
          #paper-list a.row-chat { opacity:0; transition:opacity .12s;
            text-decoration:none; margin-left:6px; }
          #paper-list li:hover a.row-chat { opacity:1; }
          #paper-list a.row-chat.has-chat { opacity:1; }
          #paper-list a.row-chat:hover { transform:scale(1.15); display:inline-block; }
          #paper-list span.kind { color:#888; font-size:11px; margin-left:6px;
            text-transform:uppercase; letter-spacing:.03em; }
        </style>
        '''
        self.write(f"<html><head>{row_css}</head><body>{get_header()}")
        self.write("<ul id='paper-list' style='list-style:none; padding-left:20px; margin-top:20px; font-family:monospace;'>")
        for d in items:
            doc_id = d["id"]
            title = tornado.escape.xhtml_escape(d["title"])
            indicator = heat_indicator(d["visits"])
            chat_link = (f'<a class="row-chat{" has-chat" if doc_id in existing_chats else ""}" href="/chat/{doc_id}" '
                         f'title="Chat with this document">&#128172;</a>')
            kind_badge = f'<span class="kind">[{d["kind"]}]</span>'
            self.write(f'<li>{chat_link}{indicator} <a href="{read_link(d)}">{doc_id}</a> '
                       f'{title}{kind_badge}{source_link(d)}</li>')
        self.write("</ul>")
        self.write(toggle_js)
        self.write("</body></html>")


class SilentHandler(tornado.web.RequestHandler):
    def get(self, *args):
        self.finish()


# ── Chat handlers ──

class ChatPageHandler(tornado.web.RequestHandler):
    def get(self, paper_id):
        docs_registry.record_visit(paper_id)
        with open(CHAT_UI_PATH, "r", encoding="utf-8") as f:
            html = f.read()
        doc = docs_registry.get_doc(paper_id) or {}
        title = doc.get("title", "")
        if not title:
            abs_file = os.path.join(abs_dir, f"{paper_id}.html")
            if os.path.exists(abs_file):
                try:
                    title = get_title(abs_file)
                except Exception:
                    title = ""
        kind = doc.get("kind", "")
        # left pane: rendered markdown (embed, no header) for pages, PDF for pdf/arxiv
        source_url = f"/doc/{paper_id}?embed=1" if kind == "page" else f"/pdf/{paper_id}"
        # back link: abstract for arxiv, PDF for pdf, read view otherwise
        if kind == "arxiv":
            back_url = f"/abs/{paper_id}.html"
        elif kind == "pdf":
            back_url = f"/pdf/{paper_id}"
        else:
            back_url = f"/doc/{paper_id}"
        html = html.replace("__PAPER_TITLE__", tornado.escape.xhtml_escape(title))
        html = html.replace("__PAPER_ID__", paper_id)
        html = html.replace("__SOURCE_URL__", source_url)
        html = html.replace("__BACK_URL__", back_url)
        # cache-bust the chat JS/CSS so edits are always picked up by the browser
        ver = "0"
        try:
            vdir = os.path.join(static_dir, "vendor", "chat")
            ver = str(int(max(os.path.getmtime(os.path.join(vdir, f))
                              for f in ("app.js", "tts.js"))))
        except Exception:
            pass
        html = html.replace("__ASSET_VER__", ver)
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.set_header("Cache-Control", "no-cache")
        self.finish(html)


class TTSHandler(tornado.web.RequestHandler):
    """Thin pass-through to Google translate_tts so the browser loads the MP3 from
    our own origin (avoids consent redirects / cross-origin issues). Uses the Google
    engine only; adds no TTS dependency. One chunk per request."""

    async def get(self):
        q = self.get_argument("q", "")
        tl = self.get_argument("tl", "en")
        if not q:
            self.set_status(400)
            self.finish("missing q")
            return
        url = ("https://translate.google.com/translate_tts?ie=UTF-8"
               f"&tl={tornado.escape.url_escape(tl)}&client=tw-ob"
               f"&q={tornado.escape.url_escape(q)}")
        try:
            import urllib.request as _u
            req = _u.Request(url, headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://translate.google.com/",
            })
            # run the blocking fetch off the event loop
            data = await tornado.ioloop.IOLoop.current().run_in_executor(
                None, lambda: _u.urlopen(req, timeout=20).read())
        except Exception as e:
            self.set_status(502)
            self.finish(f"tts fetch failed: {e}")
            return
        self.set_header("Content-Type", "audio/mpeg")
        self.set_header("Cache-Control", "public, max-age=86400")
        self.finish(data)


class ChatHistoryHandler(tornado.web.RequestHandler):
    def get(self, paper_id):
        chat = chat_mgr.get_loaded(paper_id)
        self.set_header("Content-Type", "application/json")
        self.finish(json.dumps({"paper_id": paper_id, "messages": chat.messages}))

    def delete(self, paper_id):
        index = int(self.get_argument("i", "-1"))
        chat = chat_mgr.get_loaded(paper_id)
        ok = chat.delete_message(index)
        self.set_status(200 if ok else 404)
        self.finish(json.dumps({"ok": ok}))


def _strip_local_paths(text):
    root = os.path.dirname(os.path.abspath(__file__))
    for p in (root + "/", root.lstrip("/") + "/", root, root.lstrip("/")):
        text = text.replace(p, "")
    return text


def _markdown_export(paper_id, title, messages):
    lines = [f"# {title or paper_id}", "",
             f"**Paper ID:** `{paper_id}`", ""]
    for m in messages:
        role = m.get("role", "user")
        text = (m.get("text") or "").strip()
        lines.append("## User" if role == "user" else "## Assistant")
        lines.append("")
        thought = (m.get("thought") or "").strip()
        if thought:
            lines.append("<details><summary>Thinking</summary>")
            lines.append("")
            lines.append(thought)
            lines.append("")
            lines.append("</details>")
            lines.append("")
        tools = m.get("tools") or []
        if tools:
            lines.append("<details><summary>Tools</summary>")
            lines.append("")
            for t in tools:
                name = t.get("title") or t.get("kind") or "tool"
                status = t.get("status") or ""
                lines.append(f"- **{name}** ({status})")
            lines.append("")
            lines.append("</details>")
            lines.append("")
        if text:
            lines.append(text)
            lines.append("")
    return _strip_local_paths("\n".join(lines).rstrip() + "\n")


class ChatExportHandler(tornado.web.RequestHandler):
    def get(self, paper_id):
        chat = chat_mgr.get_loaded(paper_id)
        title = ""
        abs_file = os.path.join(abs_dir, f"{paper_id}.html")
        if os.path.exists(abs_file):
            try:
                title = get_title(abs_file)
            except Exception:
                title = ""
        md = _markdown_export(paper_id, title, chat.messages)
        self.set_header("Content-Type", "text/markdown; charset=utf-8")
        self.set_header("Content-Disposition",
                        f'attachment; filename="{paper_id}-chat.md"')
        self.finish(md)


class ChatSessionHandler(tornado.web.RequestHandler):
    def delete(self, paper_id):
        chat_mgr.clear_session(paper_id)
        self.finish(json.dumps({"ok": True}))


class ChatMessageHandler(tornado.web.RequestHandler):
    """Fire-and-forget: runs one prompt turn on a background thread. Output is
    delivered to the browser over the SSE /stream endpoint."""

    def post(self, paper_id):
        body = json.loads(self.request.body or b"{}")
        text = (body.get("text") or "").strip()
        if not text:
            self.set_status(400)
            self.finish(json.dumps({"error": "empty"}))
            return
        import threading
        threading.Thread(target=chat_mgr.send, args=(paper_id, text), daemon=True).start()
        self.finish(json.dumps({"ok": True}))


class ChatStreamHandler(tornado.web.RequestHandler):
    """Server-sent events: subscribes to a paper's live agent output."""

    async def get(self, paper_id):
        import queue as _queue
        self.set_header("Content-Type", "text/event-stream")
        self.set_header("Cache-Control", "no-cache")
        self.set_header("Connection", "keep-alive")
        chat = chat_mgr.get_loaded(paper_id)
        q: "_queue.Queue" = _queue.Queue()
        chat.subscribe(q)
        self._q = q
        self._chat = chat
        self._closed = False
        try:
            while not self._closed:
                try:
                    ev = q.get(timeout=0.5)
                except _queue.Empty:
                    try:
                        self.write(": ping\n\n")
                        await self.flush()
                    except Exception:
                        break
                    continue
                self.write("data: " + json.dumps(ev) + "\n\n")
                await self.flush()
                if ev.get("type") == "done":
                    break
        except Exception:
            pass
        finally:
            chat.unsubscribe(q)

    def on_connection_close(self):
        self._closed = True
        try:
            self._chat.unsubscribe(self._q)
        except Exception:
            pass


class ChatIndexHandler(tornado.web.RequestHandler):
    def get(self):
        chats = chat_manager.list_chats()
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.write("<html><head><meta charset='utf-8'><title>Chats</title>"
                   "<style>body{font-family:-apple-system,sans-serif;max-width:720px;"
                   "margin:40px auto;padding:0 16px;color:#1a1a1a;}"
                   "a{color:#b31b1b;}.t{font-weight:600;text-decoration:none;}"
                   "li{margin:16px 0;}.sub{color:#888;font-size:13px;}</style></head><body>")
        self.write("<h2>&#128172; Paper chats</h2>")
        if not chats:
            self.write("<p>No chats yet. Open a paper and start chatting.</p>")
        else:
            self.write("<ul style='list-style:none;padding:0;'>")
            for c in chats:
                pid = c["paper_id"]
                doc = docs_registry.get_doc(pid) or {}
                title = doc.get("title", "")
                if not title:
                    abs_file = os.path.join(abs_dir, f"{pid}.html")
                    if os.path.exists(abs_file):
                        try:
                            title = get_title(abs_file)
                        except Exception:
                            title = ""
                title = tornado.escape.xhtml_escape(title or pid)
                kind = doc.get("kind", "")
                src_href = f"/abs/{pid}.html" if kind == "arxiv" else f"/doc/{pid}"
                last = time.strftime("%Y-%m-%d %H:%M", time.localtime(c.get("mtime", 0)))
                self.write(f"<li>&#128172; <a class='t' href='/chat/{pid}'>{title}</a>"
                           f"<div class='sub'>{pid} &middot; {c['count']} messages &middot; "
                           f"last chat {last} &middot; "
                           f"<a href='{src_href}'>open</a></div></li>")
            self.write("</ul>")
        self.write("</body></html>")


def make_app():
    return tornado.web.Application([
        (r'/(favicon.ico)', tornado.web.StaticFileHandler, {"path": ""}),
        (r"/\.well-known/.*", SilentHandler),
        (r"/static/(.*)", tornado.web.StaticFileHandler, {"path": static_dir}),
        (r"/chat/images/(.*)", tornado.web.StaticFileHandler,
         {"path": os.path.join(os.path.dirname(os.path.abspath(__file__)), "chat", "images")}),
        (r"/", AbsHandler),
        (r"/abs/", AbsHandler),
        (r"/tts", TTSHandler),
        (r"/chat", ChatIndexHandler),
        (r"/chat/", ChatIndexHandler),
        (r"/chat/([^/]+)/message", ChatMessageHandler),
        (r"/chat/([^/]+)/stream", ChatStreamHandler),
        (r"/chat/([^/]+)/history", ChatHistoryHandler),
        (r"/chat/([^/]+)/export", ChatExportHandler),
        (r"/chat/([^/]+)/session", ChatSessionHandler),
        (r"/chat/([^/]+)", ChatPageHandler),
        (r"/abs/(.*)", AbsPageHandler),
        (r"/doc/([^/]+)", DocPageHandler),
        (r"/pdf/([^/]+)", PDFHandler),
    ])

def download(abs_url, abs_filename):
    x = requests.get(abs_url)
    with open(abs_filename, "w") as f:
        f.write(x.text)

def sync_abs():
    from concurrent.futures import ThreadPoolExecutor, as_completed

    filenames = list(sorted(glob.glob(os.path.join(pdf_dir, "*.pdf"))))
    tasks = []
    pdf_ids = set()
    for filename in filenames:
        filename = os.path.basename(filename)
        arxiv_id = filename[:-4]
        v = arxiv_id.find("v")
        if v >= 0:
            arxiv_id = arxiv_id[:v]
        pdf_ids.add(arxiv_id)
        abs_url = f"https://arxiv.org/abs/{arxiv_id}"
        abs_filename = os.path.join(abs_dir, f"{arxiv_id}.html")
        if not os.path.exists(abs_filename):
            tasks.append((abs_url, abs_filename))

    def _download_one(item):
        url, path = item
        download(url, path)
        time.sleep(random.randint(1, 3))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_download_one, t) for t in tasks]
        for _ in tqdm.tqdm(as_completed(futures), total=len(futures)):
            pass

    for html_file in glob.glob(os.path.join(abs_dir, "*.html")):
        paper_id = os.path.basename(html_file).replace(".html", "")
        if paper_id not in pdf_ids:
            os.remove(html_file)
            print(f"Removed orphaned abstract: {paper_id}")

def download_binary(url, filename):
    if os.path.exists(filename):
        return
    try:
        print(url, '=>', filename)
        response = requests.get(url, stream=True)
        response.raise_for_status()
        with open(filename, 'wb') as file:
            for chunk in response.iter_content(chunk_size=8192):  # Use chunks to avoid loading large files into memory
                file.write(chunk)
    except requests.exceptions.RequestException as e:
        print(f"Error downloading file: {e}")

def discover_static_resources(sample_url="https://arxiv.org/abs/2301.00001"):
    import re
    response = requests.get(sample_url)
    response.raise_for_status()
    html = response.text
    paths = set()
    for match in re.findall(r'(?:href|src)=["\'](/static/[^"\'?]+)', html):
        paths.add(match.lstrip("/"))
    return sorted(paths)


def discover_css_resources(css_files):
    import re
    extra = set()
    for css_path in css_files:
        if not os.path.exists(css_path):
            continue
        with open(css_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        css_dir = os.path.dirname(css_path)
        for match in re.findall(r'url\(["\']?([^"\')?#]+)', content):
            if match.startswith("http") or match.startswith("data:"):
                continue
            resolved = os.path.normpath(os.path.join(css_dir, match))
            if resolved.startswith("static/"):
                extra.add(resolved)
    return sorted(extra)


def install():
    os.makedirs("abs", exist_ok=True)
    os.makedirs("pdf", exist_ok=True)

    print("Discovering static resources from arxiv.org...")
    resources = discover_static_resources()
    print(f"Found {len(resources)} resources from HTML")

    favicon_path = None
    for res in resources:
        local_path = res
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        url = f"https://arxiv.org/{res}"
        download_binary(url, local_path)
        if "favicon-16x16.png" in res:
            favicon_path = local_path

    if favicon_path:
        download_binary(f"https://arxiv.org/{favicon_path}", "favicon.ico")

    css_files = glob.glob("static/**/*.css", recursive=True)
    css_resources = discover_css_resources(css_files)
    if css_resources:
        print(f"Found {len(css_resources)} resources from CSS (fonts, images)")
        for res in css_resources:
            os.makedirs(os.path.dirname(res), exist_ok=True)
            download_binary(f"https://arxiv.org/{res}", res)

    header_html = get_header()
    import re
    for match in re.findall(r'(?:href|src)="(/static/[^"?]+)', header_html):
        path = match.lstrip("/")
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            download_binary(f"https://arxiv.org/{path}", path)


def is_online():
    try:
        requests.head("https://arxiv.org", timeout=5)
        return True
    except Exception:
        return False


if __name__ == "__main__":
    print(f"Personal Research Platform v{VERSION} ({VERSION_DATE})")
    if is_online():
        install()
        sync_abs()
    else:
        print("Cannot reach arxiv.org, running in offline mode.")
    docs_registry.ensure_initialized()
    app = make_app()
    app.listen(9000)
    print("Personal Research Platform is running: http://localhost:9000")
    try:
        tornado.ioloop.IOLoop.current().start()
    except KeyboardInterrupt:
        pass
    finally:
        print("Shutting down paper-chat processes...")
        chat_mgr.stop_all()

