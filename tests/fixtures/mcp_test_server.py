"""A tiny MCP server used by the MCP client tests (stdio or streamable HTTP)."""

import sys

from mcp.server.mcpserver import MCPServer

server = MCPServer("forkpoint-test-server")


@server.tool()
def add(a: int, b: int) -> int:
    """Add two integers."""
    return a + b


@server.tool()
def fail(message: str) -> str:
    """Always fails with the given message."""
    raise ValueError(message)


@server.tool(name="search.docs")
def search_docs(query: str) -> str:
    """A tool whose name has a dot, which LLM APIs don't allow."""
    return f"results for {query}"


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "http":
        server.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[2]))
    else:
        server.run(transport="stdio")
