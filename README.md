# Talkdive

Talk to your Windows PC and Claude does the work. Inspired by OpenAI's Skydive, but it runs on a Claude subscription
through Claude Code, with no Claude API key.

Say "hey Jarvis" (or "yo Jarvis") and ask for something. It opens apps, clicks, types, points at things on the screen,
watches live, and starts Claude, Gemini or Codex threads in T3 Code. Follow-ups need no wake phrase. "Stop" stops the
work, and "turn off" or Esc twice ends the session. "Hey Claude" and "bye Claude" dictate into T3 Code.

## How it works

| File | Job |
| --- | --- |
| `HeyClaude.py` | Always listening for the wake phrases, on this PC only |
| `Jarvis.py` | The live session: hears requests and passes them to a warm `claude -p` |
| `JARVIS.md` | Jarvis's system prompt |
| `tools.py` | The MCP server with the PC tools Jarvis can use. No shell or file access, because speech gets misheard |
| `pc.py`, `eyes.py`, `reel.py` | Mouse, keyboard and windows; reading words on the screen; live video as filmstrips |
| `speech.py`, `overlay.py` | The voice; the orb, captions and drawings |
| `settings.py` | Reads your own settings |
| `callcheck.py` | Notices voice calls, so Jarvis does not keep you muted |
| `DictationMute.cs` | Holds F24 (Discord push to mute) while T3 Code records |

Wake phrases and speech are recognised locally. Requests and screenshots go to Claude. The text of
spoken replies goes to ElevenLabs if you set a key. `CLAUDE.md` has the design notes and measurements.

## Setup

Needs Windows, Python 3.12, and Claude Code signed in. T3 Code is needed for dictation and agent threads.

1. Install the packages:
   ```
   python -m venv venv
   venv\Scripts\pip install -r requirements.txt
   ```
2. Download these from the [sherpa-onnx releases](https://github.com/k2-fsa/sherpa-onnx/releases) and put the
   contents of each in the folder shown:

   | Folder | Download |
   | --- | --- |
   | `model` | `asr-models/sherpa-onnx-moonshine-tiny-en-int8.tar.bz2` |
   | `model-parakeet` | `asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2` |
   | `voice` | `tts-models/kokoro-multi-lang-v1_0.tar.bz2` |
3. For the ElevenLabs voice, put `ELEVENLABS_API_KEY=...` in a file named `.env` here. Without it, the local Kokoro voice speaks.
4. Build the mute helper:
   ```
   C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /target:winexe DictationMute.cs
   ```
5. Optional: copy `settings.example.json` to `settings.json` and change what you need: where Claude Code is, which
   account it uses, the T3 Code providers, and your own names for apps.
6. Optional: write a `JARVIS.local.md` with what Jarvis should know about you, such as your name, your projects and
   words that get misheard. It is added to the prompt.
7. Start `DictationMute.exe`, then `venv\Scripts\pythonw.exe HeyClaude.py`.

## Good to know

- Jarvis sees your screen and controls your mouse and keyboard. It is told to ask before it messages people, deletes or
  pays, but that is an instruction to the model, not a hard lock. Esc twice stops it.
- It never sends input to the games with anti-cheat listed in `tools.py`. Check that yours is there.
- The tests are described in `CLAUDE.md`.

Not affiliated with OpenAI or Anthropic.

## License

MIT, see `LICENSE`. The speech models you download have their own licenses.
