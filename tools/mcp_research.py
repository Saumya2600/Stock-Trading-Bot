"""MCP research client - use the market-brief-agent tools from the trading bot.

MCP (Model Context Protocol) is a free, open protocol that lets one program
use the tools of another program. The stock research agent lives in the
market-brief-agent repo and offers its read-only tools over MCP.

Two transports:
- local stdio (default): start market-brief-agent/mcp_server.py as a subprocess.
- remote HTTP: set RESEARCH_MCP_URL=https://market-brief-agent.onrender.com/mcp
  to use the public read-only server. No local market-brief-agent folder needed.

This file is the client:
1. It opens an MCP session (local subprocess or the public HTTPS URL).
2. It reads the tool list and the research prompt over MCP.
3. For a question, it gives the tools to Gemini, runs the tool calls over MCP,
   and prints the answer.

Safety: read-only. The server has no order tools and cannot change files.
This client does not touch the bot data, the dashboard or the workflows.

Run from the trading bot repo root:
    .venv\\Scripts\\python.exe tools\\mcp_research.py list
    .venv\\Scripts\\python.exe tools\\mcp_research.py call get_quote ticker=AMD
    .venv\\Scripts\\python.exe tools\\mcp_research.py call rank_sector sector=defense limit=3
    .venv\\Scripts\\python.exe tools\\mcp_research.py "Rank the top 3 defense stocks."
    .venv\\Scripts\\python.exe tools\\mcp_research.py model=gemini-3.5-flash-lite "Research AMD"

Settings:
    RESEARCH_MCP_URL      public MCP URL; empty means local stdio
    RESEARCH_MCP_TIMEOUT  read timeout in seconds for HTTP mode (default 90)
    RESEARCH_MCP_DIR      folder of market-brief-agent (default: next to this repo)
    RESEARCH_MCP_PYTHON   python that runs mcp_server.py (default: market-brief-agent/.venv)
"""

import asyncio
import contextlib
import json
import os
import sys
from pathlib import Path

import httpx
from google import genai
from google.genai import types
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from config import GOOGLE_API_KEY, GOOGLE_API_KEY_FALLBACK, RESEARCH_GEMINI_KEY  # noqa: E402

GEMINI_KEY = GOOGLE_API_KEY or RESEARCH_GEMINI_KEY or GOOGLE_API_KEY_FALLBACK

# Model fallback chain. If one model fails or runs out of quota (HTTP 429),
# the client moves to the next model in the list.
MODELS = ["gemini-helium", "gemini-3.8-flash", "gemini-3.5-flash-lite"]
MAX_STEPS = 6
MODEL_ATTEMPTS = 2

USAGE = """MCP research client for market-brief-agent.

Usage (from the trading bot repo root):
  mcp_research.py list                               list the MCP tools
  mcp_research.py call <tool> [key=value ...]        call one tool, print JSON
  mcp_research.py call <tool> {"key": "value"}       same, with one JSON object
  mcp_research.py [model=<name>] "<question>"        ask Gemini using the MCP tools

Examples:
  mcp_research.py list
  mcp_research.py call get_quote ticker=AMD
  mcp_research.py call rank_sector sector=defense limit=3
  mcp_research.py "Research AMD"
  mcp_research.py `"Rank the top 3 defense stocks.`"

Remote mode (public Render server):
  RESEARCH_MCP_URL=https://market-brief-agent.onrender.com/mcp mcp_research.py list
"""


def agent_dir():
    """Folder of market-brief-agent. Default: the folder next to the trading bot repo."""
    chosen = (os.getenv("RESEARCH_MCP_DIR") or "").strip()
    if chosen:
        return Path(chosen)
    return ROOT.parents[1] / "market-brief-agent"


def python_for(folder):
    """Python that runs the MCP server. Default: the market-brief-agent venv."""
    chosen = (os.getenv("RESEARCH_MCP_PYTHON") or "").strip()
    if chosen:
        return chosen
    for candidate in (folder / ".venv" / "Scripts" / "python.exe", folder / ".venv" / "bin" / "python"):
        if candidate.exists():
            return str(candidate)
    return sys.executable


def server_params():
    """Tell the MCP client how to start the server (stdio subprocess)."""
    folder = agent_dir()
    server = folder / "mcp_server.py"
    if not server.exists():
        raise SystemExit(
            f"mcp_server.py not found in {folder}. "
            "Set RESEARCH_MCP_DIR to the market-brief-agent folder, or set RESEARCH_MCP_URL."
        )
    return StdioServerParameters(command=python_for(folder), args=[str(server)], cwd=str(folder))


def mcp_url():
    """Public MCP URL for HTTP mode, or None for local stdio."""
    return (os.getenv("RESEARCH_MCP_URL") or "").strip() or None


@contextlib.asynccontextmanager
async def open_session():
    """Open and initialize an MCP session: public HTTPS URL if set, else local stdio."""
    url = mcp_url()
    if url:
        if not url.startswith(("http://", "https://")):
            raise SystemExit(f"RESEARCH_MCP_URL must start with http:// or https://: {url!r}")
        from mcp.client.streamable_http import streamable_http_client

        read_timeout = float(os.getenv("RESEARCH_MCP_TIMEOUT", "90"))
        http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(read_timeout, connect=15.0),
            follow_redirects=True,
        )
        async with http_client:
            async with streamable_http_client(url, http_client=http_client) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session
        return

    async with stdio_client(server_params()) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


def tool_data(result):
    """Get the dict a tool returned from the MCP CallToolResult."""
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict) and structured:
        # FastMCP wraps a dict return as {"result": {...}}.
        if set(structured) == {"result"}:
            return structured["result"]
        return structured
    for item in result.content or []:
        text = getattr(item, "text", None)
        if text:
            try:
                return json.loads(text)
            except ValueError:
                return {"text": text}
    return {}


async def cmd_list():
    async with open_session() as session:
        tools = (await session.list_tools()).tools
        where = mcp_url() or "local stdio"
        print(f"MCP server: market-brief-agent ({where}) | {len(tools)} tools\n")
        for tool in tools:
            description = (tool.description or "").strip().splitlines()[0] if tool.description else ""
            properties = (tool.inputSchema or {}).get("properties") or {}
            arguments = ", ".join(properties) or "no arguments"
            print(f"- {tool.name}({arguments})")
            print(f"  {description}")
    return 0


def parse_arguments(words):
    """Read tool arguments as key=value pairs or as one JSON object."""
    if not words:
        return {}
    if len(words) == 1 and words[0].lstrip().startswith("{"):
        try:
            data = json.loads(words[0])
        except ValueError:
            raise SystemExit('Bad JSON arguments. Example: call rank_sector {"sector": "defense", "limit": 3}')
        if not isinstance(data, dict):
            raise SystemExit("JSON arguments must be an object, for example {\"ticker\": \"AMD\"}")
        return data
    arguments = {}
    for word in words:
        if "=" not in word:
            raise SystemExit("Arguments must be key=value or one JSON object. Example: call rank_sector sector=defense limit=3")
        key, value = word.split("=", 1)
        if value.lstrip("-").isdigit():
            arguments[key] = int(value)
        else:
            arguments[key] = value
    return arguments


async def cmd_call(name, words):
    arguments = parse_arguments(words)
    async with open_session() as session:
        result = await session.call_tool(name, arguments)
        print(json.dumps(tool_data(result), indent=2, default=str))
    return 0


_TYPE_MAP = {
    "string": types.Type.STRING,
    "integer": types.Type.INTEGER,
    "number": types.Type.NUMBER,
    "boolean": types.Type.BOOLEAN,
}


def gemini_schema(json_schema):
    """Turn an MCP tool input schema (JSON Schema) into a Gemini tool schema."""
    json_schema = json_schema or {}
    if json_schema.get("type") == "object":
        properties = {
            key: gemini_schema(value)
            for key, value in (json_schema.get("properties") or {}).items()
        }
        schema = types.Schema(type=types.Type.OBJECT, properties=properties)
        if json_schema.get("required"):
            schema.required = list(json_schema["required"])
        return schema
    return types.Schema(
        type=_TYPE_MAP.get(json_schema.get("type"), types.Type.STRING),
        description=json_schema.get("description"),
    )


def text_parts(response):
    """Collect only the text parts of a reply (a reply can mix text and tool calls)."""
    parts = []
    for candidate in response.candidates or []:
        content = candidate.content
        for part in (content.parts if content else []) or []:
            if getattr(part, "text", None):
                parts.append(part.text)
    return "\n".join(parts).strip()


async def generate(client, models, contents, config):
    """Call Gemini. Retry a busy model once, and move to the next model on a failure."""
    last_error = None
    for model in models:
        for attempt in range(1, MODEL_ATTEMPTS + 1):
            try:
                return await client.aio.models.generate_content(
                    model=model,
                    contents=contents,
                    config=config,
                )
            except Exception as exc:
                last_error = exc
                code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
                busy = code in (500, 502, 503, 504)
                if busy and attempt < MODEL_ATTEMPTS:
                    wait = 2 ** attempt
                    print(f"[model busy: {model} HTTP {code}] retry {attempt}/{MODEL_ATTEMPTS - 1} in {wait}s...")
                    await asyncio.sleep(wait)
                    continue
                print(f"[fallback: {model} failed (HTTP {code})] trying next model")
                break
    raise last_error


async def cmd_ask(question, models):
    if not GEMINI_KEY:
        raise SystemExit("No Gemini key found. Add GOOGLE_API_KEY to the trading bot .env.")

    async with open_session() as session:
        tools = (await session.list_tools()).tools
        declarations = [
            types.FunctionDeclaration(
                name=tool.name,
                description=tool.description or "",
                parameters=gemini_schema(tool.inputSchema),
            )
            for tool in tools
        ]

        # The system prompt comes from the MCP server, so both repos use the same prompt.
        prompt = await session.get_prompt("research_prompt")
        system = "\n".join(getattr(msg.content, "text", "") for msg in prompt.messages).strip()

        client = genai.Client(
            api_key=GEMINI_KEY,
            http_options=types.HttpOptions(timeout=30_000),
        )
        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[types.Tool(function_declarations=declarations)],
            temperature=0.2,
        )
        contents = [types.Content(role="user", parts=[types.Part.from_text(text=question)])]

        print(f"Models: {' -> '.join(models)} | MCP tools: {', '.join(t.name for t in tools)} | max steps: {MAX_STEPS}")
        print(f"Question: {question}\n")

        for step in range(1, MAX_STEPS + 1):
            response = await generate(client, models, contents, config)
            calls = response.function_calls or []

            if not calls:
                answer = text_parts(response)
                print(f"--- final answer (step {step}) ---\n{answer}")
                return 0 if answer else 1

            contents.append(response.candidates[0].content)
            thought = text_parts(response)
            if thought:
                print(f"[step {step}] model says: {thought[:200]}")

            tool_parts = []
            for call in calls:
                args = dict(call.args or {})
                print(f"[step {step}] tool call: {call.name}({json.dumps(args)})")
                data = tool_data(await session.call_tool(call.name, args))
                print(f"[step {step}] tool result: {json.dumps(data, default=str)[:300]}")
                tool_parts.append(
                    types.Part.from_function_response(
                        name=call.name,
                        response={"result": data},
                    )
                )
            contents.append(types.Content(role="user", parts=tool_parts))

        print(f"Stopped: reached MAX_STEPS ({MAX_STEPS}) without a final answer.")
        return 1


def parse_args(argv):
    """Read an optional 'model=<name>' from the command line. Return (words, models)."""
    models = list(MODELS)
    words = []
    for word in argv:
        if word.startswith("model="):
            chosen = word.split("=", 1)[1].strip()
            if chosen:
                models = [chosen] + [m for m in MODELS if m != chosen]
        else:
            words.append(word)
    return words, models


def main():
    words, models = parse_args(sys.argv[1:])
    if not words or words[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0

    if words[0] == "list":
        return asyncio.run(cmd_list())
    if words[0] == "call":
        if len(words) < 2:
            raise SystemExit("Usage: mcp_research.py call <tool> [key=value ...]")
        return asyncio.run(cmd_call(words[1], words[2:]))

    question = " ".join(words).strip()
    return asyncio.run(cmd_ask(question, models))


if __name__ == "__main__":
    sys.exit(main())
