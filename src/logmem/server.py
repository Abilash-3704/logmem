"""The logmem MCP server: `recall`, `search`, `query` and `describe` over the logmem core.

Each call opens the data directory fresh, so Sessions the SessionEnd hook stored in another
process show up at once.
"""

from mcp.server.mcpserver import MCPServer

from logmem.store import Store


def build_server(directory: str | None = None) -> MCPServer:
    store = Store(directory)
    server = MCPServer("logmem")

    @server.tool()
    def recall(query: str = "") -> str:
        """Search the Fact Sheet and the Index of earlier Sessions. Any word may match, word
        forms match. An empty query lists every Index entry. Try this first."""
        with store.open() as (mem, _):
            return mem.recall(query).render() or "Nothing remembered yet."

    @server.tool()
    def search(query: str) -> str:
        """Full-text search over every turn of every stored Session (the Raw Log)."""
        with store.open() as (mem, _):
            return mem.search(query)

    @server.tool()
    def query(sql: str) -> str:
        """Read-only SQL over the Raw Log tables (see `describe`)."""
        with store.open() as (mem, _):
            return mem.query(sql)

    @server.tool()
    def describe() -> str:
        """The Raw Log's table layout and the Fact Sheet and Index statistics."""
        with store.open() as (mem, _):
            return mem.describe()

    return server
