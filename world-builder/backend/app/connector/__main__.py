"""The MCP server over stdio, for Claude Desktop: ``python -m app.connector`` (from ``backend/``, or with it in ``PYTHONPATH``)."""

from app.connector.server import mcp

if __name__ == "__main__":
    mcp.run("stdio")
