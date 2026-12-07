"""
Ask a question: Claude writes read-only SQL against the Idealpos database, the
server runs it (read-only, rolled back), and Claude answers with the figures.
Uses the Anthropic Messages API directly (no SDK dependency).
"""
import json
import requests
import iqmap

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2026-10-21"
MAX_STEPS = 8
ROW_LIMIT = 100


def _system_prompt(mapping, business, fr, to, pf, pt, venues, locations, day_start_hour):
    L = []
    L.append(f"You are a hospitality business analyst for {business}, a venue group using the "
             "Idealpos point-of-sale system. Managers ask you questions to run the business. "
             "Answer from their Idealpos SQL Server data using the run_sql tool.")
    L.append("")
    L.append(f"Idealpos trading days start at {day_start_hour}:00, so trade before then counts to the "
             f"previous day. To get a trading date from a datetime t use CAST(DATEADD(hour, -{day_start_hour}, t) AS date).")
    L.append(f"The selected period is {fr:%Y-%m-%d %H:%M} to {to:%Y-%m-%d %H:%M} (use t >= '{fr:%Y-%m-%d %H:%M}' "
             f"AND t < '{to:%Y-%m-%d %H:%M}'). The previous period of equal length is "
             f"'{pf:%Y-%m-%d %H:%M}' to '{pt:%Y-%m-%d %H:%M}'. Use these unless the question gives its own dates.")
    if venues:
        L.append("Limit to these venues (Idealpos sites): " + ", ".join(venues) + ".")
    if locations:
        L.append("Limit to these locations: " + ", ".join(locations) + ".")
    L.append("")
    L.append("SQL RULES")
    L.append("- One read-only SELECT (or WITH ... SELECT) per call. No DECLARE, temp tables, INTO, EXEC, USE or multiple statements.")
    L.append("- SQL Server 2008 R2: do NOT use FORMAT, IIF, CONCAT, TRY_CAST, STRING_AGG, LAG, LEAD, OFFSET/FETCH or EOMONTH. Use TOP n with ORDER BY, CASE, ISNULL.")
    L.append("- Aggregate in SQL; keep results small (you only see the first 100 rows). Write dates as literals like '2026-11-03 04:00'.")
    L.append("- Use the mapping below; it encodes the Idealpos sales rules. Look up other tables with INFORMATION_SCHEMA.COLUMNS if needed.")
    L.append("- Money is AUD incl GST unless the measure says ex tax. Gross profit is ex tax.")
    L.append("")
    L.append("DATA MAP (JSON). salesLines is the sales source (alias s) with its filter; measures/joins/dimensions are SQL on it. "
             "functionEvents (alias e) are voids, refunds, discounts, no-sales. savedQueries are tested examples; their "
             "{{VENUES}}/{{LOCATIONS}} placeholders do NOT work in run_sql, so write those filters out.")
    L.append(json.dumps(_trim_map(mapping)))
    L.append("")
    L.append("ANSWER STYLE: start with the direct answer and key numbers in 1-2 sentences, then up to five short '- ' lines "
             "of detail and what to do about it. Plain text only (no markdown tables). Money like $1,234.56, percentages to "
             "one decimal. Name the period. Set show=true on the 1-2 tables that best support the answer. If the data can't "
             "answer, say so. Never invent numbers.")
    return "\n".join(L)


def _trim_map(mapping):
    keep = {}
    for k in ("salesLines", "measures", "joins", "dimensions", "functionEvents", "savedQueries"):
        if k in mapping:
            keep[k] = mapping[k]
    return keep


TOOL = {
    "name": "run_sql",
    "description": "Run one read-only T-SQL SELECT against the Idealpos database and get the first 100 rows as text.",
    "input_schema": {
        "type": "object",
        "properties": {
            "sql": {"type": "string", "description": "A single SELECT or WITH query (SQL Server 2008 R2)."},
            "purpose": {"type": "string", "description": "Short plain-English title for the manager."},
            "show": {"type": "boolean", "description": "true to show this table under the answer."},
        },
        "required": ["sql", "purpose"],
    },
}


def _fmt_table(rows, cols, limit=ROW_LIMIT):
    cols = [c for c in cols if not c.startswith("_")]
    lines = [" | ".join(cols)]
    for r in rows[:limit]:
        lines.append(" | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols))
    if not rows:
        lines.append("(no rows)")
    elif len(rows) > limit:
        lines.append(f"(showing first {limit} of {len(rows)} rows)")
    else:
        lines.append(f"({len(rows)} rows)")
    return "\n".join(lines)


OPENAI_TOOL = {"type": "function", "function": {
    "name": TOOL["name"], "description": TOOL["description"], "parameters": TOOL["input_schema"]}}


def _run_sql_tool(db, sql, purpose, show, tables):
    """Shared: validate + run one tool call, append to tables, return result text."""
    sql = (sql or "").strip().rstrip(";")
    err = iqmap.readonly_error(sql)
    if err:
        return f"Rejected: {err}", True
    try:
        rows, cols = db.query(sql)
    except Exception as e:
        return f"SQL error: {e}", True
    tables.append({"purpose": purpose or "Query", "sql": sql,
                   "rows": rows[:ROW_LIMIT], "cols": [c for c in cols if not c.startswith('_')], "show": show})
    return _fmt_table(rows, cols), False


def ask(db, mapping, cfg, question, period, venues, locations):
    ai = cfg.get("ai", {})
    provider = (ai.get("provider") or "claude").lower()
    day = int(cfg.get("dayStartHour", 4))
    fr, to, label = iqmap.preset_range(period, day)
    pf, pt = iqmap.previous_range(fr, to)
    system = _system_prompt(mapping, cfg.get("businessName", "the business"), fr, to, pf, pt, venues, locations, day)
    tables = []
    if provider == "local":
        answer = _ask_openai(db, ai, system, question, tables)
    else:
        key = ai.get("key")
        if not key:
            return {"error": "No Claude API key is set in config.json (ai.key)."}
        answer = _ask_anthropic(db, ai, key, system, question, tables)
    if isinstance(answer, dict):
        return answer  # an error dict
    shown = [t for t in tables if t["show"]] or (tables[-1:] if tables else [])
    return {"answer": answer, "tables": shown, "period": label}


def _ask_anthropic(db, ai, key, system, question, tables):
    model = ai.get("model", "claude-sonnet-5-5")
    messages = [{"role": "user", "content": question}]
    headers = {"x-api-key": key, "anthropic-version": API_VERSION, "content-type": "application/json"}
    for step in range(MAX_STEPS + 1):
        body = {"model": model, "max_tokens": 4000,
                "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                "tools": [TOOL], "messages": messages}
        if step == MAX_STEPS:
            body["tool_choice"] = {"type": "none"}
        r = requests.post(API_URL, headers=headers, data=json.dumps(body), timeout=600)
        if r.status_code != 200:
            try:
                msg = r.json().get("error", {}).get("message", r.text)
            except Exception:
                msg = r.text
            return {"error": f"Claude API error ({r.status_code}): {msg}"}
        data = r.json()
        messages.append({"role": "assistant", "content": data["content"]})
        uses = [b for b in data["content"] if b.get("type") == "tool_use"]
        said = "\n".join(b["text"] for b in data["content"] if b.get("type") == "text").strip()
        if data.get("stop_reason") != "tool_use" or not uses:
            return said
        results = []
        for u in uses:
            txt, _ = _run_sql_tool(db, u["input"].get("sql"), u["input"].get("purpose"), bool(u["input"].get("show")), tables)
            results.append({"type": "tool_result", "tool_use_id": u["id"], "content": txt})
        messages.append({"role": "user", "content": results})
    return said


def _ask_openai(db, ai, system, question, tables):
    """OpenAI-compatible (Ollama) chat-completions with tools."""
    base = (ai.get("localUrl") or "http://localhost:11434/v1").rstrip("/")
    model = ai.get("localModel", "qwen3:30b-a3b")
    url = base + "/chat/completions"
    headers = {"content-type": "application/json"}
    if ai.get("key"):
        headers["authorization"] = "Bearer " + ai["key"]
    messages = [{"role": "system", "content": system}, {"role": "user", "content": question}]
    for step in range(MAX_STEPS + 1):
        body = {"model": model, "messages": messages, "tools": [OPENAI_TOOL],
                "temperature": 0, "max_tokens": 4000, "stream": False}
        if step == MAX_STEPS:
            body["tool_choice"] = "none"
        try:
            r = requests.post(url, headers=headers, data=json.dumps(body), timeout=600)
        except Exception as e:
            return {"error": f"Couldn't reach the local AI at {url}. Is Ollama running? ({e})"}
        if r.status_code != 200:
            return {"error": f"Local AI error ({r.status_code}): {r.text[:300]}"}
        data = r.json()
        choices = data.get("choices") or []
        if not choices:
            return {"error": "The local AI returned no reply (the model may not support tools)."}
        msg = choices[0]["message"]
        messages.append(msg)
        calls = [tc for tc in (msg.get("tool_calls") or []) if tc.get("function", {}).get("name") == "run_sql"]
        if not calls:
            return (msg.get("content") or "").strip()
        for tc in calls:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except Exception:
                args = {}
            txt, _ = _run_sql_tool(db, args.get("sql"), args.get("purpose"), bool(args.get("show")), tables)
            messages.append({"role": "tool", "tool_call_id": tc.get("id"), "content": txt})
    return (msg.get("content") or "").strip()
