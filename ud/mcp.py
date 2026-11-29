"""Read-only MCP stdio endpoint pinned to one already-initialized project."""

import json
import sys

from . import __version__
from .context import context
from .index import bound_hits, lookup, validate_vector
from .storage import Error, checked_text

VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
TOOLS = [
    {"name": "ud_context", "description": "Read bounded context for this project",
     "inputSchema": {"type": "object", "properties": {
         "task": {"type": "string"}, "budget": {"type": "integer", "minimum": 512, "maximum": 12000},
         "query": {"type": "string", "maxLength": 2000}, "level": {"type": "integer", "minimum": 0, "maximum": 4}},
         "additionalProperties": False}, "annotations": {"readOnlyHint": True}},
    {"name": "ud_search", "description": "Search reviewed local records for this project",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string", "maxLength": 2000}, "task": {"type": "string"}, "history": {"type": "boolean"},
         "mode": {"enum": ["base", "fts", "fuzzy", "semantic"]},
         "limit": {"type": "integer", "minimum": 1, "maximum": 50},
         "budget": {"type": "integer", "minimum": 512, "maximum": 32000},
         "vector": {"type": "object", "required": ["model", "values"], "properties": {
             "model": {"type": "string"}, "values": {"type": "array", "items": {"type": "number"}},
             "dimensions": {"type": "integer"}, "version": {"type": "string"}, "preprocessing": {"type": "string"}},
             "additionalProperties": False}},
                     "required": ["query"], "additionalProperties": False}, "annotations": {"readOnlyHint": True}},
]


def serve(ws):
    initialized = False
    while raw := sys.stdin.buffer.readline(131073):
        if len(raw) > 131072:
            return
        identifier = None
        try:
            request = json.loads(raw)
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                raise ValueError("Invalid JSON-RPC envelope.")
            method = request["method"]
            identifier = request.get("id")
            if "id" not in request:
                continue
            parameters = request.get("params", {})
            if method == "initialize":
                version = parameters.get("protocolVersion")
                initialized = True
                result = {"protocolVersion": version if version in VERSIONS else "2025-11-25",
                          "serverInfo": {"name": "universal-developer", "version": __version__},
                          "capabilities": {"tools": {}}}
            elif method == "ping":
                result = {}
            elif not initialized:
                raise Error("Initialize the MCP session first.")
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                try:
                    name = parameters["name"]
                    arguments = parameters.get("arguments", {})
                    metadata = None
                    if name == "ud_context" and set(arguments) <= {"task", "budget", "query", "level"}:
                        budget = arguments.get("budget", 6000)
                        level = arguments.get("level", 2)
                        if type(budget) is not int or not 512 <= budget <= 12000 or type(level) is not int:
                            raise Error("Invalid context budget.")
                        data = context(ws, arguments.get("task"), budget=budget, level=level,
                                       query=checked_text(arguments.get("query", ""), 2000))
                    elif name == "ud_search" and set(arguments) <= {
                        "query", "task", "mode", "history", "limit", "budget", "vector"
                    }:
                        mode = arguments.get("mode", "base")
                        history = arguments.get("history", False)
                        budget = arguments.get("budget", 32000)
                        if type(history) is not bool or type(budget) is not int or not 512 <= budget <= 32000:
                            raise Error("Invalid search history or result budget.")
                        if "vector" in arguments and mode != "semantic":
                            raise Error("A vector requires semantic mode.")
                        vector = validate_vector(arguments["vector"]) if "vector" in arguments else None
                        hits, actual, fallback = lookup(ws, arguments["query"], mode=mode, historical=history,
                                                        limit=arguments.get("limit", 8), task=arguments.get("task"),
                                                        vector=vector, persistent=False)
                        bounded, truncated = bound_hits(hits, budget)
                        data = json.dumps(bounded, ensure_ascii=False)
                        metadata = {"mode": actual, "fallback": fallback, "truncated": truncated}
                    else:
                        raise Error("Unknown tool or invalid arguments.")
                    result = {"content": [{"type": "text", "text": checked_text(data, 32000)}]}
                    if metadata is not None:
                        result["structuredContent"] = metadata
                except (Error, ValueError, OSError, KeyError, TypeError, AttributeError):
                    result = {"isError": True, "content": [{"type": "text", "text": "Invalid or unavailable project data."}]}
            else:
                print(json.dumps({"jsonrpc": "2.0", "id": identifier,
                                  "error": {"code": -32601, "message": "Method not found"}}), flush=True)
                continue
            print(json.dumps({"jsonrpc": "2.0", "id": identifier, "result": result}, ensure_ascii=False), flush=True)
        except (Error, ValueError, TypeError, KeyError, AttributeError):
            print(json.dumps({"jsonrpc": "2.0", "id": identifier,
                              "error": {"code": -32600, "message": "Invalid request"}}), flush=True)
