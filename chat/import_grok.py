#!/usr/bin/env python3
"""
import_grok.py — convert a saved grok.com conversation page into this project's
per-paper chat history (chat/sessions/<paper_id>.json).

Usage:
    python3.12 chat/import_grok.py 2503.14476.html
    python3.12 chat/import_grok.py "grok/*.html"          # batch import
    python3.12 chat/import_grok.py foo.html --id 2503.14476

The paper id is taken from the file name (strip `.html`), so name your saved
file after the paper it discusses and the resulting session will key to it.

On grok.com: scroll the whole conversation to the bottom first (messages load
lazily), then File > Save Page As... (Webpage, HTML only is fine).
"""

import argparse
import glob
import html
import json
import os
import re
import sys

from bs4 import BeautifulSoup, NavigableString, Tag

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SESSIONS_DIR = os.path.join(ROOT_DIR, "chat", "sessions")


# ── helpers ──────────────────────────────────────────────────────────────

def _classes(el: Tag) -> list:
    return list(el.get("class") or [])


def katex_tex(el: Tag) -> str | None:
    """Recover the original LaTeX from a KaTeX <annotation> (MathML), if any."""
    ann = el.find("annotation")
    if ann:
        tex = ann.get_text()
        if tex:
            return tex
    return None


def extract_code(el: Tag) -> str:
    """Code block text: one <span class="block..."> per source line."""
    code = el.find("code")
    if code is None:
        return el.get_text()
    lines = code.find_all("span", class_="block", recursive=False)
    if not lines:
        return code.get_text()
    return "\n".join(ln.get_text() for ln in lines)


# ── inline serializer ────────────────────────────────────────────────────

def render_inline(el, table: bool = False) -> str:
    if isinstance(el, NavigableString):
        return str(el)

    cls = _classes(el)
    ds = el.get("data-streamdown")

    if el.name == "span" and "katex-display" in cls:
        tex = katex_tex(el)
        return "$$\n" + (tex or el.get_text()) + "\n$$"
    if el.name == "span" and "katex" in cls:
        tex = katex_tex(el)
        if tex is not None:
            return "$" + tex + "$"
        return el.get_text()
    if ds == "inline-code" or (el.name == "code" and "katex" not in cls):
        return "`" + el.get_text() + "`"
    if ds == "strong" or el.name in ("strong", "b"):
        return "**" + render_children(el, table=table) + "**"
    if el.name in ("em", "i"):
        return "*" + render_children(el, table=table) + "*"
    if el.name == "a":
        href = el.get("href") or ""
        text = render_children(el, table=table).strip()
        if href and not href.startswith("#"):
            return f"[{text}]({href})"
        return text
    if el.name == "br":
        return "<br>" if table else "\n"
    if ds == "horizontal-rule":
        return "\n\n---\n\n"
    if ds == "unordered-list" or el.name == "ul":
        items = [render_inline(li, table=table).strip() for li in el.find_all("li", recursive=False)]
        sep = "<br>" if table else "\n"
        return sep.join("- " + it for it in items)
    if ds == "ordered-list" or el.name == "ol":
        start = int(el.get("start", "1"))
        items = [render_inline(li, table=table).strip() for li in el.find_all("li", recursive=False)]
        sep = "<br>" if table else "\n"
        return sep.join(f"{i}. " + it for i, it in enumerate(items, start))
    return render_children(el, table=table)


def render_children(el, table: bool = False) -> str:
    return "".join(render_inline(c, table=table) for c in el.children)


# ── block serializer ─────────────────────────────────────────────────────

def render_block(el) -> str:
    if isinstance(el, NavigableString):
        txt = str(el)
        return txt if txt.strip() else ""

    ds = el.get("data-streamdown")
    cls = _classes(el)
    name = el.name

    if ds and ds.startswith("heading-"):
        level = int(ds.rsplit("-", 1)[1])
        return "#" * level + " " + render_inline(el).strip() + "\n\n"
    if ds == "unordered-list":
        items = [render_inline(li).strip() for li in el.find_all("li", recursive=False)]
        return "".join("- " + it + "\n" for it in items) + "\n"
    if ds == "ordered-list":
        start = int(el.get("start", "1"))
        items = [render_inline(li).strip() for li in el.find_all("li", recursive=False)]
        return "".join(f"{i}. " + it + "\n" for i, it in enumerate(items, start)) + "\n"
    if ds == "code-block":
        lang = el.get("data-language") or ""
        return f"```{lang}\n{extract_code(el)}\n```\n\n"
    if ds in ("table-wrapper", "table"):
        return render_table(el) + "\n\n"
    if ds == "horizontal-rule":
        return "---\n\n"
    if name == "span" and "katex-display" in cls:
        tex = katex_tex(el)
        return "$$\n" + (tex or el.get_text()) + "\n$$\n\n"
    if name == "p":
        return render_inline(el).strip() + "\n\n"
    # any other block-level element: treat its inline content as a paragraph
    return render_inline(el).strip() + "\n\n"


def render_table(el: Tag) -> str:
    table = el if el.name == "table" else el.find("table")
    if table is None:
        return el.get_text()
    rows = []
    for tr in table.find_all("tr"):
        cells = []
        for cell in tr.find_all(["th", "td"]):
            txt = render_inline(cell, table=True).strip().replace("|", "\\|")
            txt = txt.replace("\n", "<br>")
            cells.append(txt)
        rows.append(cells)
    if not rows:
        return ""
    out = []
    header = rows[0]
    ncols = max(len(r) for r in rows)
    header += [""] * (ncols - len(header))
    out.append("| " + " | ".join(header) + " |")
    out.append("| " + " | ".join(["---"] * ncols) + " |")
    for r in rows[1:]:
        r += [""] * (ncols - len(r))
        out.append("| " + " | ".join(r) + " |")
    return "\n".join(out)


# ── message extraction ───────────────────────────────────────────────────

def is_user_root(d: Tag) -> bool:
    return "group/user" in _classes(d)


def is_assistant_root(d: Tag) -> bool:
    return d.has_attr("data-quotable-message")


def extract_messages(page_html: str) -> list[dict]:
    soup = BeautifulSoup(page_html, "html.parser")
    messages: list[dict] = []
    for d in soup.find_all("div"):
        if is_user_root(d):
            bubble = d.find("div", class_=re.compile("rounded-chat"))
            text = bubble.get_text() if bubble is not None else d.get_text()
            messages.append({"role": "user", "text": html.unescape(text).strip()})
        elif is_assistant_root(d):
            content = d.find("div", class_=re.compile("wrap-break-word"))
            if content is None:
                messages.append({"role": "assistant", "text": "", "thought": "", "tools": []})
                continue
            block_container = content.find("div", recursive=False)
            blocks = list(block_container.children) if block_container is not None else list(content.children)
            md = html.unescape("".join(render_block(b) for b in blocks)).strip()
            messages.append({"role": "assistant", "text": md, "thought": "", "tools": []})
    return messages


# ── main ─────────────────────────────────────────────────────────────────

def import_file(path: str, paper_id: str, force: bool = False, append: bool = False) -> int:
    if not os.path.isfile(path):
        print(f"skip (not found): {path}")
        return 1
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        html = f.read()
    messages = extract_messages(html)
    n_user = sum(1 for m in messages if m["role"] == "user")
    n_asst = sum(1 for m in messages if m["role"] == "assistant")
    if not messages:
        print(f"skip (no messages parsed): {path}")
        return 1

    os.makedirs(SESSIONS_DIR, exist_ok=True)
    out_path = os.path.join(SESSIONS_DIR, f"{paper_id}.json")

    existing = None
    if os.path.exists(out_path):
        if append:
            try:
                with open(out_path, "r", encoding="utf-8") as f:
                    existing = json.load(f)
                existing.setdefault("messages", [])
            except Exception:
                existing = None
        elif not force:
            print(f"skip (already exists, use --force to overwrite or --append to append): {out_path}")
            return 1

    if existing is not None:
        merged = existing.get("messages", []) + messages
        data = {"sessionId": existing.get("sessionId"), "messages": merged}
        action = f"appended to"
    else:
        data = {"sessionId": None, "messages": messages}
        action = "imported"

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"{action} {path} -> {out_path}  ({n_user} user / {n_asst} assistant turns)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Import a saved grok.com conversation into the chat history.")
    ap.add_argument("files", nargs="+", help="saved .html file(s) or glob pattern(s)")
    ap.add_argument("--id", dest="paper_id", help="paper id override (default: file name without .html)")
    ap.add_argument("--force", action="store_true", help="overwrite an existing session file")
    ap.add_argument("--append", action="store_true", help="append messages to an existing session file")
    args = ap.parse_args(argv)

    paths = []
    for pat in args.files:
        matches = glob.glob(os.path.expanduser(pat))
        paths.extend(matches or [pat])

    errors = 0
    for p in paths:
        pid = args.paper_id or os.path.splitext(os.path.basename(p))[0]
        errors += import_file(p, pid, force=args.force, append=args.append)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
