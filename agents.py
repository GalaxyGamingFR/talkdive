"""Coding-agent bridge, zero-token Claude usage probe, and error classification.

  agents.py install        merge Talkdive hooks into Claude Code, Codex and Cursor
  agents.py uninstall      remove only Talkdive's hooks, leaving others untouched
  agents.py status         show which agents have Talkdive hooks installed
  agents.py usage          print Claude subscription limits without spending tokens
  agents.py hook SRC EVT   called by an agent hook; reads stdin JSON, always fails open

When HeyClaude.py is running, a local HTTP server listens on 127.0.0.1 (port 8789 by default),
authenticated by a per-session secret token and strict Host/Origin/Content-Type checks.
Pending Claude Code (and Codex, once trusted) permission prompts appear in the overlay as amber
cards and can be answered by voice ("allow", "deny") without switching windows. Cursor hooks
provide live status and completion notifications. If Talkdive is not running, every hook exits 0
quickly with no output so the host agent falls back to its own prompt.
"""
import atexit, hashlib, hmac, http.client, http.server, json, os, re, secrets, socketserver, subprocess, sys, threading, time
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
BRIDGE_FILE = os.path.join(HERE, "agent-bridge.json")
LEGACY_URL_FILE = os.path.join(HERE, "agent-url.txt")
MARKER = "agents.py"

# Lazy accessors so `agents.py hook SRC EVT` stays pure-stdlib and exits in <50 ms when Talkdive is off.
def _settings():
    import settings
    return settings


def _system():
    import system
    return system


def _overlay():
    import overlay
    return overlay


def _default_port():
    try:
        return int(_settings().get("agent_port", 8789))
    except Exception:
        return 8789


HIGH_RISK = re.compile(
    r"(?:"
    # rm with recursive + force in any order (short or long flags)
    r"\brm\b(?=[^\n;&|]*(?:\s-[a-z]*r|\s--recursive\b))(?=[^\n;&|]*(?:\s-[a-z]*f|\s--force\b))"
    # git push (even after `git -C /path ...`) with -f, -uf, --force, --force-with-lease, or +refspec
    r"|\bgit\b[^\n;&|]*\bpush\b[^\n;&|]*(?:\s-[a-z]*f[a-z]*\b|\s--force(?:-with-lease)?\b|\s\+[^\s]+)"
    # git reset ... --hard (any order of args)
    r"|\bgit\b[^\n;&|]*\breset\b[^\n;&|]*\s--hard\b"
    # git clean with -f (e.g. -fdx) or --force
    r"|\bgit\b[^\n;&|]*\bclean\b[^\n;&|]*(?:\s-[a-z]*f[a-z]*\b|\s--force\b)"
    # PowerShell Remove-Item / ri / del / erase / rm with -r/-re/-recurse and -f/-fo/-force in any order
    r"|\b(?:remove-item|ri|rm|del|erase)\b(?=[^\n;&|]*\s-(?:r|re|rec|recu|recur|recurs|recurse)\b)(?=[^\n;&|]*\s-(?:f|fo|for|forc|force)\b)"
    # Windows cmd del/erase/rd/rmdir destructive switches
    r"|\b(?:del|erase)\b[^\n;&|]*(?:/[a-z]*f\b|(?=[^\n;&|]*/[a-z]*q\b)(?=[^\n;&|]*/[a-z]*s\b))"
    r"|\b(?:rd|rmdir)\b[^\n;&|]*/[a-z]*s\b"
    # Remote script execution (curl/wget | sh, bash <(curl ...), irm/iwr | iex)
    r"|\b(?:curl|wget)\b[^\n]*\|\s*(?:ba|z|da)?sh\b"
    r"|\b(?:ba|z|da)?sh\b[^\n]*<\(\s*(?:curl|wget)\b"
    r"|\b(?:irm|iwr|invoke-restmethod|invoke-webrequest)\b[^\n]*\|\s*(?:iex|invoke-expression)\b"
    # Privilege escalation, DB drops, disk wipes, hook bypass
    r"|\bsudo\b"
    r"|\bdrop\s+(?:table|database)\b"
    r"|--no-verify\b"
    r"|\bmkfs(?:\.\w+)?\b"
    r"|\bdd\s+if="
    r"|\bformat\s+[a-z]:"
    r")",
    re.I,
)
MEDIUM_RISK = re.compile(
    r"\bgit\s+push\b|\bdeploy\b|\bpublish\b|\brm\s|\bdelete\b|\bmigrate\b|\bkill\b|\bstop-process\b|\btaskkill\b",
    re.I,
)


# ---- error classification

def classify_error(reason, provider="claude_cli"):
    """Turn a raw API/agent failure string into a kind and a short spoken sentence, or None."""
    text = str(reason or "").strip()
    if not text:
        return None
    low = text.lower()
    is_gemini = provider == "gemini"
    is_anthropic_key = provider == "anthropic"
    name = "Gemini" if is_gemini else "Claude"
    if re.search(r"credit balance|insufficient.?credit|insufficient_quota|billing|payment required|\b402\b", low):
        return {"kind": "billing", "retryable": False,
                "spoken": f"Your {name} API account is out of credits. Check your billing settings."}
    if re.search(r"quota|usage limit|session limit|rate.?limit|resource_exhausted|\b429\b", low):
        spoken = ("You've hit your Gemini rate limit. Try again in a moment." if is_gemini
                  else "You've hit your Anthropic API rate limit. Try again in a moment." if is_anthropic_key
                  else "You've hit your Claude limit. Try again after it resets.")
        return {"kind": "quota", "retryable": True, "spoken": spoken}
    if re.search(r"overloaded|\b529\b|\b50[0234]\b|unavailable|api error", low):
        return {"kind": "overloaded", "retryable": True,
                "spoken": f"{name} is overloaded right now. Try again in a moment."}
    if re.search(r"not logged in|unauthorized|invalid.?api.?key|api_key_invalid|permission_denied|\b401\b|\b403\b|authentication|sign in|login required", low):
        spoken = ("Your Gemini API key was rejected. Check your dot env or settings file." if is_gemini
                  else "Your Anthropic API key was rejected. Check your dot env or settings file." if is_anthropic_key
                  else "Claude isn't signed in. Run claude auth login.")
        return {"kind": "auth", "retryable": False, "spoken": spoken}
    if re.search(r"network|econn|etimedout|timed ?out|\btimeout\b|socket|fetch failed|enotfound|gaierror|connection refused|winerror|unreachable|dns|offline", low):
        return {"kind": "network", "retryable": True,
                "spoken": f"I couldn't reach {name}. Check your internet connection."}
    if re.search(r"abort|interrupt|cancel|sigint|sigterm|ctrl-?c|user (?:stopped|cancel)", low):
        return {"kind": "interrupted", "retryable": False, "spoken": "Stopped."}
    if re.search(r"error|fail|exception|crash|denied", low):
        return {"kind": "error", "retryable": False, "spoken": "Sorry, that didn't work."}
    return None


def spoken_error(reason, provider="claude_cli"):
    hit = classify_error(reason, provider=provider)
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
    settings, system = _settings(), _system()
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


def full_tool_text(tool_name, tool_input, include_description=True):
    """Full untruncated text of ALL tool_input fields (never truncated, catches custom MCP keys too)."""
    name = str(tool_name or "tool")
    if isinstance(tool_input, dict):
        filtered = {k: v for k, v in tool_input.items() if include_description or str(k).lower() != "description"}
        if not filtered:
            return name
        parts = []
        for k, v in sorted(filtered.items()):
            if isinstance(v, str) and v.strip():
                parts.append(v)
            elif v is not None:
                try:
                    parts.append(json.dumps(v, sort_keys=True))
                except (TypeError, ValueError):
                    parts.append(str(v))
        return f"{name}: " + " ".join(parts)
    if isinstance(tool_input, str) and tool_input.strip():
        return f"{name}: {tool_input}"
    return name


def preview_tool(tool_name, tool_input):
    """Short human-readable summary of a tool call for the overlay, surfacing any high-risk tail."""
    name = str(tool_name or "tool")
    inp = tool_input if isinstance(tool_input, dict) else {}
    for key in ("command", "cmd", "file_path", "path", "pattern", "url", "query", "description"):
        val = inp.get(key)
        if isinstance(val, str) and val.strip():
            short = " ".join(val.split())
            if len(short) <= 90:
                return f"{name}: {short}"
            m = HIGH_RISK.search(short)
            if m and m.start() >= 60:
                tail = short[max(0, m.start() - 10):m.end() + 28]
                return f"{name}: {short[:36]}... {tail}"
            return f"{name}: {short[:87]}..."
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
        self.notify = notify or _overlay().show
        self.log = log
        self._speak_fn = speak

    def _maybe_speak(self, level, text):
        """Optional spoken readback ('ask' speaks permissions/errors; 'all' also speaks completions)."""
        mode = str(_settings().get("agent_speak") or "off").lower()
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

    def _auto_allowed(self, tool_name, full_text, risk):
        if risk == "high":
            return False
        rules = _settings().get("agent_auto_approve") or []
        for pat in rules:
            try:
                if re.search(pat, full_text, re.I) or re.fullmatch(pat, tool_name, re.I):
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
        full_text = full_tool_text(tool_name, tool_input, include_description=True)
        match_text = full_tool_text(tool_name, tool_input, include_description=False)
        preview = str(req.get("preview") or preview_tool(tool_name, tool_input))
        fp = req.get("fingerprint") or tool_fingerprint(tool_name, tool_input)
        # Always score risk on the FULL untruncated tool_input (every key!) plus preview.
        risk = risk_level(full_text + "\n" + preview)

        # Auto-approve rules match ONLY executable tool inputs (never `description`).
        if self._auto_allowed(tool_name, match_text, risk):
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

    def top_request_id(self):
        """ID of the permission request currently displayed on screen, or None."""
        with self.lock:
            return self.order[-1] if self.order else None

    def decide(self, decision, request_id=None, strict=False):
        """Approve or deny a pending agent permission.

        When strict=True and a newer request replaced `request_id` while the user was speaking,
        refuse to blindly approve the new one and prompt the user to look again.
        """
        if decision not in ("allow", "deny"):
            return None
        with self.lock:
            if not self.order:
                return None
            if strict and request_id and self.order[-1] != request_id:
                self._refresh_overlay()
                return "A new request arrived. Check the screen and say allow or deny again."
            rid = request_id if request_id in self.pending else self.order[-1]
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


# ---- authenticated local HTTP server (loopback only, Host/Origin/Token checked)

_store = None
_server = None
_url = None
_token = None


class _ThreadingServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    # Disable SO_REUSEADDR on Windows so another local process cannot share-bind the bridge port.
    allow_reuse_address = (os.name != "nt")

    def server_bind(self):
        # Skip HTTPServer.server_bind()'s socket.getfqdn(), which triggers macOS's
        # Local Network permission prompt via mDNS/reverse DNS on macOS 15+.
        socketserver.TCPServer.server_bind(self)
        self.server_name = "127.0.0.1"
        self.server_port = self.server_address[1]


def _make_handler(store, expected_token, expected_port):
    allowed_hosts = {f"127.0.0.1:{expected_port}", f"localhost:{expected_port}", "127.0.0.1", "localhost"}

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

        def _authorized(self, is_post=False):
            # Reject cross-origin browser requests (browsers always send Origin on cross-origin POST).
            if self.headers.get("Origin"):
                self._json(403, {"error": "origin_rejected"})
                return False
            host = (self.headers.get("Host") or "").strip().lower()
            if host not in allowed_hosts:
                self._json(403, {"error": "bad_host"})
                return False
            supplied = (self.headers.get("X-Talkdive-Token") or "").strip()
            if not supplied or not hmac.compare_digest(supplied, expected_token):
                self._json(403, {"error": "unauthorized"})
                return False
            if is_post:
                ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if ctype != "application/json":
                    self._json(415, {"error": "unsupported_media_type"})
                    return False
            return True

        def _read_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 2_000_000:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8", "replace"))

        def do_GET(self):
            if not self._authorized(is_post=False):
                return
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
            if not self._authorized(is_post=True):
                return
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
    """Start the authenticated background agent-hook bridge on 127.0.0.1. Returns its URL."""
    global _store, _server, _url, _token
    if _server is not None:
        return _url
    _store = Store(notify=notify or _overlay().show, log=log)
    _token = secrets.token_hex(32)
    want = _default_port() if port is None else port
    # Bind first to learn actual port (needed for Host header allowlist when port=0).
    try:
        srv = _ThreadingServer(("127.0.0.1", want), http.server.BaseHTTPRequestHandler)
    except OSError:
        srv = _ThreadingServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
    actual_port = srv.server_address[1]
    srv.RequestHandlerClass = _make_handler(_store, _token, actual_port)
    _server = srv
    _url = f"http://127.0.0.1:{actual_port}"
    if write_url:
        try:
            tmp = BRIDGE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"url": _url, "token": _token, "pid": os.getpid()}, f)
            if os.name != "nt":
                try:
                    os.chmod(tmp, 0o600)
                except OSError:
                    pass
            os.replace(tmp, BRIDGE_FILE)
        except OSError:
            pass
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    atexit.register(stop_server)
    log(f"agent bridge listening on {_url}")
    return _url


def stop_server():
    global _server, _store, _url, _token
    old_token = _token
    if _server:
        _server.shutdown()
        _server.server_close()
    _server = _store = _url = _token = None
    try:
        if os.path.exists(BRIDGE_FILE):
            with open(BRIDGE_FILE, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("token") == old_token:
                os.remove(BRIDGE_FILE)
    except (OSError, ValueError):
        pass


def store():
    return _store


def bridge_token():
    return _token


def _read_bridge_info():
    """Return (url, token) for the running bridge, or (None, None) if Talkdive is not running."""
    env_url = os.environ.get("TALKDIVE_AGENT_URL")
    env_tok = os.environ.get("TALKDIVE_AGENT_TOKEN")
    if env_url and env_tok:
        return env_url.rstrip("/"), env_tok
    try:
        with open(BRIDGE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        u = str(data.get("url") or "").strip()
        tok = str(data.get("token") or "").strip()
        if re.fullmatch(r"http://127\.0\.0\.1:\d{2,5}", u) and tok:
            return u, tok
    except (OSError, ValueError):
        pass
    return None, None


# ---- hook adapter (fail-open, fast CLI invoked by Claude Code / Codex / Cursor)

def _post(url, payload, timeout, token=None):
    parts = urlsplit(url)
    body = json.dumps(payload).encode("utf-8")
    conn = http.client.HTTPConnection(parts.hostname or "127.0.0.1", parts.port or 8789, timeout=timeout)
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Talkdive-Token"] = token
    try:
        conn.request("POST", parts.path or "/", body=body, headers=headers)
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
    ws = raw.get("workspace_roots")
    cwd = raw.get("cwd") or raw.get("workspace") or (ws[0] if isinstance(ws, list) and ws else None)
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
    """Format an allow/deny decision for Claude Code or Codex PermissionRequest hook stdout."""
    if decision not in ("allow", "deny"):
        return None
    if source in ("claude", "codex"):
        dec = {"behavior": decision}
        if decision == "deny":
            dec["message"] = "Denied by user via Talkdive."
        return {"hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": dec,
        }}
    return None


def run_hook(source, event):
    """Read stdin JSON, forward to local Talkdive bridge, emit decision if gated. Always exits 0 fast."""
    base, tok = _read_bridge_info()
    if not base or not tok:
        return  # Talkdive is not running: exit 0 immediately without waiting on sockets.
    try:
        raw_text = sys.stdin.read() if not sys.stdin.isatty() else ""
        raw = json.loads(raw_text) if raw_text.strip() else {}
    except Exception:
        raw = {}
    payload = normalize_hook_payload(source, event, raw)
    try:
        if event == "PermissionRequest" and source in ("claude", "codex"):
            res = _post(base + "/permission", payload, timeout=1750, token=tok)
            reply = format_permission_reply(source, res.get("decision"))
            if reply:
                sys.stdout.write(json.dumps(reply) + "\n")
                sys.stdout.flush()
        else:
            _post(base + "/event", payload, timeout=0.4, token=tok)
    except Exception:
        pass  # Fail open: never block or crash the host coding agent.


# ---- idempotent hook installer (Windows-safe args/paths + backup + strict JSON safety)

def is_ours_command(command, args=None):
    s = str(command or "")
    if MARKER in s and " hook " in s:
        return True
    if isinstance(args, list):
        joined = " ".join(str(a) for a in args)
        return MARKER in joined and "hook" in args
    return False


def is_ours_handler(handler):
    if not isinstance(handler, dict):
        return False
    if isinstance(handler.get("command"), str) and not isinstance(handler.get("hooks"), list):
        return is_ours_command(handler["command"], handler.get("args"))
    hooks = handler.get("hooks")
    return (isinstance(hooks, list) and bool(hooks) and
            all(isinstance(h, dict) and is_ours_command(h.get("command"), h.get("args")) for h in hooks))


def _posix_path(path):
    """Forward slashes survive Git Bash, PowerShell, cmd, and macOS/Linux shells alike."""
    return str(path).replace("\\", "/")


def _quote_cmd(path):
    p = _posix_path(path)
    return f'"{p}"'


def hook_command(python_exe, script_path, source, event):
    return f"{_quote_cmd(python_exe)} {_quote_cmd(script_path)} hook {source} {event}"


def claude_hook_entries(python_exe, script_path):
    # Use `command` + `args` (no shell parsing needed; works cleanly in Git Bash, PowerShell, and macOS).
    py, sc = _posix_path(python_exe), _posix_path(script_path)
    cmd = lambda ev, to=10: {
        "type": "command", "command": py, "args": [sc, "hook", "claude", ev], "timeout": to,
    }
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
    # Status and completion events only (Cursor does not expose a PermissionRequest approval hook).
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


def _read_json_file(path, strict=True):
    """Read a JSON config file (supporting UTF-8 BOM). Raises ValueError on invalid JSON if strict."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8-sig") as f:
        raw = f.read()
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError as e:
        if strict:
            raise ValueError(f"Refusing to overwrite {path}: invalid JSON ({e}). Fix the file first.") from e
        return {}
    if not isinstance(data, dict):
        if strict:
            raise ValueError(f"Refusing to overwrite {path}: top-level JSON must be an object.")
        return {}
    return data


def _write_json_file(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        bak = path + ".talkdive.bak"
        # Preserve the original pre-Talkdive backup rather than overwriting it on reinstall.
        if not os.path.exists(bak):
            try:
                with open(path, "rb") as src, open(bak, "wb") as dst:
                    dst.write(src.read())
            except OSError:
                pass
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
        cfg = _read_json_file(path, strict=True)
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
        _write_json_file(path, strip_our_hooks(_read_json_file(path, strict=True)))
        done[name] = path
    return done


def hook_status(home=None):
    out = {}
    for name, (path, _) in _targets(home).items():
        cfg = _read_json_file(path, strict=False) if os.path.exists(path) else {}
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
