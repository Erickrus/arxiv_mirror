#!/usr/bin/env python3
"""
fetch_arxiv.py — download a referenced arXiv paper's PDF for the chat agent.

When a question needs a paper the current one cites, the agent can fetch that
paper's PDF here, then run pdf_to_md.py on it to read the text/figures.

Downloads into chat/refs/<arxiv_id>.pdf by default (kept separate from the
mirror's own pdf/ collection). Accepts a bare id ("1706.03762" or "2301.00001v2")
or a full arxiv.org URL.

Usage:
    python3.12 chat/fetch_arxiv.py <arxiv_id_or_url> [--out DIR]

Prints the local PDF path to stdout.
"""

import argparse
import os
import re
import sys
import urllib.request

CHAT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(CHAT_DIR, "refs")


def normalize_id(value: str) -> str:
    value = value.strip()
    # pull an arxiv id out of a URL or raw string
    m = re.search(r"(\d{4}\.\d{4,5}(?:v\d+)?)", value)
    if m:
        return m.group(1)
    # old-style ids like math.AG/0601001
    m = re.search(r"([a-z\-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?)", value)
    if m:
        return m.group(1)
    raise SystemExit(f"could not parse an arXiv id from: {value!r}")


def fetch(arxiv_id: str, out_dir: str = DEFAULT_OUT) -> str:
    arxiv_id = normalize_id(arxiv_id)
    os.makedirs(out_dir, exist_ok=True)
    safe = arxiv_id.replace("/", "_")
    dest = os.path.join(out_dir, f"{safe}.pdf")
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return dest
    url = f"https://arxiv.org/pdf/{arxiv_id}"
    req = urllib.request.Request(url, headers={"User-Agent": "arxiv-mirror-chat/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    if not data.startswith(b"%PDF"):
        raise SystemExit(f"downloaded content from {url} is not a PDF")
    with open(dest, "wb") as f:
        f.write(data)
    return dest


def main() -> None:
    ap = argparse.ArgumentParser(description="Download a referenced arXiv paper PDF.")
    ap.add_argument("id_or_url")
    ap.add_argument("--out", default=DEFAULT_OUT, help="output directory")
    args = ap.parse_args()
    path = fetch(args.id_or_url, args.out)
    print(path)


if __name__ == "__main__":
    main()
