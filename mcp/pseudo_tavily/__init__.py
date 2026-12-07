"""Pseudo-Tavily: a Tavily-compatible MCP server backed by a real, headed Chrome.

Drives the `agent-browser` CLI to run Google searches and read pages, returning
results in Tavily's JSON shape. No API key, no cloud, no LLM in the extraction path.
"""

VERSION = "1.0"
