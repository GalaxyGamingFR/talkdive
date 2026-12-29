"""Direct Anthropic Messages API streaming backend for Jarvis.

Used when an Anthropic API key is configured (via settings.json, .env, or ANTHROPIC_API_KEY)
so Talkdive works without requiring Claude Code CLI to be installed or signed in.
Zero extra dependencies: pure Python stdlib HTTPS + Server-Sent Events.
"""
import http.client, json, os, threading, time
from urllib.parse import urlsplit
import lines, pc, settings, tools

DEFAULT_BASE_URL = "https://api.anthropic.com"
API_VERSION = "2023-06-01"
MAX_TOKENS = 2048
MAX_HISTORY = 24  # messages kept in memory across follow-up turns


def _anthropic_tools():
    """Convert tools.TOOLS (MCP inputSchema) to Anthropic Messages API tool format."""
    out = []
    for t in tools.TOOLS:
        out.append({
            "name": t["name"],
            "description": t["description"],
            "input_schema": t["inputSchema"],
        })
    return out


def _strip_old_images(messages, keep_last=2):
    """Replace base64 images in older turns with a short placeholder to keep token cost low."""
    img_turns = [i for i, m in enumerate(messages) if m.get("role") == "user"
                 and isinstance(m.get("content"), list)
                 and any(isinstance(p, dict) and p.get("type") == "image" for p in m["content"])]
    drop = set(img_turns[:-keep_last]) if len(img_turns) > keep_last else set()
    cleaned = []
    for i, m in enumerate(messages):
        if i not in drop:
            cleaned.append(m)
            continue
        parts = [p if p.get("type") != "image" else {"type": "text", "text": "[earlier screenshot omitted]"}
                 for p in m["content"]]
        cleaned.append({**m, "content": parts})
    return cleaned


def parse_sse_lines(stream):
    """Yield parsed JSON objects from an Anthropic Messages SSE byte/text stream."""
    data_lines = []
    for raw in stream:
        chunk = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else raw
        for line in chunk.splitlines():
            line = line.rstrip("\r\n")
            if not line:
                if data_lines:
                    payload = "\n".join(data_lines).strip()
                    data_lines.clear()
                    if payload and payload != "[DONE]":
                        try:
                            yield json.loads(payload)
                        except ValueError:
                            pass
                continue
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
    if data_lines:
        payload = "\n".join(data_lines).strip()
        if payload and payload != "[DONE]":
            try:
                yield json.loads(payload)
            except ValueError:
                pass


class DirectSession:
    """Streaming Messages API session that emits the same turn.items protocol as Brain.read()."""

    def __init__(self, api_key, base_url=None, system_prompt=None, log=lambda m: None):
        self.api_key = api_key
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.system_prompt = system_prompt
        self.log = log
        self.messages = []
        self.lock = threading.Lock()
        self._conn = None
        self._aborted = threading.Event()

    def abort(self):
        self._aborted.set()
        conn = self._conn
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _open(self, payload, timeout=60):
        parts = urlsplit(self.base_url)
        scheme = parts.scheme or "https"
        host = parts.hostname or "api.anthropic.com"
        port = parts.port or (443 if scheme == "https" else 80)
        base_path = parts.path.rstrip("/")
        path = base_path + "/v1/messages"
        cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        conn = cls(host, port, timeout=timeout)
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": API_VERSION,
        }
        body = json.dumps(payload).encode("utf-8")
        conn.request("POST", path, body=body, headers=headers)
        return conn, conn.getresponse()

    def stream_turn(self, turn, content, model, on_error=None):
        """Send user content and stream text lines + tool calls into turn.items."""
        self._aborted.clear()
        with self.lock:
            self.messages.append({"role": "user", "content": content})
            if len(self.messages) > MAX_HISTORY:
                self.messages = self.messages[-MAX_HISTORY:]

        try:
            self._run_loop(turn, model)
        except Exception as e:
            if turn.dead or self._aborted.is_set():
                return
            self.log(f"api error: {type(e).__name__} {e}")
            turn.ended = True
            turn.items.put(("end", {"is_error": True, "result": str(e)}))

    def _run_loop(self, turn, model):
        """Stream one assistant response; if Claude calls MCP tools, execute them and continue."""
        system_text = self.system_prompt() if callable(self.system_prompt) else (self.system_prompt or settings.prompt())
        for _ in range(12):  # at most 12 chained tool calls per turn
            if turn.dead or self._aborted.is_set():
                return
            with self.lock:
                msgs = _strip_old_images(list(self.messages))
            payload = {
                "model": model,
                "max_tokens": MAX_TOKENS,
                "stream": True,
                "system": [{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}],
                "tools": _anthropic_tools(),
                "messages": msgs,
            }
            conn, resp = self._open(payload)
            self._conn = conn
            try:
                if resp.status != 200:
                    err_body = resp.read(800).decode("utf-8", "replace")
                    raise RuntimeError(f"HTTP {resp.status}: {err_body}")
                assistant_blocks, tool_uses = self._consume_sse(resp, turn)
            finally:
                self._conn = None
                try:
                    conn.close()
                except Exception:
                    pass

            if turn.dead or self._aborted.is_set():
                return

            if assistant_blocks:
                with self.lock:
                    self.messages.append({"role": "assistant", "content": assistant_blocks})

            if not tool_uses:
                turn.ended = True
                turn.items.put(("end", {"is_error": False, "result": ""}))
                return

            # Execute requested tools synchronously (matching MCP behavior in tools.py)
            tool_results = []
            for tu in tool_uses:
                turn.in_tool = True
                turn.items.put(("tool", tu["name"]))
                res = tools.call(tu["name"], tu["input"])
                turn.in_tool = False
                converted = []
                for part in res["content"]:
                    if part.get("type") == "image":
                        converted.append({
                            "type": "image",
                            "source": {"type": "base64", "media_type": part["mimeType"], "data": part["data"]},
                        })
                    else:
                        converted.append(part)
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tu["id"],
                    "content": converted,
                    "is_error": bool(res.get("isError")),
                })
            with self.lock:
                self.messages.append({"role": "user", "content": tool_results})

        turn.ended = True
        turn.items.put(("end", {"is_error": True, "result": "too many tool calls"}))

    def _consume_sse(self, resp, turn):
        blocks = {}      # index -> block dict
        json_bufs = {}   # index -> partial json string for tool_use
        tool_uses = []
        turn.cutter = lines.Cutter()

        for evt in parse_sse_lines(resp):
            if turn.dead or self._aborted.is_set():
                break
            etype = evt.get("type")
            if etype == "error":
                err = evt.get("error") or {}
                raise RuntimeError(f"{err.get('type', 'api_error')}: {err.get('message', evt)}")
            if etype == "content_block_start":
                idx = evt.get("index", 0)
                cb = dict(evt.get("content_block") or {})
                blocks[idx] = cb
                if cb.get("type") == "tool_use":
                    json_bufs[idx] = ""
            elif etype == "content_block_delta":
                idx = evt.get("index", 0)
                delta = evt.get("delta") or {}
                dtype = delta.get("type")
                if dtype == "text_delta":
                    chunk = delta.get("text", "")
                    if idx in blocks:
                        blocks[idx]["text"] = blocks[idx].get("text", "") + chunk
                    for text in turn.cutter.feed(chunk):
                        if text.lstrip().startswith(">") and not turn.acting:
                            turn.acting = True
                            pc.save(acting=True)
                        turn.items.put(("line", text))
                elif dtype == "input_json_delta":
                    json_bufs[idx] = json_bufs.get(idx, "") + delta.get("partial_json", "")
            elif etype == "content_block_stop":
                idx = evt.get("index", 0)
                cb = blocks.get(idx)
                if cb and cb.get("type") == "text":
                    for text in turn.cutter.flush():
                        if text.lstrip().startswith(">") and not turn.acting:
                            turn.acting = True
                            pc.save(acting=True)
                        turn.items.put(("line", text))
                elif cb and cb.get("type") == "tool_use":
                    raw_json = json_bufs.get(idx, "").strip()
                    try:
                        parsed = json.loads(raw_json) if raw_json else {}
                    except ValueError:
                        parsed = {}
                    cb["input"] = parsed
                    tool_uses.append({"id": cb.get("id", ""), "name": cb.get("name", ""), "input": parsed})

        ordered = [blocks[i] for i in sorted(blocks)]
        return ordered, tool_uses
