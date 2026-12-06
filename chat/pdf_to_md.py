#!/usr/bin/env python3
"""
pdf_to_md.py — export any PDF to markdown + linked images (pymupdf4llm).

Used by the paper-chat agent when it needs the text/figures of a PDF other than
the current paper (a related/referenced work it has downloaded). Mirrors the
export settings used for the main paper: clean glyphs, images written to a folder
and linked relative to the markdown file.

Usage:
    python3.12 chat/pdf_to_md.py <pdf_path> [--out-md PATH] [--img-dir DIR]

Prints the markdown path and image dir to stdout. If --out-md / --img-dir are
omitted, writes next to the PDF: <pdf_stem>.md and <pdf_stem>_images/.
"""

import argparse
import os
import sys


def pdf_to_md(pdf_path: str, out_md: str | None = None, img_dir: str | None = None) -> tuple[str, str]:
    if not os.path.exists(pdf_path):
        raise SystemExit(f"pdf not found: {pdf_path}")
    stem = os.path.splitext(os.path.basename(pdf_path))[0]
    base = os.path.dirname(os.path.abspath(pdf_path))
    out_md = out_md or os.path.join(base, f"{stem}.md")
    img_dir = img_dir or os.path.join(base, f"{stem}_images")
    os.makedirs(os.path.dirname(os.path.abspath(out_md)), exist_ok=True)
    os.makedirs(img_dir, exist_ok=True)

    import pymupdf4llm
    md = pymupdf4llm.to_markdown(
        pdf_path,
        write_images=True,
        image_path=img_dir,
        image_format="png",
        use_glyphs=True,
    )
    # rewrite image links to be relative to the markdown file's directory
    md_parent = os.path.dirname(os.path.abspath(out_md))
    rel = os.path.relpath(os.path.abspath(img_dir), md_parent).replace("\\", "/")
    abs_prefix = os.path.abspath(img_dir).replace("\\", "/").rstrip("/") + "/"
    # pymupdf4llm emits paths relative to CWD; normalise both forms
    cwd_prefix = os.path.relpath(os.path.abspath(img_dir)).replace("\\", "/").rstrip("/") + "/"
    md = md.replace(abs_prefix, rel + "/").replace(cwd_prefix, rel + "/")
    with open(out_md, "w", encoding="utf-8") as f:
        f.write(md)
    return out_md, img_dir


def main() -> None:
    ap = argparse.ArgumentParser(description="Export a PDF to markdown + images.")
    ap.add_argument("pdf_path")
    ap.add_argument("--out-md", default=None)
    ap.add_argument("--img-dir", default=None)
    args = ap.parse_args()
    md, img = pdf_to_md(args.pdf_path, args.out_md, args.img_dir)
    print(f"markdown: {md}")
    print(f"images:   {img}")


if __name__ == "__main__":
    main()
