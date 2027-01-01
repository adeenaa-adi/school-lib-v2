"""Optional Local AI (Ollama) tool-calling backend for the Library Assistant.

Pure Python stdlib (``urllib.request``, ``json``) — zero extra dependencies.
Every factual answer comes from grounded tool calls against the existing
SQLite services, and every write is strictly gated behind an inline
Confirmation Card (no destructive tools are ever exposed to the model).

If Ollama is disabled, stopped, or unreachable, ``ask_with_fallback()`` falls
back seamlessly to ``services.assistant_service.handle_query()``.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any

from app import config, utils
from services import assistant_service
from services.assistant_service import AssistantResponse, ConversationContext

_SYSTEM_PROMPT = (
    "You are a helpful, concise school library assistant embedded in an offline "
    "desktop application. You understand English and Manglish (Malayalam in Latin "
    "script). Always call the provided tools to read real library data — NEVER "
    "invent book counts, student names, IDs, prices, or due dates. "
    "For issue, return, add_book, or add_student requests, call the matching "
    "stage_* tool so the librarian gets an inline confirmation card. "
    "Never delete records, restore backups, or promote classes."
)

_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_summary",
            "description": "Get overall library stats: total/available/issued books, active students, overdue count, today & 7-day activity.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_library_health",
            "description": "Run a library health check: overdue count & worst class, out/low stock, never-borrowed books, inactive holders, last backup.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_class_comparison",
            "description": "Compare active students, total borrows, currently issued, and overdue counts across classes.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_never_borrowed",
            "description": "List active books that have never been borrowed.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_library_value",
            "description": "Calculate total library catalog monetary value and breakdown by category.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_overdue",
            "description": "Get overdue books, optionally filtered by class_name and division.",
            "parameters": {
                "type": "object",
                "properties": {
                    "class_name": {"type": "string"},
                    "division": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_pending",
            "description": "Get currently issued / pending returns, optionally filtered by class_name and division.",
            "parameters": {
                "type": "object",
                "properties": {
                    "class_name": {"type": "string"},
                    "division": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "draft_overdue_notice",
            "description": "Draft a formatted school-branded overdue notice ready to copy/print.",
            "parameters": {
                "type": "object",
                "properties": {
                    "class_name": {"type": "string"},
                    "division": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_books",
            "description": "Search library books by title, author, category, topic, or stock number.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_stock",
            "description": "Get out-of-stock or low-stock books.",
            "parameters": {
                "type": "object",
                "properties": {
                    "out_of_stock": {"type": "boolean"},
                    "threshold": {"type": "integer"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_student",
            "description": "Look up a student's profile, active loans, and borrowing history by name or student code.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_students",
            "description": "List active or inactive students, optionally filtered by class_name and division.",
            "parameters": {
                "type": "object",
                "properties": {
                    "class_name": {"type": "string"},
                    "division": {"type": "string"},
                    "inactive": {"type": "boolean"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stage_issue",
            "description": "Stage an inline confirmation card to issue a book to a student. Never writes to DB directly.",
            "parameters": {
                "type": "object",
                "properties": {
                    "book": {"type": "string"},
                    "student": {"type": "string"},
                },
                "required": ["book", "student"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stage_return",
            "description": "Stage an inline confirmation card to return a book. Never writes to DB directly.",
            "parameters": {
                "type": "object",
                "properties": {
                    "student": {"type": "string"},
                    "book": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stage_add_book",
            "description": "Stage an inline confirmation card to add a new book. Never writes to DB directly.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "author": {"type": "string"},
                    "category": {"type": "string"},
                    "quantity": {"type": "integer"},
                    "price": {"type": "number"},
                    "stock_no": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stage_add_student",
            "description": "Stage an inline confirmation card to add a new student. Never writes to DB directly.",
            "parameters": {
                "type": "object",
                "properties": {
                    "student_code": {"type": "string"},
                    "name": {"type": "string"},
                    "class_name": {"type": "string"},
                    "division": {"type": "string"},
                },
            },
        },
    },
]


def get_ai_config() -> dict[str, str]:
    """Read Local AI settings with safe defaults."""
    return {
        "ai_mode": (utils.get_setting("ai_mode", config.DEFAULT_SETTINGS["ai_mode"]) or "offline").strip().lower(),
        "ollama_url": (utils.get_setting("ollama_url", config.DEFAULT_SETTINGS["ollama_url"]) or "http://localhost:11434").strip().rstrip("/"),
        "ollama_model": (utils.get_setting("ollama_model", config.DEFAULT_SETTINGS["ollama_model"]) or "").strip(),
    }


def is_local_ai_enabled() -> bool:
    cfg = get_ai_config()
    return cfg["ai_mode"] == "ollama" and bool(cfg["ollama_model"])


def _http_json(url: str, payload: dict | None = None, timeout: float = 5.0) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def list_models(base_url: str | None = None, timeout: float = 3.0) -> list[str]:
    """Fetch installed model names from a local Ollama server."""
    url = (base_url or get_ai_config()["ollama_url"]).strip().rstrip("/")
    data = _http_json(f"{url}/api/tags", timeout=timeout)
    return [str(m.get("name", "")) for m in data.get("models", []) if m.get("name")]


def test_connection(
    base_url: str | None = None,
    model: str | None = None,
    timeout: float = 3.0,
) -> tuple[bool, str]:
    """Verify Ollama reachability and whether the requested model is installed."""
    cfg = get_ai_config()
    url = (base_url or cfg["ollama_url"]).strip().rstrip("/")
    target_model = (model if model is not None else cfg["ollama_model"]).strip()
    try:
        models = list_models(url, timeout=timeout)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return False, f"Cannot reach Ollama at {url}: {exc}"

    if not models:
        return False, "Connected to Ollama, but no models are installed yet (try: ollama pull qwen2.5:1.5b)."
    if target_model and target_model not in models:
        return False, f"Ollama is running, but model '{target_model}' is not pulled. Available: {', '.join(models[:5])}"
    return True, f"Connected! Model '{target_model or models[0]}' is ready."


def _compact_response_payload(res: AssistantResponse) -> dict[str, Any]:
    return {
        "reply": res.reply,
        "count": len(res.export_rows or res.rows),
        "rows": res.rows[:10],
        "has_copy_notice": bool(res.copy_text),
    }


def _execute_tool(
    name: str,
    args: dict[str, Any],
    ctx: ConversationContext,
) -> tuple[dict[str, Any], AssistantResponse | None, bool]:
    """Run one safe tool call.

    Returns ``(json_payload, rich_response, is_stage_action)``.
    """
    a = args or {}
    cls = str(a.get("class_name") or "").strip()
    div = str(a.get("division") or "").strip()
    scope = f" class {cls}" + (f" {div}" if div else "") if cls else ""

    if name == "get_summary":
        res = assistant_service._handle_summary()
        return _compact_response_payload(res), res, False
    if name == "get_library_health":
        res = assistant_service._handle_library_health(ctx)
        return _compact_response_payload(res), res, False
    if name == "get_class_comparison":
        res = assistant_service._handle_class_comparison(ctx)
        return _compact_response_payload(res), res, False
    if name == "get_never_borrowed":
        res = assistant_service._handle_never_borrowed(ctx)
        return _compact_response_payload(res), res, False
    if name == "get_library_value":
        res = assistant_service._handle_library_value()
        return _compact_response_payload(res), res, False
    if name == "get_overdue":
        res = assistant_service._handle_overdue(f"overdue{scope}")
        return _compact_response_payload(res), res, False
    if name == "get_pending":
        res = assistant_service._handle_pending(f"pending{scope}")
        return _compact_response_payload(res), res, False
    if name == "draft_overdue_notice":
        res = assistant_service._handle_overdue_notice(f"overdue notice{scope}")
        return _compact_response_payload(res), res, False
    if name == "search_books":
        q = str(a.get("query") or "").strip()
        res = assistant_service._handle_universal_lookup(q, assistant_service.normalize_query(q), ctx)
        return _compact_response_payload(res), res, False
    if name == "get_stock":
        if a.get("out_of_stock"):
            res = assistant_service._handle_stock(out_of_stock=True, norm_text="out of stock")
        else:
            thr = int(a.get("threshold", assistant_service.DEFAULT_LOW_STOCK))
            res = assistant_service._handle_stock(out_of_stock=False, norm_text=f"low stock under {thr}")
        return _compact_response_payload(res), res, False
    if name == "get_student":
        q = str(a.get("query") or "").strip()
        res = assistant_service._handle_student_lookup(q, f"student {q.lower()}")
        return _compact_response_payload(res), res, False
    if name == "list_students":
        prefix = "inactive students" if a.get("inactive") else "list students"
        res = assistant_service._handle_student_list(f"{prefix}{scope}", f"{prefix}{scope}".lower(), ctx)
        return _compact_response_payload(res), res, False

    # Write tools ONLY stage PendingAction / disambiguation choices — never write directly.
    if name == "stage_issue":
        book = str(a.get("book") or "").strip()
        student = str(a.get("student") or "").strip()
        res = assistant_service._handle_issue_intent(f"issue {book} to {student}")
        return _compact_response_payload(res), res, True
    if name == "stage_return":
        student = str(a.get("student") or "").strip()
        book = str(a.get("book") or "").strip()
        raw_cmd = f"return {book} from {student}".strip() if (student and book) else f"return {student or book}".strip()
        res = assistant_service._handle_return_intent(raw_cmd)
        return _compact_response_payload(res), res, True
    if name == "stage_add_book":
        parts = ["add book"]
        if a.get("title"):
            parts.append(str(a["title"]).strip())
        if a.get("author"):
            parts.extend(["by", str(a["author"]).strip()])
        if a.get("category"):
            parts.extend(["category", str(a["category"]).strip()])
        if a.get("quantity") is not None:
            parts.extend(["qty", str(a["quantity"])])
        if a.get("price") is not None:
            parts.extend(["price", str(a["price"])])
        if a.get("stock_no"):
            parts.extend(["stock", str(a["stock_no"]).strip()])
        res = assistant_service._handle_add_book_intent(" ".join(parts), prefix_tokens=2)
        return _compact_response_payload(res), res, True
    if name == "stage_add_student":
        parts = ["add student"]
        if a.get("student_code"):
            parts.append(str(a["student_code"]).strip())
        if a.get("name"):
            parts.append(str(a["name"]).strip())
        if a.get("class_name"):
            parts.extend(["class", str(a["class_name"]).strip()])
        if a.get("division"):
            parts.append(str(a["division"]).strip())
        res = assistant_service._handle_add_student_intent(" ".join(parts), prefix_tokens=2)
        return _compact_response_payload(res), res, True

    return {"error": f"Unknown tool: {name}"}, None, False


def _parse_fallback_tool_call(content: str) -> dict[str, Any] | None:
    """Parse a JSON tool-call block if a small model didn't use native tool_calls."""
    if not content or "{" not in content:
        return None
    m = re.search(r"\{.*\"tool\"\s*:\s*\"([^\"]+)\".*\}", content, re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        if isinstance(obj, dict) and "tool" in obj:
            return {"name": obj["tool"], "arguments": obj.get("arguments") or {}}
    except ValueError:
        return None
    return None


def ask_local_llm(
    query: str,
    context: ConversationContext | None = None,
    timeout: float = 25.0,
) -> AssistantResponse:
    """Query local Ollama with safe grounded library tools."""
    raw = (query or "").strip()
    ctx = context if context is not None else ConversationContext()

    # Safety guard always runs BEFORE touching the LLM.
    norm = assistant_service.normalize_query(raw)
    blocked = assistant_service._check_safety_block(norm)
    if blocked is not None:
        return blocked

    cfg = get_ai_config()
    url = f"{cfg['ollama_url']}/api/chat"
    model = cfg["ollama_model"]
    if not model:
        raise ValueError("No Ollama model configured.")

    messages: list[dict[str, Any]] = [{"role": "system", "content": _SYSTEM_PROMPT}]
    messages.extend(ctx.chat_history[-10:])
    messages.append({"role": "user", "content": raw})

    last_rich: AssistantResponse | None = None
    final_text = ""

    for _ in range(2):
        payload = {
            "model": model,
            "messages": messages,
            "tools": _TOOL_SPECS,
            "stream": False,
            "options": {"temperature": 0.2},
        }
        data = _http_json(url, payload=payload, timeout=timeout)
        msg = data.get("message") or {}
        tool_calls = msg.get("tool_calls") or []
        content = str(msg.get("content") or "").strip()

        if not tool_calls:
            fb = _parse_fallback_tool_call(content)
            if fb is not None:
                tool_calls = [{"function": fb}]

        if not tool_calls:
            final_text = content
            break

        messages.append(msg)
        for tc in tool_calls:
            fn = tc.get("function") or {}
            name = str(fn.get("name") or "")
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            result_json, rich_res, is_stage = _execute_tool(name, args, ctx)
            if is_stage and rich_res is not None:
                ctx.chat_history.append({"role": "user", "content": raw})
                ctx.chat_history.append({"role": "assistant", "content": rich_res.reply})
                ctx.chat_history = ctx.chat_history[-12:]
                return rich_res
            if rich_res is not None:
                last_rich = rich_res
            messages.append({
                "role": "tool",
                "content": json.dumps(result_json, ensure_ascii=False),
            })

    if not final_text and last_rich is not None:
        return last_rich
    if not final_text:
        raise ValueError("Empty response from Ollama.")

    ctx.chat_history.append({"role": "user", "content": raw})
    ctx.chat_history.append({"role": "assistant", "content": final_text})
    ctx.chat_history = ctx.chat_history[-12:]

    if last_rich is not None:
        return AssistantResponse(
            reply=final_text,
            rows=last_rich.rows,
            columns=last_rich.columns,
            row_keys=last_rich.row_keys,
            copy_text=last_rich.copy_text,
            export_title=last_rich.export_title,
            export_columns=last_rich.export_columns,
            export_rows=last_rich.export_rows,
            nav_target=last_rich.nav_target,
            choices=last_rich.choices,
            suggestions=last_rich.suggestions,
        )
    return AssistantResponse(reply=final_text)


def ask_with_fallback(
    query: str,
    context: ConversationContext | None = None,
) -> tuple[AssistantResponse, str]:
    """Use local Ollama when enabled; seamlessly fall back to offline NLU brain."""
    if not is_local_ai_enabled():
        return assistant_service.handle_query(query, context=context), "offline"
    try:
        return ask_local_llm(query, context=context), "ollama"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError):
        return assistant_service.handle_query(query, context=context), "offline"
