"""Our tool registry as an MCP server, for runs executed by a CLI runtime (Claude Code, Codex).

The CLI runs the conversation; every tool call still comes here, goes through
`Registry.call` (manifests, per-run and daily limits, stop conditions) and is logged on
the run as tool_call / tool_result / tool_denied, exactly as in the API loop. The CLI is
started with its own built-in tools removed, so these are the only tools it has.

Started by the runtime, one process per run:
    python -m jobharness.harness.mcp_server --run <run_id>
"""

from __future__ import annotations

import argparse
import asyncio
import itertools

from jobharness.agents import spec_for
from jobharness.db import repo
from jobharness.harness.runs import Run
from jobharness.harness.tools import StopRun, ToolContext, ToolDenied


class ToolBridge:
    """Transport-free core: list tools, call one, log everything. Tested in-process."""

    def __init__(self, conn, run_id: int):
        self.conn = conn
        self.run = Run(conn, run_id)
        row = self.run.row()
        spec = spec_for(row["agent"])
        self.registry = spec.registry()
        self.ctx = ToolContext(conn=conn, run_id=run_id, agent=row["agent"], posting_id=row["posting_id"],
                               human_present=True, state=spec.state(conn, row))
        self.tools = self.registry.for_agent(row["agent"])
        self._ids = itertools.count(1)

    def list(self) -> list[dict]:
        return [{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in self.tools]

    def call(self, name: str, args: dict) -> tuple[str, bool]:
        """Returns (text, is_error)."""
        cid = f"mcp_{next(self._ids)}"
        self.run.log("tool_call", {"id": cid, "name": name, "input": args, "via": "mcp"})
        try:
            out = self.registry.call(self.ctx, name, args or {})
            self.run.log("tool_result", {"id": cid, "name": name, "output": out})
            return out, False
        except ToolDenied as e:
            self.run.log("tool_denied", {"id": cid, "name": name, "reason": str(e)})
            return f"Denied by policy: {e}", True
        except StopRun as e:
            self.run.log("info", {"halt": str(e)})   # the runtime watches for this and stops the CLI
            return f"Run halted for the owner to check: {e}. Stop now.", True
        except Exception as e:  # noqa: BLE001 — tool bug: logged with its type, reported to the model
            self.run.log("error", {"id": cid, "name": name, "error": f"{type(e).__name__}: {e}"})
            return f"Tool failed: {type(e).__name__}: {e}", True


def serve(run_id: int) -> None:
    import mcp_types as types
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    bridge = ToolBridge(repo.connect(), run_id)

    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=[types.Tool(name=t["name"], description=t["description"],
                                                       input_schema=t["input_schema"]) for t in bridge.list()])

    async def call_tool(ctx, params):
        text, is_error = bridge.call(params.name, dict(params.arguments or {}))
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=is_error)

    server = Server("jh", on_list_tools=list_tools, on_call_tool=call_tool)

    async def main():
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    asyncio.run(main())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", type=int, required=True)
    serve(ap.parse_args().run)
