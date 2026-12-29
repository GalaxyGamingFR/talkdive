# Talkdive

**Open-source voice assistant & coding-agent HUD for Windows and macOS.**

Talk to your computer — Claude controls the screen, dictates into any app, checks your usage, and lets you approve or deny **Claude Code, Codex, and Cursor** permission prompts completely hands-free.

- **Works with your Claude subscription OR an Anthropic API key** (no Claude Code required in API key mode; no API burn in subscription mode).
- **100% local speech** — wake word (Moonshine), speech recognition (Parakeet v3), and voice (Supertonic-3) all run on your device, with optional ElevenLabs cloud voices.
- **Hands-free coding-agent bridge** — pending Claude Code / Codex / Cursor permission prompts appear as amber HUD cards; say *"allow"*, *"deny"*, or *"agent status"* without switching windows.
- **Built-in safety** — blocks typing into terminals and anti-cheat games, reads buttons with OCR and asks before clicking Send/Delete/Buy, and stops immediately on double-Esc or *"stop"*.

> **Watch the 30-second demo:** download `demo.mp4` from the [v1.0.0 Release](https://github.com/GalaxyGamingFR/talkdive/releases/tag/v1.0.0).

---

## Quick Install (1 command)

Requires **Windows 11** or **macOS 14.4+** and **Python 3.12+**.

### Windows (PowerShell)
```powershell
irm https://raw.githubusercontent.com/GalaxyGamingFR/talkdive/main/install.ps1 | iex
```

### macOS (Terminal)
```bash
curl -fsSL https://raw.githubusercontent.com/GalaxyGamingFR/talkdive/main/install.sh | bash
```

The installer creates a local `venv`, downloads the on-device speech models (~810 MB total), lets you pick **Claude subscription** or **Anthropic API key**, optionally hooks **Claude Code / Codex / Cursor**, and starts Talkdive.

Already cloned? Just run `.\install.ps1` (Windows) or `./install.sh` (macOS). Run `python install.py --check` anytime for a health check.

---

## What You Can Say

Say **"Hey Jarvis"** (or **"Yo Jarvis"**) to start a session — follow-ups need no wake phrase until it goes quiet.

| Say | What happens |
| --- | --- |
| *"Open Firefox"*, *"scroll down"*, *"next tab"*, *"click Settings"* | Handled locally in milliseconds — zero AI tokens |
| *"Highlight the deploy button"*, *"find the cheapest monitor here"* | Streams actions live while Claude writes them; draws boxes/arrows/labels |
| *"Allow"* / *"Deny"* / *"Agent status"* | Approves or denies waiting Claude Code / Codex / Cursor permission prompts |
| *"How much Claude usage do I have left?"* | Zero-token subscription limit check via `get_usage` |
| *"Dictate: Ship v1.0 once CI passes"* / *"Last dictation"* | Pastes into any focused app, restores your clipboard, locks to window |
| *"Stop"* / *"Turn off"* / **Esc twice** | Immediately stops actions or ends the session |

---

## Claude Subscription vs. Anthropic API Key

Talkdive supports both — choose during install or in `settings.json` / `.env`:

1. **Claude Subscription (default when Claude Code is signed in):**
   - Install [Claude Code](https://claude.ai/code) and run `claude auth login`.
   - Talkdive keeps a warm local `claude -p` process running on your Pro/Max subscription (Haiku for quick commands, Sonnet for complex ones).
2. **Anthropic API Key (works without Claude Code installed):**
   - Add `ANTHROPIC_API_KEY=sk-ant-...` to `.env` (or set `"auth_mode": "api_key"` in `settings.json`).
   - Uses Talkdive's built-in streaming Anthropic Messages API client (`api_brain.py`) with prompt caching and vision.
   - Optional: set `ANTHROPIC_BASE_URL` for Anthropic-compatible proxies/gateways, and `"api_model"` / `"api_quick_model"` in `settings.json`.

For optional **ElevenLabs** cloud voices, add `ELEVENLABS_API_KEY=...` to `.env`. Without it, local **Supertonic-3** speaks offline for free.

---

## Coding-Agent Voice Approvals (Optional)

Hook Claude Code, Codex, and Cursor into Talkdive's local loopback bridge (`127.0.0.1:8789`):

```bash
venv/bin/python agents.py install     # merges only Talkdive's entries (idempotent)
venv/bin/python agents.py status      # check installed hooks
venv/bin/python agents.py uninstall   # cleanly removes only Talkdive's entries
```

*(On Windows, use `venv\Scripts\python.exe`.)*

- Only fires on real permission prompts (`PermissionRequest`) and clears automatically if you answer in the terminal instead.
- Destructive commands (`rm -rf`, `sudo`, `git push --force`, `del /f`, etc.) are tagged `HIGH RISK` and never auto-approved.
- Always **fails open** — if Talkdive isn't running, hooks exit 0 immediately so your coding agents never hang.

---

## Optional Integrations

- **Discord push-to-mute:** Bind `F24` (Windows) or `F20` (Mac) to push-to-mute in Discord so friends don't hear you talking to Jarvis. During an active call or webcam session (`callcheck.py`), Talkdive takes one request and unmutes immediately after.
- **T3 Code dictation & agent threads:** Say *"Hey Claude"* / *"Bye Claude"* to dictate into T3 Code, or ask Jarvis to start/message T3 Code threads. On Windows, compile the optional mute helper with `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /target:winexe DictationMute.cs`.
- **Personal context:** Copy `settings.example.json` to `settings.json` for custom app aliases, voices, or models, and add a `JARVIS.local.md` for your name, projects, and vocabulary.

---

## How It Works

| File | Job |
| --- | --- |
| `install.py`, `install.ps1`, `install.sh` | One-command setup wizard, model downloader, and `--check` health doctor |
| `HeyClaude.py` | Always-on local wake-word listener and mic/Bluetooth router |
| `Jarvis.py` | Live session loop, Parakeet v3 ASR, early execution, warm Claude session |
| `api_brain.py` | Pure-stdlib streaming Anthropic Messages API backend (for API key mode) |
| `orders.py` | Instant local commands that need no AI ("scroll down", "next tab", "click Settings") |
| `lines.py` | Parses streamed action lines (`> click ...`) while Claude is still writing |
| `tools.py` | Safe PC actions, OCR button checks (`ASK`), anti-cheat & terminal guards, MCP server |
| `agents.py` | Local HTTP hook bridge, idempotent hook installer, zero-token usage probe, error classifier |
| `dictate.py` | Verified dictation into any app with clipboard restore, window lock, and history |
| `speech.py`, `overlay.py` | ElevenLabs / local Supertonic-3 / Kokoro voice; transparent orb, cards, drawings, field glow |
| `on_windows.py`, `on_mac.py` | OS-specific screen capture, OCR, input, audio/camera detection, notch-aware overlay |
| `pc.py`, `eyes.py`, `reel.py` | Cross-platform mouse/keyboard, OCR word finder, rolling live video filmstrips |
| `callcheck.py` | Active call, browser-mic, and webcam detection |

---

## FAQ

**Does subscription mode violate Anthropic's terms?**
Talkdive does not scrape credentials, spoof OAuth tokens, or proxy third-party clients. In subscription mode it runs your own official local `claude` CLI binary (`claude -p`), exactly like any terminal script or IDE hook. If you prefer API billing — or don't use Claude Code — switch to **API key mode** (`ANTHROPIC_API_KEY`).

**What leaves my computer?**
Wake-word detection, speech-to-text, OCR, and local Supertonic-3 voice synthesis all run **100% locally**. Only your spoken request and current screenshot are sent to Claude (and spoken reply text to ElevenLabs if you opt into ElevenLabs).

**How well tested is macOS?**
GitHub Actions runs `test/real_mac.py` on real macOS 15 and macOS 26 runners on every push (screenshots, OCR, mouse, keyboard, overlay exclusion from screenshots, wake phrase, and speech), plus `test/real_windows.py` on Windows.

---

## License

MIT — see [LICENSE](LICENSE). Downloaded `sherpa-onnx` speech models carry their own licenses. Not affiliated with Anthropic or OpenAI.
