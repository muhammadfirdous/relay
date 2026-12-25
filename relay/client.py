import json
import sys
from contextlib import asynccontextmanager

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .workspace import BASE


class Tools:
    def __init__(self, session, catalog):
        self.session = session
        self.catalog = catalog

    async def call(self, name, **arguments):
        result = await self.session.call_tool(name, arguments=arguments)
        if result.isError:
            raise ValueError(result.content[0].text[:260])
        return result.structuredContent or json.loads(result.content[0].text)


@asynccontextmanager
async def connect(workspace):
    env = {"RELAY_DATA": str(workspace.home.parent), "PYTHONDONTWRITEBYTECODE": "1"}
    if not workspace.demo:
        env["RELAY_REPO"] = str(workspace.root)
    server = StdioServerParameters(
        command=sys.executable, args=["-m", "relay.mcp_server"], cwd=str(BASE), env=env
    )
    async with stdio_client(server) as streams, ClientSession(*streams) as session:
        await session.initialize()
        catalog = await session.list_tools()
        yield Tools(
            session,
            [{"name": t.name, "description": t.description} for t in catalog.tools],
        )
