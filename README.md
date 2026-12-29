# Talkdive

**Open-source voice assistant & coding-agent HUD for Windows and macOS.**

Talk to your computer — an AI model controls the screen, dictates into any app, and lets you approve or deny **Claude Code** (and **Codex**) permission prompts completely hands-free.

- **100% local speech, cloud reasoning** — wake word (Moonshine), speech-to-text (Parakeet v3), OCR, and local voice synthesis (Supertonic-3) all run on your machine; screenshots and spoken requests go to your chosen AI backend (Claude or Gemini).
- **3 AI backends (zero extra dependencies)** — works with your **Claude subscription** (`claude -p`), an **Anthropic API key** (`ANTHROPIC_API_KEY`, no Claude Code required), or a **Google Gemini API key** (`GEMINI_API_KEY`, including native MP4 / multi-frame watching).
- **Hands-free coding-agent bridge** — pending **Claude Code** (and **Codex**, once hooks are trusted) permission prompts appear as amber HUD cards; say *"allow"*, *"deny"*, or *"agent status"* without switching windows. **Cursor** hooks provide live status and completion alerts.
- **Built-in safety** — blocks typing into standalone terminals and anti-cheat games, reads clicked buttons with OCR and asks before clicking Send/Delete/Buy, protects the local approval bridge with a per-session token + Origin/Host checks, and stops immediately on double-Esc or *"stop"*.

---

## Quick Install (1 command)

Requires **Windows 11** or **macOS 14.4+**, **Python 3.12+**, and **Git**.

### Windows (PowerShell 5.1 or 7)
```powershell
irm https://raw.githubusercontent.com/GalaxyGamingFR/talkdive/main/install.ps1 | iex
```

### macOS (Terminal)
```bash
curl -fsSL https://raw.githubusercontent.com/GalaxyGamingFR/talkdive/main/install.sh | bash
```

The installer creates a local `venv`, downloads the on-device speech models (~810 MB total), lets you pick **Claude subscription**, **Anthropic API key**, or **Google Gemini API key**, optionally installs coding-agent hooks (opt-in, with automatic backups), and starts Talkdive.

Already cloned? Run `powershell -ExecutionPolicy Bypass -File .\install.ps1` (Windows) or `./install.sh` (macOS). Run `python install.py --check` anytime for a health check.

---

## What You Can Say

Say **"Hey Jarvis"** (or **"Yo Jarvis"**) to start a session — follow-ups need no wake phrase until it goes quiet.

| Say | What happens |
| --- | --- |
| *"Open Firefox"*, *"scroll down"*, *"next tab"*, *"click Settings"* | Handled locally in milliseconds — zero AI tokens |
| *"Highlight the deploy button"*, *"find the cheapest monitor here"* | Streams actions live while the model writes them; draws boxes/arrows/labels |
| *"Allow"* / *"Deny"* / *"Agent status"* | Approves or denies waiting Claude Code / Codex permission prompts |
| *"How much Claude usage do I have left?"* | Zero-token subscription limit check via `claude -p` `get_usage` (subscription mode) |
| *"Dictate: Ship v1.0 once CI passes"* / *"Last dictation"* | Pastes into any focused app, restores your clipboard, locks to window |
| *"Stop"* / *"Turn off"* / **Esc twice** | Immediately stops actions or ends the session |

---

## AI Backends: Claude Subscription vs. Anthropic API vs. Gemini API

Pick during `install.py` or configure in `settings.json` / `.env`:

| Backend | Best for | Setup | Live Watching (`watch` / `watch_live`) |
| --- | --- | --- | --- |
| **Claude Subscription** (`claude -p`) | Using an existing Pro/Max CLI login + zero-token usage check | Install [Claude Code](https://claude.ai/code) + `claude auth login` | 480 px tiled JPEG filmstrips (`reel.strip`) |
| **Anthropic API Key** (`api_brain.py`) | Pay-as-you-go without installing Claude Code; supports custom `ANTHROPIC_BASE_URL` | `ANTHROPIC_API_KEY=sk-ant-...` in `.env` | 480 px tiled JPEG filmstrips + prompt caching |
| **Google Gemini API Key** (`api_brain.py`) | Fast Gemini 3.6 Flash (`gemini-3.6-flash` / `gemini-3.5-flash-lite`) + native video input | `GEMINI_API_KEY=...` in `.env` (from [AI Studio](https://aistudio.google.com)) | In-memory 480 px MP4 clip (when `ffmpeg` is installed) or chronological JPEG frames |

> **Gemini free-tier privacy note:** Under [Google's Gemini API Terms](https://aistudio.google.com/docs/terms), content sent on the free tier may be used to improve Google products and read by human reviewers. Because Talkdive sends screenshots of your desktop, use a **paid** Gemini API billing tier (or Claude) if your screen contains private or work data.

For optional **ElevenLabs** cloud voices, add `ELEVENLABS_API_KEY=...` to `.env`. Without it, local **Supertonic-3** speaks offline for free.

---

## Coding-Agent Bridge (Optional)

Hook **Claude Code**, **Codex**, and **Cursor** into Talkdive's authenticated loopback bridge (`127.0.0.1:8789`):

```bash
venv/bin/python agents.py install     # merges only Talkdive's entries (backs up config first)
venv/bin/python agents.py status      # check installed hooks
venv/bin/python agents.py uninstall   # cleanly removes only Talkdive's entries
```

*(On Windows, use `venv\Scripts\python.exe`.)*

- **Claude Code (2.1.139+):** full voice Allow/Deny on `PermissionRequest` (using Windows-safe `command` + `args` hooks) + status/completion alerts.
- **Codex:** voice Allow/Deny on `PermissionRequest` via `hookSpecificOutput` + status/completion alerts. Note: Codex requires you to trust new hooks in `~/.codex/hooks.json` before they fire.
- **Cursor:** live status and completion alerts (`agent status`, completion cards, optional spoken readback). Cursor does not expose a `PermissionRequest` approval hook.
- **Security & reliability:**
  - Every HTTP route requires a per-session secret token (`X-Talkdive-Token`), strict `Host` matching (`127.0.0.1`/`localhost`), `application/json`, and rejects any request with an `Origin` header (blocking cross-origin browser requests).
  - Risk is scored on the **full untruncated command**, not the short overlay preview; destructive patterns (`rm -rf`, `rm -r -f`, `git push -f/--force`, `git reset --hard`, `git clean -f`, `Remove-Item -Recurse -Force`, `sudo`, etc.) are tagged `HIGH RISK` and never auto-approved.
  - Set `"agent_speak": "ask"` (or `"all"`) in `settings.json` for optional spoken readback — automatically silenced during active voice/video calls.
  - **Fails open fast:** when Talkdive isn't running, hooks exit 0 with no output (pure stdlib, no heavy imports) so your coding agents fall back to their normal prompt.

---

## Optional Integrations

- **Discord push-to-mute:** Bind `F24` (Windows) or `F20` (Mac) to push-to-mute in Discord so friends don't hear you talking to Jarvis. During an active call or webcam session (`callcheck.py`), Talkdive takes one request and unmutes immediately after.
- **T3 Code dictation & agent threads:** Say *"Hey Claude"* / *"Bye Claude"* to dictate into T3 Code, or ask Jarvis to start/message T3 Code threads. On Windows, compile the optional mute helper with `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /target:winexe DictationMute.cs`.
- **Personal context & custom dictionary:** Edit `settings.json` (using `settings.example.json` as a reference — don't overwrite the choices `install.py` wrote) for custom app aliases, voices, models, and a `"dictionary"` map (e.g. `{"pie test": "pytest"}`) that fixes misheard jargon or expands snippets during dictation. Add `JARVIS.local.md` for your name, projects, and vocabulary.

---

## Uninstall / Stop

- **Windows:** run `powershell -ExecutionPolicy Bypass -File .\restart.ps1 -Off` in PowerShell to stop the listener and disable the `HeyClaude` scheduled task (which otherwise restarts it every minute).
- **Remove coding-agent hooks:** run `venv\Scripts\python.exe agents.py uninstall` (Windows) or `venv/bin/python agents.py uninstall` (macOS).
- Delete the Talkdive folder.

---

## How It Works

| File | Job |
| --- | --- |
| `install.py`, `install.ps1`, `install.sh` | One-command setup wizard, model downloader, and `--check` health doctor |
| `HeyClaude.py` | Always-on local wake-word listener and mic/Bluetooth router |
| `Jarvis.py` | Live session loop, Parakeet v3 ASR, early execution, Claude/Gemini session |
| `api_brain.py` | Pure-stdlib streaming Anthropic Messages API & Google Gemini API backends |
| `orders.py` | Instant local commands that need no AI ("scroll down", "next tab", "click Settings") |
| `lines.py` | Parses streamed action lines (`> click ...`) while the model is still writing |
| `tools.py` | Safe PC actions, OCR button checks (`ASK`), anti-cheat & terminal guards, MCP server |
| `agents.py` | Authenticated local HTTP hook bridge, safe hook installer, zero-token usage probe, error classifier |
| `dictate.py` | Verified dictation into any app with clipboard restore, window lock, dictionary, and history |
| `speech.py`, `overlay.py` | ElevenLabs / local Supertonic-3 / Kokoro voice; transparent orb, cards, drawings, field glow |
| `on_windows.py`, `on_mac.py` | OS-specific screen capture, OCR, input, audio/camera detection, notch-aware overlay |
| `pc.py`, `eyes.py`, `reel.py` | Cross-platform mouse/keyboard, OCR word finder, in-memory screen recording |
| `callcheck.py` | Active call, browser-mic, and webcam detection |

---

## Safety & FAQ

**What are the safety limits?**
- The OCR `ASK` gate reads clicked buttons and refuses `Send`, `Delete`, `Buy`, etc. until you say yes — it checks **clicks**, not pressing `Enter` in a chat box (where the model is instructed to ask first).
- Typing is blocked in standalone terminals (`WindowsTerminal`, `PowerShell`, `Terminal`, `iTerm`, etc.) and T3 Code, though integrated terminals inside editors like VS Code or Cursor are not separately blocked.
- Games with anti-cheat listed in `NO_INPUT` (`tools.py`) receive zero synthetic input. Check that your games are listed.
- **Esc twice** or saying **"stop"** halts actions immediately.

**What about Claude subscription mode vs. Anthropic's terms?**
Subscription mode invokes your own local `claude` CLI binary (`claude -p`) rather than scraping credentials or proxying logins. However, Anthropic's [consumer plan rules](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan) restrict third-party products from relying on claude.ai plan authentication without approval — if you want straightforward commercial/API billing, use **Anthropic API key mode** (`ANTHROPIC_API_KEY`) or **Gemini API key mode** (`GEMINI_API_KEY`).

**What leaves my computer?**
Wake-word detection, speech-to-text, OCR, and local Supertonic-3 voice synthesis run **100% locally**. Your spoken request and current screenshot are sent to your chosen AI provider (Anthropic or Google Gemini), and spoken reply text goes to ElevenLabs only if you configure an ElevenLabs key.

**How well tested is macOS?**
GitHub Actions runs `test/real_mac.py` on real macOS 15 and macOS 26 runners on every push (screenshots, OCR, mouse, keyboard, overlay exclusion from screenshots, wake phrase, and speech), plus `test/real_windows.py` and PowerShell 5.1 installer checks on Windows.

---

## License

MIT — see [LICENSE](LICENSE). Downloaded `sherpa-onnx` speech models carry their own licenses. Not affiliated with Anthropic, Google, or OpenAI.
