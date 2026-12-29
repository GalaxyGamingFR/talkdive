"""Unit tests for Glance-inspired upgrades: agent bridge, usage probe, error classification,
call/camera detection, Bluetooth mic avoidance, overlay cards, verified dictation, and TTS/ASR."""
import json, os, queue, sys, tempfile, threading, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import HeyClaude, Jarvis, agents, callcheck, dictate, overlay, pc, speech, system, tools


# 1. Error classification
assert agents.classify_error("HTTP 429 rate limit exceeded")["kind"] == "quota"
assert agents.classify_error("529 Overloaded")["kind"] == "overloaded"
assert agents.classify_error("ECONNREFUSED fetch failed")["kind"] == "network"
assert agents.classify_error("401 unauthorized - not logged in")["kind"] == "auth"
assert agents.classify_error("SIGINT user cancelled")["kind"] == "interrupted"
assert agents.classify_error("something failed")["kind"] == "error"
assert agents.classify_error("all good") is None
assert "limit" in agents.spoken_error("429 quota").lower()
print("error classification: ok")


# 2. Claude usage parsing, formatting, and Brain.ask_control
now = 1_800_000_000
parsed = agents.parse_claude_usage({
    "subscription_type": "max",
    "rate_limits_available": True,
    "rate_limits": {
        "five_hour": {"utilization": 24.4, "resets_at": now + 7200},
        "seven_day": {"used_percentage": 41, "resets_at": now + 86400 * 3},
    },
})
assert parsed["usage"]["plan"] == "max"
assert [w["used_percent"] for w in parsed["usage"]["windows"]] == [24, 41]
spoken = agents.format_usage(parsed, now=now)
assert "24 percent" in spoken and "41 percent" in spoken and "2 hours" in spoken, spoken
assert "signed in" in agents.format_usage(agents.parse_claude_usage({"rate_limits_available": False})).lower()


class FakeControlProc:
    def __init__(self):
        self.out = queue.Queue()
        self.stdin = self
        self.stdout = iter(self.out.get, None)

    def write(self, line):
        m = json.loads(line)
        if m.get("type") == "control_request" and m["request"].get("subtype") == "get_usage":
            self.out.put(json.dumps({
                "type": "control_response",
                "response": {
                    "subtype": "success",
                    "request_id": m["request_id"],
                    "response": {
                        "subscription_type": "pro",
                        "rate_limits_available": True,
                        "rate_limits": {"five_hour": {"utilization": 15}},
                    },
                },
            }))

    flush = lambda self: None
    poll = lambda self: None


fake_proc = FakeControlProc()
brain = Jarvis.Brain(lambda *_: None)
brain.proc = fake_proc
threading.Thread(target=brain.read, args=(fake_proc,), daemon=True).start()
u = brain.usage()
assert u["usage"]["windows"][0]["used_percent"] == 15, u
fake_proc.out.put(None)
print("claude usage probe: ok")


# 3. Tool fingerprinting, risk classification, and idempotent hook merge
fp1 = agents.tool_fingerprint("Bash", {"b": 2, "a": 1})
fp2 = agents.tool_fingerprint("Bash", {"a": 1, "b": 2})
assert fp1 == fp2 and len(fp1) == 24
assert agents.risk_level("Bash: rm -rf /tmp/x") == "high"
assert agents.risk_level("Bash: git push --force origin main") == "high"
assert agents.risk_level("Bash: del /f /s /q C:\\temp") == "high"
assert agents.risk_level("Bash: git push origin feature") == "medium"
assert agents.risk_level("Bash: pytest -q") == "low"

foreign = {"matcher": "*", "hooks": [{"type": "command", "command": "/usr/local/bin/notchpilot-claude-hook PreToolUse"}]}
base_cfg = {"theme": "dark", "hooks": {"PreToolUse": [foreign]}}
entries = agents.claude_hook_entries("/venv/bin/python", "/repo/agents.py")
merged1 = agents.merge_hooks(base_cfg, entries)
merged2 = agents.merge_hooks(merged1, entries)
assert merged1 == merged2, "merge must be idempotent"
assert merged1["theme"] == "dark"
assert merged1["hooks"]["PreToolUse"][0] == foreign, "foreign hooks must survive"
assert len(merged1["hooks"]["PreToolUse"]) == 2
stripped = agents.strip_our_hooks(merged1)
assert stripped == base_cfg, (stripped, base_cfg)
print("hook installer merge: ok")


# 4. Live local HTTP agent bridge (allow, deny, external resolution, high-risk guard)
events_seen = []
url = agents.start_server(log=lambda *_: None, port=0, notify=lambda k, t: events_seen.append((k, t)))
try:
    def post(path, body):
        req = urllib.request.Request(url + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode())

    # 4a. Voice allow resolves held permission
    holder = {}
    t = threading.Thread(target=lambda: holder.update(post("/permission", {
        "source": "claude", "agent_id": "claude:s1", "project": "talkdive",
        "tool_name": "Bash", "tool_input": {"command": "npm test"}, "timeout": 10,
    })), daemon=True)
    t.start()
    end = time.time() + 2
    while not agents.store().has_pending() and time.time() < end:
        time.sleep(0.02)
    assert agents.store().has_pending()
    assert "waiting" in agents.store().summary().lower()
    reply = agents.store().decide("allow")
    assert "Allowed" in reply
    t.join(2)
    assert holder.get("decision") == "allow", holder

    # 4b. External PostToolUse with matching fingerprint releases pending permission
    holder2 = {}
    inp = {"command": "pytest"}
    t2 = threading.Thread(target=lambda: holder2.update(post("/permission", {
        "source": "claude", "agent_id": "claude:s2", "project": "talkdive",
        "tool_name": "Bash", "tool_input": inp, "timeout": 10,
    })), daemon=True)
    t2.start()
    end = time.time() + 2
    while not agents.store().has_pending() and time.time() < end:
        time.sleep(0.02)
    assert agents.store().has_pending()
    post("/event", {"source": "claude", "agent_id": "claude:s2", "project": "talkdive",
                    "event": "PostToolUse", "tool_name": "Bash", "tool_input": inp})
    t2.join(2)
    assert holder2.get("decision") == "fallback", holder2
    assert not agents.store().has_pending()

    # 4c. High risk is NEVER auto-approved even if settings allow everything
    old_auto = agents.settings._own.get("agent_auto_approve")
    agents.settings._own["agent_auto_approve"] = [".*"]
    try:
        assert not agents.store()._auto_allowed("Bash", "Bash: rm -rf /", "high")
        assert agents.store()._auto_allowed("Bash", "Bash: npm test", "low")
    finally:
        if old_auto is None:
            agents.settings._own.pop("agent_auto_approve", None)
        else:
            agents.settings._own["agent_auto_approve"] = old_auto

    # 4d. Stop event updates session and notifies
    post("/event", {"source": "codex", "agent_id": "codex:t1", "project": "api", "event": "Stop"})
    assert any(k == "done" and "codex" in txt for k, txt in events_seen)
finally:
    agents.stop_server()
print("agent bridge: ok")


# 5. Call detection & Bluetooth mic avoidance
assert callcheck.is_call_active(mic_names={"discord.exe"}, cam_names=set())
assert callcheck.is_call_active(mic_names={"chrome.exe"}, cam_names=set())
assert callcheck.is_call_active(mic_names=set(), cam_names={"zoom"})
assert not callcheck.is_call_active(mic_names={"python.exe"}, cam_names=set())

mac_devs = [
    {"hostapi": 0, "max_input_channels": 1, "name": "AirPods Pro"},
    {"hostapi": 0, "max_input_channels": 1, "name": "MacBook Pro Microphone"},
]
chosen, eff = HeyClaude.pick_mics(mac_devs, "AirPods Pro", allow_extra=False)
assert eff == "MacBook Pro Microphone" and chosen == [(1, "MacBook Pro Microphone")], (chosen, eff)

win_devs = [
    {"hostapi": 0, "max_input_channels": 1, "name": "WH-1000XM5 Hands-Free"},
    {"hostapi": 0, "max_input_channels": 2, "name": "Microphone Array (Realtek)"},
    {"hostapi": 0, "max_input_channels": 1, "name": "USB Yeti"},
]
chosen, eff = HeyClaude.pick_mics(win_devs, "WH-1000XM5 Hands-Free", allow_extra=True)
assert eff == "Microphone Array (Realtek)" and len(chosen) == 2 and all("hands-free" not in n.lower() for _, n in chosen), (chosen, eff)
print("callcheck and mic routing: ok")


# 6. Overlay card rendering & field glow
for kind, (fill, border) in overlay.CARD_STYLE.items():
    im = overlay.pill("Approve Bash: npm test", fill=fill, border=border)
    assert im.width > 40 and im.height > 20
fg, fx, fy = overlay.field_glow((100, 100, 400, 140), "cyan")
assert fg.width == 320 and fg.height == 60 and (fx, fy) == (90, 90)
print("overlay cards: ok")


# 7. Verified dictation with clipboard restore, focus lock, and history
clip = ["original clip"]
pasted = []
front_state = [(10, 100)]
proc_names = {100: "notepad.exe", 200: "powershell.exe", 300: "valorant.exe"}

orig_get, orig_set = system.clipboard_get, system.clipboard_set
orig_front, orig_proc, orig_title = pc.front, pc.process_name, pc.title
orig_key, orig_done = pc.key, pc.done
orig_show, orig_focus = overlay.show, overlay.focus_box
orig_frect = getattr(system, "focused_rect", None)

try:
    system.clipboard_get = lambda: clip[0]
    system.clipboard_set = lambda t: (clip.__setitem__(0, t) or True)
    pc.front = lambda: front_state[0]
    pc.process_name = lambda pid: proc_names.get(pid, "")
    pc.title = lambda hwnd: "Untitled"
    pc.key = lambda combo: pasted.append((combo, clip[0]))
    pc.done = lambda: None
    overlay.show = lambda *a: None
    overlay.focus_box = lambda *a: None
    system.focused_rect = lambda: None

    hist = dictate.History(path=os.path.join(tempfile.mkdtemp(), "dictations.jsonl"), limit=5)

    # Normal insertion restores user's original clipboard
    res = dictate.insert("Hello world!", history=hist, delay=0.01)
    assert res["inserted"] and not res["kept_in_clipboard"], res
    assert pasted[-1][1] == "Hello world!"
    assert clip[0] == "original clip", f"clipboard was not restored: {clip[0]!r}"
    assert hist.latest()["text"] == "Hello world!"

    # Blocked terminal keeps text on clipboard and never pastes
    before_len = len(pasted)
    front_state[0] = (20, 200)
    res2 = dictate.insert("secret command", history=hist, delay=0.01)
    assert not res2["inserted"] and res2["kept_in_clipboard"] and res2["reason"] == "blocked_app", res2
    assert len(pasted) == before_len and clip[0] == "secret command"

    # Anti-cheat game blocks dictation
    front_state[0] = (30, 300)
    res3 = dictate.insert("gg", history=hist, delay=0.01)
    assert not res3["inserted"] and res3["kept_in_clipboard"] and len(pasted) == before_len

    # Focus change before paste keeps text on clipboard
    front_state[0] = (10, 100)
    res4 = dictate.insert("switched", target=(99, 999), history=hist, delay=0.01)
    assert not res4["inserted"] and res4["reason"] == "focus_changed" and clip[0] == "switched"
finally:
    system.clipboard_get, system.clipboard_set = orig_get, orig_set
    pc.front, pc.process_name, pc.title = orig_front, orig_proc, orig_title
    pc.key, pc.done = orig_key, orig_done
    overlay.show, overlay.focus_box = orig_show, orig_focus
    if orig_frect is not None:
        system.focused_rect = orig_frect
print("verified dictation: ok")


# 8. Supertonic-3 TTS & Parakeet v3 ASR helpers (+ live check if models are installed locally)
assert speech.clean_supertonic("Check **GitHub** at https://github.com/x/y") == "Check GitHub at github.com"
assert speech._supertonic_sid("m1") == 5 and speech._supertonic_sid("f1") == 0
if speech._supertonic_folder():
    chunks = list(speech.make("GitHub and Talkdive are ready."))
    assert chunks and chunks[0][1] == 44100 and len(chunks[0][0]) > 10000
    print(f"supertonic-3 live ({speech._backend}): ok")
else:
    print("supertonic-3 helpers: ok (model not downloaded in this env)")

if os.path.exists(os.path.join(Jarvis.HERE, "model-parakeet-v3", "tokens.txt")):
    assert Jarvis.BIG.endswith("model-parakeet-v3")
    rec = HeyClaude.Detector.load(Jarvis.BIG)
    assert rec is not None
    print("parakeet-v3 live: ok")
else:
    print("parakeet helpers: ok (v3 not downloaded in this env)")
