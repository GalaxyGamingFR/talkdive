"""Direct Anthropic Messages API and Google Gemini API streaming backends for Jarvis.

Used when ANTHROPIC_API_KEY or GEMINI_API_KEY is configured (via settings.json, .env, or env)
so Talkdive works without requiring Claude Code CLI. Gemini mode also supports native MP4 video
and multi-frame screen watching. Zero extra dependencies: pure Python stdlib HTTPS + SSE.
"""
import http.client, json, os, threading, time
from urllib.parse import urlsplit
import lines, pc, settings, tools

DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com"
API_VERSION = "2023-06-01"
MAX_TOKENS = 4096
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


def _is_anthropic_real_user(msg):
    """True when msg is a top-level user prompt (not a tool_result reply)."""
    if msg.get("role") != "user":
        return False
    c = msg.get("content")
    if isinstance(c, list) and any(isinstance(p, dict) and p.get("type") == "tool_result" for p in c):
        return False
    return True


def trim_anthropic_history(messages, max_len=MAX_HISTORY):
    """Trim message history only at real user-turn boundaries (never orphaning assistant/tool_result)."""
    if len(messages) <= max_len:
        return messages
    start = len(messages) - max_len
    for i in range(start, len(messages)):
        if _is_anthropic_real_user(messages[i]):
            return messages[i:]
    # Fall back to last real user turn if every recent message is part of one long tool loop.
    for i in range(start - 1, -1, -1):
        if _is_anthropic_real_user(messages[i]):
            return messages[i:]
    return messages[-max_len:]


def _is_gemini_real_user(msg):
    """True when msg is a top-level user turn (not a functionResponse)."""
    if msg.get("role") != "user":
        return False
    parts = msg.get("parts") or []
    return not any(isinstance(p, dict) and "functionResponse" in p for p in parts)


def trim_gemini_history(contents, max_len=MAX_HISTORY):
    """Trim Gemini contents only at real user-turn boundaries (never orphaning model/functionResponse)."""
    if len(contents) <= max_len:
        return contents
    start = len(contents) - max_len
    for i in range(start, len(contents)):
        if _is_gemini_real_user(contents[i]):
            return contents[i:]
    for i in range(start - 1, -1, -1):
        if _is_gemini_real_user(contents[i]):
            return contents[i:]
    return contents[-max_len:]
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

    def _close_dangling_tool_uses(self):
        """If the previous turn was aborted mid-tool, append synthetic cancelled tool_results so history stays valid."""
        if not self.messages:
            return
        last = self.messages[-1]
        if last.get("role") != "assistant" or not isinstance(last.get("content"), list):
            return
        tool_uses = [b for b in last["content"] if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id")]
        if not tool_uses:
            return
        cancelled = [{
            "type": "tool_result",
            "tool_use_id": tu["id"],
            "content": [{"type": "text", "text": "Cancelled by user."}],
            "is_error": True,
        } for tu in tool_uses]
        self.messages.append({"role": "user", "content": cancelled})

    def abort(self):
        self._aborted.set()
        with self.lock:
            self._close_dangling_tool_uses()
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
            self._close_dangling_tool_uses()
            self.messages.append({"role": "user", "content": content})
            self.messages = trim_anthropic_history(self.messages, MAX_HISTORY)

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
                if turn.dead or self._aborted.is_set():
                    with self.lock:
                        self._close_dangling_tool_uses()
                    return
                turn.in_tool = True
                turn.items.put(("tool", tu["name"]))
                res = tools.call(tu["name"], tu["input"])
                turn.in_tool = False
                if turn.dead or self._aborted.is_set():
                    with self.lock:
                        self._close_dangling_tool_uses()
                    return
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
                if turn.dead or self._aborted.is_set():
                    self._close_dangling_tool_uses()
                    return
                if self.messages and self.messages[-1].get("role") == "assistant":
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


# ---- Google Gemini streaming backend (with native MP4 video + multi-frame vision)

def _clean_gemini_schema(schema):
    """Strip JSON Schema fields Gemini's function-declaration schema does not accept."""
    if not isinstance(schema, dict):
        return schema
    allowed = ("type", "description", "enum", "required", "items", "properties")
    out = {}
    for k in allowed:
        if k not in schema:
            continue
        v = schema[k]
        if k == "properties" and isinstance(v, dict):
            out[k] = {pk: _clean_gemini_schema(pv) for pk, pv in v.items()}
        elif k == "items" and isinstance(v, dict):
            out[k] = _clean_gemini_schema(v)
        else:
            out[k] = v
    return out


def _gemini_tools():
    decls = []
    for t in tools.TOOLS:
        decl = {"name": t["name"], "description": t["description"]}
        schema = _clean_gemini_schema(t.get("inputSchema") or {})
        if schema.get("properties"):
            decl["parameters"] = schema
        decls.append(decl)
    return [{"functionDeclarations": decls}]


def _to_gemini_parts(content):
    """Convert Talkdive/Anthropic-style content list into Gemini `parts` (text, images, native MP4 video)."""
    if isinstance(content, str):
        return [{"text": content}]
    parts = []
    for item in content:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "text":
            if item.get("text"):
                parts.append({"text": str(item["text"])})
        elif kind in ("image", "video"):
            src = item.get("source") or {}
            data = src.get("data") or item.get("data")
            mime = src.get("media_type") or item.get("mimeType") or ("video/mp4" if kind == "video" else "image/jpeg")
            if data:
                parts.append({"inline_data": {"mime_type": mime, "data": data}})
    return parts or [{"text": ""}]


def _strip_old_gemini_media(contents, keep_last=2):
    """Replace inline images/videos in older turns with a short placeholder to keep requests fast and cheap."""
    media_turns = [i for i, c in enumerate(contents) if c.get("role") == "user"
                   and any("inline_data" in p for p in c.get("parts") or [])]
    drop = set(media_turns[:-keep_last]) if len(media_turns) > keep_last else set()
    cleaned = []
    for i, c in enumerate(contents):
        if i not in drop:
            cleaned.append(c)
            continue
        parts = [p if "inline_data" not in p else {"text": "[earlier screen media omitted]"} for p in c["parts"]]
        cleaned.append({**c, "parts": parts})
    return cleaned


class GeminiSession:
    """Streaming Google Gemini session with native video/vision support and the same turn.items protocol."""

    native_video = True

    def __init__(self, api_key, base_url=None, system_prompt=None, log=lambda m: None):
        self.api_key = api_key
        self.base_url = (base_url or DEFAULT_GEMINI_BASE_URL).rstrip("/")
        self.system_prompt = system_prompt
        self.log = log
        self.messages = []  # list of Gemini Content dicts {"role": "user"|"model", "parts": [...]}
        self.lock = threading.Lock()
        self._conn = None
        self._aborted = threading.Event()

    def _close_dangling_function_calls(self):
        """If the previous turn was aborted mid-tool, append cancelled functionResponses so history stays valid."""
        if not self.messages:
            return
        last = self.messages[-1]
        if last.get("role") != "model":
            return
        fcs = [p["functionCall"] for p in last.get("parts") or [] if isinstance(p, dict) and "functionCall" in p]
        if not fcs:
            return
        cancelled = []
        for fc in fcs:
            fr = {"name": fc.get("name", ""), "response": {"result": "Cancelled by user.", "is_error": True}}
            if fc.get("id"):
                fr["id"] = fc["id"]
            cancelled.append({"functionResponse": fr})
        self.messages.append({"role": "user", "parts": cancelled})

    def abort(self):
        self._aborted.set()
        with self.lock:
            self._close_dangling_function_calls()
        conn = self._conn
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _open(self, model, payload, timeout=60):
        parts = urlsplit(self.base_url)
        scheme = parts.scheme or "https"
        host = parts.hostname or "generativelanguage.googleapis.com"
        port = parts.port or (443 if scheme == "https" else 80)
        base_path = parts.path.rstrip("/")
        path = f"{base_path}/v1beta/models/{model}:streamGenerateContent?alt=sse"
        cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        conn = cls(host, port, timeout=timeout)
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }
        body = json.dumps(payload).encode("utf-8")
        conn.request("POST", path, body=body, headers=headers)
        return conn, conn.getresponse()

    def stream_turn(self, turn, content, model, on_error=None):
        """Send user content (text, screenshots, native MP4 videos) and stream into turn.items."""
        self._aborted.clear()
        with self.lock:
            self._close_dangling_function_calls()
            self.messages.append({"role": "user", "parts": _to_gemini_parts(content)})
            self.messages = trim_gemini_history(self.messages, MAX_HISTORY)

        try:
            self._run_loop(turn, model)
        except Exception as e:
            if turn.dead or self._aborted.is_set():
                return
            self.log(f"gemini error: {type(e).__name__} {e}")
            turn.ended = True
            turn.items.put(("end", {"is_error": True, "result": str(e)}))

    def _run_loop(self, turn, model):
        system_text = self.system_prompt() if callable(self.system_prompt) else (self.system_prompt or settings.prompt())
        for _ in range(12):
            if turn.dead or self._aborted.is_set():
                return
            with self.lock:
                contents = _strip_old_gemini_media(list(self.messages))
            payload = {
                "systemInstruction": {"parts": [{"text": system_text}]},
                "contents": contents,
                "tools": _gemini_tools(),
                "generationConfig": {"maxOutputTokens": MAX_TOKENS},
            }
            conn, resp = self._open(model, payload)
            self._conn = conn
            try:
                if resp.status != 200:
                    err_body = resp.read(800).decode("utf-8", "replace")
                    raise RuntimeError(f"HTTP {resp.status}: {err_body}")
                model_parts, fn_calls = self._consume_sse(resp, turn)
            finally:
                self._conn = None
                try:
                    conn.close()
                except Exception:
                    pass

            if turn.dead or self._aborted.is_set():
                return

            if model_parts:
                with self.lock:
                    self.messages.append({"role": "model", "parts": model_parts})

            if not fn_calls:
                turn.ended = True
                turn.items.put(("end", {"is_error": False, "result": ""}))
                return

            response_parts = []
            extra_media = []
            for fc in fn_calls:
                if turn.dead or self._aborted.is_set():
                    with self.lock:
                        self._close_dangling_function_calls()
                    return
                turn.in_tool = True
                turn.items.put(("tool", fc["name"]))
                res = tools.call(fc["name"], fc["args"])
                turn.in_tool = False
                if turn.dead or self._aborted.is_set():
                    with self.lock:
                        self._close_dangling_function_calls()
                    return
                texts = []
                for part in res["content"]:
                    if part.get("type") == "text":
                        texts.append(part.get("text", ""))
                    elif part.get("type") in ("image", "video"):
                        extra_media.extend(_to_gemini_parts([part]))
                fresp = {
                    "name": fc["name"],
                    "response": {"result": "\n".join(texts) or "ok", "is_error": bool(res.get("isError"))},
                }
                if fc.get("id"):
                    fresp["id"] = fc["id"]
                response_parts.append({"functionResponse": fresp})
            with self.lock:
                if turn.dead or self._aborted.is_set():
                    self._close_dangling_function_calls()
                    return
                if self.messages and self.messages[-1].get("role") == "model":
                    self.messages.append({"role": "user", "parts": response_parts + extra_media})

        turn.ended = True
        turn.items.put(("end", {"is_error": True, "result": "too many tool calls"}))

    def _consume_sse(self, resp, turn):
        text_buf = []
        fn_calls = []
        raw_parts = []
        turn.cutter = lines.Cutter()

        for evt in parse_sse_lines(resp):
            if turn.dead or self._aborted.is_set():
                break
            if "error" in evt:
                err = evt["error"]
                raise RuntimeError(f"{err.get('code', 'gemini_error')}: {err.get('message', err)}")
            cands = evt.get("candidates") or []
            if not cands:
                continue
            parts = (cands[0].get("content") or {}).get("parts") or []
            for p in parts:
                if "text" in p and p["text"] and not p.get("thought"):
                    chunk = p["text"]
                    text_buf.append(chunk)
                    for line in turn.cutter.feed(chunk):
                        if line.lstrip().startswith(">") and not turn.acting:
                            turn.acting = True
                            pc.save(acting=True)
                        turn.items.put(("line", line))
                elif "functionCall" in p:
                    fc = p["functionCall"]
                    fn_calls.append({"id": fc.get("id"), "name": fc.get("name", ""), "args": fc.get("args") or {}})
                    raw_parts.append(p)
                elif p.get("thought") or p.get("thoughtSignature"):
                    # Preserve Gemini 3.x thought/signature parts so function-call continuations validate.
                    raw_parts.append(p)

        for line in turn.cutter.flush():
            if line.lstrip().startswith(">") and not turn.acting:
                turn.acting = True
                pc.save(acting=True)
            turn.items.put(("line", line))

        model_parts = []
        if text_buf:
            model_parts.append({"text": "".join(text_buf)})
        model_parts.extend(raw_parts)
        return model_parts, fn_calls
