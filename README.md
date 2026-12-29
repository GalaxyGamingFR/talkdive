# Talkdive

Talk to your Windows PC or Mac and Claude does the work. Inspired by OpenAI's Skydive, but it runs on a Claude subscription
through Claude Code, with no Claude API key.

Say "hey Jarvis" (or "yo Jarvis") and ask for something. It opens apps, clicks, types, points at things on the screen,
watches live, and starts Claude, Gemini or Codex threads in T3 Code. Follow-ups need no wake phrase. "Stop" stops the
work, and "turn off" or Esc twice ends the session. "Hey Claude" and "bye Claude" dictate into T3 Code.

## How it works

| File | Job |
| --- | --- |
| `HeyClaude.py` | Always listening for the wake phrases, on your computer only |
| `Jarvis.py` | The live session: hears requests and passes them to a warm `claude -p` |
| `orders.py` | Simple requests that need no AI: "scroll down", "next tab", "volume up", "click Settings" |
| `lines.py` | The steps Claude writes. Each one is carried out while Claude is still writing the next |
| `JARVIS.md` | Jarvis's system prompt |
| `tools.py` | What Jarvis can do on the PC. No shell or file access, because speech gets misheard |
| `on_windows.py`, `on_mac.py` | The parts that differ per system; `system.py` picks one |
| `pc.py`, `eyes.py`, `reel.py` | Mouse, keyboard and windows; reading words on the screen; live video as filmstrips |
| `speech.py`, `overlay.py` | The voice (ElevenLabs, local Supertonic-3 or Kokoro); the orb, captions, approval cards and drawings |
| `agents.py` | Local hook bridge for Claude Code, Codex and Cursor (voice approvals, completion alerts, zero-token Claude usage check) |
| `dictate.py` | Verified dictation into any app with clipboard restore, window lock and local history |
| `settings.py` | Reads your own settings |
| `callcheck.py` | Notices voice/video calls and cameras, so Jarvis does not keep you muted |
| `DictationMute.cs` | Windows only: holds F24 (Discord push to mute) while T3 Code records |

Wake phrases and speech are recognised locally. Requests and screenshots go to Claude. The text of
spoken replies goes to ElevenLabs if you set a key. `CLAUDE.md` has the design notes and measurements.

## Setup

Needs Windows 11 or macOS 14.4 or newer, Python 3.12, and Claude Code signed in. T3 Code is only needed for dictation
and agent threads.

1. Install the packages.

   Windows:
   ```
   python -m venv venv
   venv\Scripts\pip install -r requirements.txt
   ```
   Mac:
   ```
   python3.12 -m venv venv
   venv/bin/pip install -r requirements.txt
   ```
2. Download these from the [sherpa-onnx releases](https://github.com/k2-fsa/sherpa-onnx/releases) and put the
   contents of each in the folder shown:

   | Folder | Download |
   | --- | --- |
   | `model` | `asr-models/sherpa-onnx-moonshine-tiny-en-int8.tar.bz2` |
   | `model-parakeet-v3` | `asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2` (or `model-parakeet` for v2) |
   | `voice-supertonic` | `tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2` (or `voice` for Kokoro) |

   On a Mac this does all three:
   ```
   get() { mkdir -p $1; curl -L https://github.com/k2-fsa/sherpa-onnx/releases/download/$2.tar.bz2 | tar xj -C $1 --strip-components 1; }
   get model asr-models/sherpa-onnx-moonshine-tiny-en-int8
   get model-parakeet-v3 asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8
   get voice-supertonic tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11
   ```
3. For the ElevenLabs voice, put `ELEVENLABS_API_KEY=...` in a file named `.env` here. Without it, the local Supertonic-3 (or Kokoro) voice speaks.
4. Optional: run `venv/Scripts/python agents.py install` (or `venv/bin/python agents.py install` on Mac) to hook Claude Code, Codex and Cursor into Talkdive so permission prompts pop up in the overlay and can be answered by voice ("allow", "deny", "agent status"). Run `agents.py uninstall` to remove only Talkdive's entries.
4. Optional: copy `settings.example.json` to `settings.json` and change what you need: where Claude Code is, which
   account it uses, the T3 Code providers, and your own names for apps.
5. Optional: write a `JARVIS.local.md` with what Jarvis should know about you, such as your name, your projects and
   words that get misheard. It is added to the prompt.
6. Start it.

   Windows: run `restart.ps1` in PowerShell. It also keeps the listener running and starts it when you log in. To dictate into T3 Code, also build and start the mute helper:
   ```
   C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /target:winexe DictationMute.cs
   DictationMute.exe
   ```
   Mac: `venv/bin/python HeyClaude.py` in the Terminal. macOS asks for Microphone, Accessibility and Screen Recording.
   Allow all three for the Terminal in System Settings > Privacy & Security, then start it again.

To be muted in Discord while you talk to Jarvis, bind F24 (F20 on a Mac) to push to mute.

## Mac status

GitHub's Macs run `test/real_mac.py` on macOS 15 and 26 after every change: screenshots, reading words, mouse, keyboard, apps,
the orb, and recognising a spoken "hey Jarvis" request. Not tried on a Mac yet: a live session with Claude, a real microphone, several monitors, Discord
muting, and dictation into T3 Code. Reports are welcome.

## Good to know

- Jarvis sees your screen and controls your mouse and keyboard. Before a click it reads the button, and refuses Send, Delete,
  Buy and the like until you have said yes. That does not cover everything, such as pressing Enter in a chat: there it is
  only told to ask. Esc twice stops it.
- Easy requests go to Claude Haiku and harder ones to Claude Sonnet, both on your Claude plan.
- It never sends input to the games with anti-cheat listed in `tools.py`. Check that yours is there.
- The tests are described in `CLAUDE.md`.

Not affiliated with OpenAI or Anthropic.

## License

MIT, see `LICENSE`. The speech models you download have their own licenses.
