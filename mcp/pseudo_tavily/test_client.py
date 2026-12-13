"""Drive the merged pseudo-tavily MCP server over stdio and exercise webfetch."""
import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    url = sys.argv[1] if len(sys.argv) > 1 else "https://example.com"
    import os
    server_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server.py")
    params = StdioServerParameters(command="python3.12", args=[server_py])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("TOOLS:", ", ".join(t.name for t in tools.tools))
            res = await session.call_tool("webfetch", {"url": url, "max_chars": 600})
            for c in res.content:
                text = getattr(c, "text", "")
                print("--- webfetch result (first 600 chars) ---")
                print(text[:600])


if __name__ == "__main__":
    asyncio.run(main())
