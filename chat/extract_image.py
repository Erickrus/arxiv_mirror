#!/usr/bin/env python3
"""
extract_image.py — DeepSeek-Flash vision CLI for the paper chat agent.

The opencode chat agent CANNOT see images. When it needs to understand a figure
from a paper, it shells out to this script with a prompt crafted for exactly what
it wants to extract (transcribe text, read a chart's axes/values/trend, identify
the image type, describe relationships between elements, ...).

Usage:
    python3.12 chat/extract_image.py <image_path> "<what to extract>"

Prints the model's answer to stdout. Reads DEEPSEEK_API_KEY from ./.env (or env).
Uses model `deepseek-flash` (DeepSeek-V4.1-Flash, native vision) at
https://api.deepseek.com via the OpenAI-compatible Chat Completions API.
"""

import base64
import os
import sys

MODEL = "deepseek-flash"
BASE_URL = "https://api.deepseek.com"

# image suffix -> media type for the data: URI (DeepSeek accepts jpeg/png/gif/webp)
_MEDIA = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


def _load_env_key() -> str:
    """DEEPSEEK_API_KEY from the environment, else parsed from ./.env."""
    key = os.environ.get("DEEPSEEK_API_KEY")
    if key:
        return key.strip()
    # walk up from this file to find a .env (project root is one level up)
    here = os.path.dirname(os.path.abspath(__file__))
    for base in (os.getcwd(), here, os.path.dirname(here)):
        env_path = os.path.join(base, ".env")
        if os.path.exists(env_path):
            with open(env_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    name, _, value = line.partition("=")
                    if name.strip() == "DEEPSEEK_API_KEY":
                        return value.strip().strip('"').strip("'")
    return ""


def _encode_image(path: str, max_dim: int = 1024) -> tuple[str, str]:
    """Return (media_type, base64). Downscale so the longest side <= max_dim to
    control token cost. Falls back to raw bytes if PyMuPDF/Pillow is unavailable or
    the image is already small."""
    ext = os.path.splitext(path)[1].lower()
    media = _MEDIA.get(ext, "image/png")
    data = None
    if max_dim and max_dim > 0:
        try:
            import pymupdf  # ships with pymupdf4llm
            pix = pymupdf.Pixmap(path)
            longest = max(pix.width, pix.height)
            if longest > max_dim:
                # Pixmap.shrink(n) halves each dimension n times (factor 2**n).
                # Pick the smallest n with longest/2**n <= max_dim.
                factor = 0
                while (longest >> factor) > max_dim:
                    factor += 1
                if factor > 0:
                    pix.shrink(factor)
                data = pix.tobytes("png")
                media = "image/png"
        except Exception:
            data = None
    if data is None:
        with open(path, "rb") as f:
            data = f.read()
    b64 = base64.b64encode(data).decode("utf-8")
    return media, b64


def extract(image_path: str, prompt: str, max_dim: int = 1024) -> str:
    from openai import OpenAI  # imported lazily so --help etc. work without the dep

    api_key = _load_env_key()
    if not api_key:
        raise SystemExit("DEEPSEEK_API_KEY not set (checked env and ./.env)")
    if not os.path.exists(image_path):
        raise SystemExit(f"image not found: {image_path}")

    media, b64 = _encode_image(image_path, max_dim=max_dim)
    client = OpenAI(api_key=api_key, base_url=BASE_URL)
    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{media};base64,{b64}"},
                    },
                ],
            }
        ],
    )
    return response.choices[0].message.content or ""


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser(
        description="Extract information from an image via DeepSeek-Flash vision.")
    ap.add_argument("image_path")
    ap.add_argument("prompt", help="what to extract from the image")
    ap.add_argument("--max-dim", type=int, default=1024,
                    help="downscale so the longest side <= this many px (default 1024; "
                         "raise for fine detail, lower to save cost)")
    args = ap.parse_args()
    sys.stdout.write(extract(args.image_path, args.prompt, max_dim=args.max_dim))
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
