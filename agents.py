"""Coding-agent bridge, zero-token Claude usage probe, and error classification.

  agents.py install        merge Talkdive hooks into Claude Code, Codex and Cursor
  agents.py uninstall      remove only Talkdive's hooks, leaving others untouched
  agents.py status         show which agents have Talkdive hooks installed
  agents.py usage          print Claude subscription limits without spending tokens
  agents.py hook SRC EVT   called by an agent hook; reads stdin JSON, always fails open

When HeyClaude.py is running, a local HTTP server listens on 127.0.0.1 (port 8789 by default).
Pending permission prompts appear in the overlay as amber cards and can be answered by voice
("allow", "deny") without switching windows. If Talkdive is not running, every hook exits 0
with no output so the agent falls back to its own prompt.
"""
import hashlib, http.client, http.server, json, os, re, socketserver, subprocess, sys, threading, time
from urllib.parse import urlsplit
import overlay, settings, system

HERE = os.path.dirname(os.path.abspath(__file__))
URL_FILE = os.path.join(HERE, "agent-url.txt")
DEFAULT_PORT = int(settings.get("agent_port", 8789))
MARKER = "agents.py"

HIGH_RISK = re.compile(
    r"\brm\s+-[a-z]*r[a-z]*f|\brm\s+-[a-z]*f[a-z]*r|\bsudo\b|\bdrop\s+(?:table|database)\b|"
    r"--force\b|--no-verify\b|curl\b.+\|\s*(?:ba)?sh|\bwget\b.+\|\s*(?:ba)?sh|\bmkfs\b|\bdd\s+if=|"
    r"\b(?:del|erase)\s+/[a-z]*f|\b(?:rd|rmdir)\s+/[a-z]*s|remove-item\b.+-recurse.+-force|\bformat\s+[a-z]:",
    re.I,
)
MEDIUM_RISK = re.compile(
    r"\bgit\s+push\b|\bdeploy\b|\bpublish\b|\brm\s|\bdelete\b|\bmigrate\b|\bkill\b|\bstop-process\b|\btaskkill\b",
    re.I,
)


# ---- error classification

def classify_error(reason):
    """Turn a raw Claude/agent failure string into a kind and a short spoken sentence, or None."""
    text = str(reason or "").strip()
    if not text:
        return None
    low = text.lower()
    if re.search(r"quota|usage limit|session limit|rate.?limit|\b429\b", low):
        return {"kind": "quota", "retryable": True,
                "spoken": "You've hit your Claude limit. Try again after it resets."}
    if re.search(r"overloaded|\b529\b|\b50[0234]\b|api error", low):
        return {"kind": "overloaded", "retryable": True,
                "spoken": "Claude is overloaded right now. Try again in a moment."}
    if re.search(r"not logged in|unauthorized|\b401\b|authentication|sign in|login required", low):
        return {"kind": "auth", "retryable": False,
                "spoken": "Claude isn't signed in. Run claude auth login."}
    if re.search(r"network|econn|etimedout|\btimeout\b|socket|fetch failed|enotfound|dns|offline", low):
        return {"kind": "network", "retryable": True,
                "spoken": "I couldn't reach Claude. Check your internet connection."}
    if re.search(r"abort|interrupt|cancel|sigint|sigterm|ctrl-?c|user (?:stopped|cancel)", low):
        return {"kind": "interrupted", "retryable": False, "spoken": "Stopped."}
    if re.search(r"error|fail|exception|crash|denied", low):
        return {"kind": "error", "retryable": False, "spoken": "Sorry, that didn't work."}
    return None


def spoken_error(reason):
    hit = classify_error(reason)
    return hit["spoken"] if hit else "Sorry, that didn't work."


# ---- zero-token Claude subscription usage probe

def _pct(value):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return max(0, min(100, round(n)))


def _epoch(value):
    if isinstance(value, (int, float)) and value > 0:
        return round(value / 1000 if value > 1e12 else value)
    if isinstance(value, str):
        try:
            from datetime import datetime
            return round(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return None
    return None


def parse_claude_usage(response):
    """Parse Claude Code's get_usage control_response payload into a clean dict."""
    if not isinstance(response, dict):
        return {"unavailable": "no_response"}
    if not response.get("rate_limits_available") or not response.get("rate_limits"):
        return {"unavailable": "no_limits" if response.get("subscription_type") else "not_logged_in"}
    limits = response["rate_limits"]
    windows = []
    for key, kind, minutes in (("five_hour", "short", 300), ("seven_day", "weekly", 10080)):
        cand = limits.get(key)
        if not isinstance(cand, dict):
            continue
        used = _pct(cand.get("utilization") if cand.get("utilization") is not None else cand.get("used_percentage"))
        if used is None:
            continue
        item = {"kind": kind, "used_percent": used, "window_minutes": minutes}
        resets = _epoch(cand.get("resets_at"))
        if resets:
            item["resets_at"] = resets
        windows.append(item)
    if not windows:
        return {"unavailable": "no_limits"}
    plan = str(response.get("subscription_type") or "").strip()[:32]
    out = {"provider": "claude", "windows": windows}
    if plan:
        out["plan"] = plan
    return {"usage": out}


def _until_words(epoch, now=None):
    secs = max(0, round(epoch - (time.time() if now is None else now)))
    if secs < 120:
        return "soon"
    mins = secs // 60
    if mins < 60:
        return f"in {mins} minutes"
    hours = round(mins / 60)
    if hours < 36:
        return f"in {hours} hour" + ("" if hours == 1 else "s")
    days = round(hours / 24)
    return f"in {days} day" + ("" if days == 1 else "s")


def format_usage(parsed, now=None):
    """One short spoken sentence describing Claude plan limits."""
    if not isinstance(parsed, dict) or "usage" not in parsed:
        reason = (parsed or {}).get("unavailable", "unknown")
        if reason == "api_key_mode":
            return "You're using an Anthropic API key, so there are no subscription window limits."
        if reason == "gemini_mode":
            return "You're using a Gemini API key, so there are no Claude subscription limits."
        if reason == "not_logged_in":
            return "Claude isn't signed in to a subscription account."
        if reason == "no_limits":
            return "Your Claude account doesn't report usage limits."
        if reason == "not_installed":
            return "Claude Code isn't installed."
        return "I couldn't check your Claude usage right now."
    parts = []
    for w in parsed["usage"]["windows"]:
        label = "five hour" if w["kind"] == "short" else "weekly"
        bit = f"{w['used_percent']} percent of your {label} limit"
        if w.get("resets_at"):
            bit += f", resetting {_until_words(w['resets_at'], now)}"
        parts.append(bit)
    return "You've used " + " and ".join(parts) + "."


def probe_claude_usage(claude_bin=None, config_dir=None, timeout=15):
    """Query Claude Code's plan limits with zero tokens and no persisted session."""
    binary = claude_bin or settings.path("claude", system.CLAUDE)
    if not binary or not os.path.exists(binary):
        return {"unavailable": "not_installed"}
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
    acct = config_dir if config_dir is not None else settings.path("claude_config_dir")
    if acct:
        env["CLAUDE_CONFIG_DIR"] = acct
    env["CLAUDE_CODE_ENTRYPOINT"] = "talkdive-usage"
    args = [binary, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence"]
    flags = getattr(system, "NO_WINDOW", 0)
    proc = None
    try:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace", env=env, creationflags=flags)
        proc.stdin.write(json.dumps({"type": "control_request", "request_id": "talkdive-usage",
                                     "request": {"subtype": "get_usage"}}) + "\n")
        proc.stdin.flush()
        result = [None]

        def read_loop():
            for line in proc.stdout:
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                if m.get("type") == "control_response":
                    resp = m.get("response") or {}
                    result[0] = parse_claude_usage(resp.get("response")) if resp.get("subtype") == "success" else {"unavailable": "error"}
                    return

        t = threading.Thread(target=read_loop, daemon=True)
        t.start()
        t.join(timeout)
        return result[0] or {"unavailable": "timeout"}
    except OSError:
        return {"unavailable": "spawn_failed"}
    finally:
        if proc:
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.terminate()
            except OSError:
                pass


# ---- tool fingerprinting and risk classification

def tool_fingerprint(tool_name, tool_input):
    """Stable hash of (tool_name, tool_input) so PermissionRequest matches PostToolUse."""
    try:
        canonical = json.dumps([str(tool_name or ""), tool_input or {}], sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
    except (TypeError, ValueError):
        return None


def preview_tool(tool_name, tool_input):
    """Short human-readable summary of a tool call for the overlay and voice readout."""
    name = str(tool_name or "tool")
    inp = tool_input if isinstance(tool_input, dict) else {}
    for key in ("command", "cmd", "file_path", "path", "pattern", "url", "query", "description"):
        val = inp.get(key)
        if isinstance(val, str) and val.strip():
            short = " ".join(val.split())
            if len(short) > 90:
                short = short[:87] + "..."
            return f"{name}: {short}"
    return name


def risk_level(text):
    s = str(text or "")
    if HIGH_RISK.search(s):
        return "high"
    if MEDIUM_RISK.search(s):
        return "medium"
    return "low"


# ---- in-memory agent & permission store

class Store:
    """Tracks live coding-agent sessions and pending permission prompts."""

    def __init__(self, notify=None, log=lambda m: None, speak=None):
        self.lock = threading.RLock()
        self.sessions = {}   # agent_id -> dict
        self.pending = {}    # request_id -> dict(event, decision, ...)
        self.order = []      # request_ids in arrival order
        self.notify = notify or overlay.show
        self.log = log
        self._speak_fn = speak

    def _maybe_speak(self, level, text):
        """Optional spoken readback ('ask' speaks permissions/errors; 'all' also speaks completions)."""
        mode = str(settings.get("agent_speak") or "off").lower()
        if mode in ("false", "off", "0", "none", ""):
            return
        if mode == "ask" and level != "ask":
            return
        if self._speak_fn is not None:
            self._speak_fn(text)
            return
        def _go():
            try:
                import callcheck, pc
                if callcheck.is_call_active():
                    return
                pc.say(text)
            except Exception as e:
                self.log(f"agent speak failed: {type(e).__name__} {e}")
        threading.Thread(target=_go, daemon=True).start()

    def _auto_allowed(self, tool_name, preview, risk):
        if risk == "high":
            return False
        rules = settings.get("agent_auto_approve") or []
        for pat in rules:
            try:
                if re.search(pat, preview, re.I) or re.fullmatch(pat, tool_name, re.I):
                    return True
            except re.error:
                continue
        return False

    def _release_matching(self, agent_id=None, fingerprint=None, reason="external"):
        released = []
        with self.lock:
            for rid in list(self.order):
                gate = self.pending.get(rid)
                if not gate:
                    continue
                hit = (fingerprint and gate.get("fingerprint") == fingerprint and
                       (not agent_id or gate["agent_id"] == agent_id))
                if not hit and agent_id and fingerprint is None and gate["agent_id"] == agent_id:
                    hit = True
                if hit:
                    gate["decision"] = reason
                    gate["event"].set()
                    self.pending.pop(rid, None)
                    self.order.remove(rid)
                    released.append(rid)
        if released:
            self._refresh_overlay()
        return released

    def _refresh_overlay(self):
        with self.lock:
            if self.order:
                gate = self.pending[self.order[-1]]
                tag = "HIGH RISK · " if gate["risk"] == "high" else ""
                self.notify("ask", f"{tag}{gate['agent']} · {gate['project']}: {gate['preview']}")
                return
        # Nothing pending: let the normal session overlay manage itself.

    def on_event(self, evt):
        agent_id = str(evt.get("agent_id") or evt.get("session_id") or "unknown")
        source = str(evt.get("source") or "agent")
        project = str(evt.get("project") or "project")
        event_name = str(evt.get("event") or "")
        tool_name = str(evt.get("tool_name") or "")
        tool_input = evt.get("tool_input") or {}
        fp = evt.get("fingerprint") or (tool_fingerprint(tool_name, tool_input) if tool_name else None)
        now = time.time()

        with self.lock:
            card = self.sessions.setdefault(agent_id, {
                "agent_id": agent_id, "source": source, "project": project,
                "status": "running", "detail": "", "updated": now,
            })
            card["project"] = project or card["project"]
            card["updated"] = now

            if event_name in ("PostToolUse", "PostToolUseFailure", "PermissionDenied", "afterShellExecution", "afterMCPExecution"):
                self._release_matching(agent_id=agent_id, fingerprint=fp)
                card["status"] = "running"
                card["detail"] = f"Ran {tool_name}" if tool_name else "Working"
            elif event_name in ("PreToolUse", "UserPromptSubmit", "SessionStart", "beforeSubmitPrompt", "beforeShellExecution", "preToolUse"):
                card["status"] = "running"
                card["detail"] = preview_tool(tool_name, tool_input) if tool_name else "Working"
            elif event_name in ("Stop", "SessionEnd", "stop"):
                self._release_matching(agent_id=agent_id)
                err = classify_error(evt.get("reason") or evt.get("error"))
                if err and err["kind"] != "interrupted":
                    card["status"] = "failed"
                    card["detail"] = err["spoken"]
                    self.notify("ask", f"{source} · {project}: {err['spoken']}")
                    self._maybe_speak("ask", f"{source} in {project} stopped. {err['spoken']}")
                else:
                    card["status"] = "done"
                    card["detail"] = "Finished"
                    self.notify("done", f"{source} · {project} finished")
                    self._maybe_speak("done", f"{source} in {project} finished.")
            elif event_name == "Notification":
                msg = str(evt.get("message") or "").strip()
                if msg:
                    card["detail"] = msg[:100]
                    self.notify("ask", f"{source} · {project}: {msg[:120]}")
        return {"ok": True}

    def wait_permission(self, req, timeout=1700):
        agent_id = str(req.get("agent_id") or req.get("session_id") or "unknown")
        source = str(req.get("source") or "agent")
        project = str(req.get("project") or "project")
        tool_name = str(req.get("tool_name") or "tool")
        tool_input = req.get("tool_input") or {}
        preview = str(req.get("preview") or preview_tool(tool_name, tool_input))
        fp = req.get("fingerprint") or tool_fingerprint(tool_name, tool_input)
        risk = risk_level(preview)

        if self._auto_allowed(tool_name, preview, risk):
            self.log(f"agent bridge: auto-approved {source} ({project}): {preview}")
            return {"decision": "allow", "auto": True}

        rid = str(req.get("request_id") or f"{int(time.time()*1000)}-{len(self.order)}")
        gate = {
            "request_id": rid, "agent_id": agent_id, "agent": source, "project": project,
            "tool_name": tool_name, "preview": preview, "fingerprint": fp, "risk": risk,
            "event": threading.Event(), "decision": None, "at": time.time(),
        }
        with self.lock:
            self.pending[rid] = gate
            self.order.append(rid)
            self.sessions[agent_id] = {
                "agent_id": agent_id, "source": source, "project": project,
                "status": "waiting", "detail": preview, "updated": time.time(),
            }
        self._refresh_overlay()
        prefix = "High risk. " if risk == "high" else ""
        self._maybe_speak("ask", f"{prefix}{source} in {project} wants to run {tool_name}.")
        self.log(f"agent bridge: permission requested [{risk}] {source} ({project}): {preview}")

        gate["event"].wait(timeout)
        with self.lock:
            self.pending.pop(rid, None)
            if rid in self.order:
                self.order.remove(rid)
        decision = gate["decision"]
        if decision in ("allow", "deny"):
            return {"decision": decision}
        return {"decision": "fallback"}

    def has_pending(self):
        with self.lock:
            return bool(self.order)

    def decide(self, decision, request_id=None):
        """Approve or deny the latest pending agent permission. Returns spoken confirmation or None."""
        if decision not in ("allow", "deny"):
            return None
        with self.lock:
            rid = request_id if request_id in self.pending else (self.order[-1] if self.order else None)
            if not rid:
                return None
            gate = self.pending.pop(rid)
            self.order.remove(rid)
            gate["decision"] = decision
            gate["event"].set()
            card = self.sessions.get(gate["agent_id"])
            if card:
                card["status"] = "running" if decision == "allow" else "denied"
                card["updated"] = time.time()
        verb = "Allowed" if decision == "allow" else "Denied"
        self.log(f"agent bridge: {verb.lower()} {gate['agent']} ({gate['project']}): {gate['preview']}")
        if self.has_pending():
            self._refresh_overlay()
        else:
            self.notify("done", f"{verb}: {gate['agent']} · {gate['project']}")
        return f"{verb} {gate['agent']} in {gate['project']}."

    def summary(self):
        """Crisp spoken summary of pending, running, and recently finished agents."""
        now = time.time()
        with self.lock:
            waiting = [self.pending[rid] for rid in self.order if rid in self.pending]
            active = [c for c in self.sessions.values() if c["status"] == "running" and now - c["updated"] < 300]
            done = [c for c in self.sessions.values() if c["status"] == "done" and now - c["updated"] < 600]
        bits = []
        for g in waiting[:2]:
            bits.append(f"{g['agent']} in {g['project']} is waiting to {g['preview']}")
        if active:
            names = ", ".join(f"{c['source']} in {c['project']}" for c in active[:3])
            bits.append(f"{names} {'is' if len(active) == 1 else 'are'} working")
        if done and not waiting:
            names = ", ".join(f"{c['source']} in {c['project']}" for c in done[:2])
            bits.append(f"{names} finished")
        if not bits:
            return "No coding agents are active right now."
        return ". ".join(bits) + "."


# ---- local HTTP server

_store = None
_server = None
_url = None


class _ThreadingServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def server_bind(self):
        # Skip HTTPServer.server_bind()'s socket.getfqdn(), which triggers macOS's
        # Local Network permission prompt via mDNS/reverse DNS on macOS 15+.
        socketserver.TCPServer.server_bind(self)
        self.server_name = "127.0.0.1"
        self.server_port = self.server_address[1]


def _make_handler(store):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _json(self, code, payload):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 2_000_000:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8", "replace"))

        def do_GET(self):
            if self.path == "/state":
                with store.lock:
                    self._json(200, {
                        "pending": [
                            {k: v for k, v in store.pending[r].items() if k != "event"}
                            for r in store.order if r in store.pending
                        ],
                        "sessions": list(store.sessions.values()),
                    })
                return
            self._json(404, {"error": "not_found"})

        def do_POST(self):
            try:
                body = self._read_json()
            except ValueError:
                return self._json(400, {"error": "bad_json"})
            if self.path == "/event":
                return self._json(200, store.on_event(body))
            if self.path == "/permission":
                timeout = min(1750, max(1, float(body.get("timeout", 1700))))
                return self._json(200, store.wait_permission(body, timeout=timeout))
            if self.path == "/decision":
                spoken = store.decide(body.get("decision"), body.get("request_id"))
                return self._json(200, {"ok": bool(spoken), "spoken": spoken})
            self._json(404, {"error": "not_found"})

    return Handler


def start_server(log=lambda m: None, port=None, notify=None, write_url=True):
    """Start the background agent-hook bridge on 127.0.0.1. Returns its URL."""
    global _store, _server, _url
    if _server is not None:
        return _url
    _store = Store(notify=notify or overlay.show, log=log)
    want = DEFAULT_PORT if port is None else port
    try:
        srv = _ThreadingServer(("127.0.0.1", want), _make_handler(_store))
    except OSError:
        srv = _ThreadingServer(("127.0.0.1", 0), _make_handler(_store))
    _server = srv
    _url = f"http://127.0.0.1:{srv.server_address[1]}"
    if write_url:
        try:
            with open(URL_FILE, "w", encoding="utf-8") as f:
                f.write(_url)
        except OSError:
            pass
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"agent bridge listening on {_url}")
    return _url


def stop_server():
    global _server, _store, _url
    if _server:
        _server.shutdown()
        _server.server_close()
    _server = _store = _url = None


def store():
    return _store


def daemon_url():
    explicit = os.environ.get("TALKDIVE_AGENT_URL")
    if explicit:
        return explicit.rstrip("/")
    try:
        with open(URL_FILE, encoding="utf-8") as f:
            u = f.read().strip()
        if re.fullmatch(r"http://127\.0\.0\.1:\d{2,5}", u):
            return u
    except OSError:
        pass
    return f"http://127.0.0.1:{DEFAULT_PORT}"


# ---- hook adapter (fail-open CLI invoked by Claude Code / Codex / Cursor)

def _post(url, payload, timeout):
    parts = urlsplit(url)
    body = json.dumps(payload).encode("utf-8")
    conn = http.client.HTTPConnection(parts.hostname or "127.0.0.1", parts.port or DEFAULT_PORT, timeout=timeout)
    try:
        conn.request("POST", parts.path or "/", body=body, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        return json.loads(resp.read().decode("utf-8", "replace"))
    finally:
        conn.close()


def _project_name(cwd):
    if not cwd:
        return "workspace"
    return os.path.basename(os.path.normpath(str(cwd))) or "workspace"


def normalize_hook_payload(source, event, raw):
    """Map Claude Code, Codex, or Cursor hook stdin JSON onto one normalized dict."""
    raw = raw if isinstance(raw, dict) else {}
    sid = raw.get("session_id") or raw.get("conversation_id") or raw.get("thread_id") or "default"
    cwd = raw.get("cwd") or raw.get("workspace") or raw.get("workspace_roots", [None])[0] if isinstance(raw.get("workspace_roots"), list) else raw.get("cwd")
    tool_name = raw.get("tool_name") or raw.get("tool") or ("Bash" if "command" in raw else "")
    tool_input = raw.get("tool_input") if isinstance(raw.get("tool_input"), dict) else (
        {"command": raw["command"]} if isinstance(raw.get("command"), str) else {}
    )
    return {
        "source": source,
        "agent_id": f"{source}:{sid}",
        "session_id": str(sid),
        "event": event,
        "project": _project_name(cwd),
        "cwd": cwd,
        "tool_name": str(tool_name),
        "tool_input": tool_input,
        "preview": preview_tool(tool_name, tool_input) if tool_name else "",
        "fingerprint": tool_fingerprint(tool_name, tool_input) if tool_name else None,
        "reason": raw.get("stop_reason") or raw.get("reason") or raw.get("error") or "",
        "message": raw.get("message") or raw.get("title") or "",
    }


def format_permission_reply(source, decision):
    """Format an allow/deny decision for Claude Code or Codex hook stdout."""
    if decision not in ("allow", "deny"):
        return None
    if source == "claude":
        return {"hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": {"behavior": decision},
        }}
    if source == "codex":
        return {"decision": decision}
    return None


def run_hook(source, event):
    """Read stdin JSON, forward to local Talkdive bridge, emit decision if gated. Always exits 0."""
    try:
        raw_text = sys.stdin.read() if not sys.stdin.isatty() else ""
        raw = json.loads(raw_text) if raw_text.strip() else {}
    except Exception:
        raw = {}
    payload = normalize_hook_payload(source, event, raw)
    base = daemon_url()
    try:
        if event == "PermissionRequest" and source in ("claude", "codex"):
            res = _post(base + "/permission", payload, timeout=1750)
            reply = format_permission_reply(source, res.get("decision"))
            if reply:
                sys.stdout.write(json.dumps(reply) + "\n")
                sys.stdout.flush()
        else:
            _post(base + "/event", payload, timeout=1.5)
    except Exception:
        pass  # Fail open: never block or crash the host coding agent.


# ---- idempotent hook installer (pure merge + disk wrapper)

def is_ours_command(command):
    s = str(command or "")
    return MARKER in s and " hook " in s


def is_ours_handler(handler):
    if not isinstance(handler, dict):
        return False
    if isinstance(handler.get("command"), str) and not isinstance(handler.get("hooks"), list):
        return is_ours_command(handler["command"])
    hooks = handler.get("hooks")
    return isinstance(hooks, list) and bool(hooks) and all(is_ours_command(h.get("command") if isinstance(h, dict) else "") for h in hooks)


def _quote(path):
    return f'"{path}"' if " " in path else path


def hook_command(python_exe, script_path, source, event):
    return f"{_quote(python_exe)} {_quote(script_path)} hook {source} {event}"


def claude_hook_entries(python_exe, script_path):
    cmd = lambda ev, to=10: {"type": "command", "command": hook_command(python_exe, script_path, "claude", ev), "timeout": to}
    return {
        "UserPromptSubmit": [{"hooks": [cmd("UserPromptSubmit")]}],
        "PreToolUse": [{"matcher": "*", "hooks": [cmd("PreToolUse")]}],
        "PostToolUse": [{"matcher": "*", "hooks": [cmd("PostToolUse")]}],
        "PostToolUseFailure": [{"matcher": "*", "hooks": [cmd("PostToolUseFailure")]}],
        "PermissionDenied": [{"matcher": "*", "hooks": [cmd("PermissionDenied")]}],
        "PermissionRequest": [{"matcher": "*", "hooks": [cmd("PermissionRequest", 1800)]}],
        "Notification": [{"matcher": "idle_prompt|permission_prompt", "hooks": [cmd("Notification")]}],
        "Stop": [{"hooks": [cmd("Stop")]}],
    }


def codex_hook_entries(python_exe, script_path):
    cmd = lambda ev, to=10: {"type": "command", "command": hook_command(python_exe, script_path, "codex", ev), "timeout": to}
    return {
        "SessionStart": [{"hooks": [cmd("SessionStart")]}],
        "SessionEnd": [{"hooks": [cmd("SessionEnd")]}],
        "UserPromptSubmit": [{"hooks": [cmd("UserPromptSubmit")]}],
        "PreToolUse": [{"matcher": "*", "hooks": [cmd("PreToolUse")]}],
        "PostToolUse": [{"matcher": "*", "hooks": [cmd("PostToolUse")]}],
        "PermissionRequest": [{"matcher": "*", "hooks": [cmd("PermissionRequest", 1800)]}],
        "Stop": [{"hooks": [cmd("Stop")]}],
    }


def cursor_hook_entries(python_exe, script_path):
    c = lambda ev: {"command": hook_command(python_exe, script_path, "cursor", ev)}
    return {ev: [c(ev)] for ev in (
        "beforeSubmitPrompt", "beforeShellExecution", "beforeMCPExecution",
        "preToolUse", "postToolUse", "postToolUseFailure",
        "afterShellExecution", "afterMCPExecution", "stop",
    )}


def merge_hooks(config, entries):
    """Idempotently replace only Talkdive's hook handlers while preserving all other config."""
    next_cfg = json.loads(json.dumps(config)) if isinstance(config, dict) else {}
    hooks = next_cfg.get("hooks") if isinstance(next_cfg.get("hooks"), dict) else {}
    for ev in list(hooks):
        if not isinstance(hooks[ev], list):
            continue
        kept = [h for h in hooks[ev] if not is_ours_handler(h)]
        if kept:
            hooks[ev] = kept
        else:
            del hooks[ev]
    for ev, handlers in entries.items():
        existing = hooks.get(ev) if isinstance(hooks.get(ev), list) else []
        hooks[ev] = [*existing, *handlers]
    next_cfg["hooks"] = hooks
    return next_cfg


def strip_our_hooks(config):
    """Remove only Talkdive's hook handlers."""
    next_cfg = json.loads(json.dumps(config)) if isinstance(config, dict) else {}
    hooks = next_cfg.get("hooks") if isinstance(next_cfg.get("hooks"), dict) else None
    if not hooks:
        return next_cfg
    for ev in list(hooks):
        if not isinstance(hooks[ev], list):
            continue
        kept = [h for h in hooks[ev] if not is_ours_handler(h)]
        if kept:
            hooks[ev] = kept
        else:
            del hooks[ev]
    if not hooks:
        next_cfg.pop("hooks", None)
    return next_cfg


def _targets(home=None):
    h = home or os.path.expanduser("~")
    codex_home = os.environ.get("CODEX_HOME") or os.path.join(h, ".codex")
    return {
        "claude": (os.path.join(h, ".claude", "settings.json"), claude_hook_entries),
        "codex": (os.path.join(codex_home, "hooks.json"), codex_hook_entries),
        "cursor": (os.path.join(h, ".cursor", "hooks.json"), cursor_hook_entries),
    }


def _read_json_file(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write_json_file(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".talkdive.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def install_hooks(only=None, home=None):
    py = sys.executable.replace("pythonw.exe", "python.exe")
    script = os.path.abspath(__file__)
    done = {}
    for name, (path, builder) in _targets(home).items():
        if only and name not in only:
            continue
        if not os.path.isdir(os.path.dirname(path)) and not only:
            continue
        cfg = _read_json_file(path)
        if name == "cursor" and "version" not in cfg:
            cfg["version"] = 1
        _write_json_file(path, merge_hooks(cfg, builder(py, script)))
        done[name] = path
    return done


def uninstall_hooks(only=None, home=None):
    done = {}
    for name, (path, _) in _targets(home).items():
        if only and name not in only or not os.path.exists(path):
            continue
        _write_json_file(path, strip_our_hooks(_read_json_file(path)))
        done[name] = path
    return done


def hook_status(home=None):
    out = {}
    for name, (path, _) in _targets(home).items():
        cfg = _read_json_file(path) if os.path.exists(path) else {}
        hooks = cfg.get("hooks") if isinstance(cfg.get("hooks"), dict) else {}
        installed = any(is_ours_handler(h) for hs in hooks.values() if isinstance(hs, list) for h in hs)
        out[name] = {"path": path, "dir_exists": os.path.isdir(os.path.dirname(path)), "installed": installed}
    return out


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "hook" and len(sys.argv) >= 4:
        run_hook(sys.argv[2], sys.argv[3])
    elif cmd == "install":
        res = install_hooks(sys.argv[2:] or None)
        print("Installed:", json.dumps(res, indent=2))
    elif cmd == "uninstall":
        res = uninstall_hooks(sys.argv[2:] or None)
        print("Uninstalled:", json.dumps(res, indent=2))
    elif cmd == "usage":
        parsed = probe_claude_usage()
        print(format_usage(parsed))
        print(json.dumps(parsed, indent=2))
    else:
        print(json.dumps(hook_status(), indent=2))
