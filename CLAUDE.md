# Talkdive

- `HeyClaude.py` listens all the time. "Hey Claude" / "bye Claude" dictate into T3 Code. "Hey Jarvis" starts a live session.
  `HeyClaude.log` records what happened.
- `restart.ps1`: the only way to restart the listener on Windows. It sets up the scheduled task `HeyClaude`, which starts the
  listener and brings it back within a minute if it dies. `restart.ps1 -Off` turns it off. Never start `HeyClaude.py` from an
  agent's shell. In the log, "started" with no "exited" after it means it was killed; errors are in `HeyClaude.err.log`.
- `Jarvis.py`: the live session. Records requests, opens apps directly, and sends the rest to a warm
  `claude -p` process on the subscription. Never add `--bare` (it needs an API key).
- `JARVIS.md`: Jarvis's system prompt. Edit this to change how it behaves. `JARVIS.local.md` is added to it.
- `tools.py`: the only things Jarvis can do on the PC (MCP server). It has no shell and no file access on purpose:
  speech gets misheard.
- `pc.py`: screenshot, mouse, keyboard, windows, apps, voice. Waits while the user is using the mouse.
- `speech.py`: Jarvis's voice, from ElevenLabs. When that fails (offline, used up) Kokoro on this PC speaks and the log says
  why; after that the Windows voice. `speech.py george "text"` plays one, `speech.py local:george "text"` a Kokoro one.
  Kokoro silently skips words missing from its lexicons, so `readable` respells them.
- `eyes.py`: finds words on the screen, read by the system's own text recognition (0.2 s, no AI, no internet).
- `reel.py`: live video. Records the screen into memory (never to disk) and makes timed filmstrips of it.
- `overlay.py`: the orb and caption at the top, the glow around the mouse, what `draw` draws, and Esc twice to
  stop. It is hidden from screenshots, so Claude sees the real screen (`JARVIS_SHOW_IN_SCREENSHOTS=1` shows it).
- `DictationMute.exe` holds F24 while T3 Code records (Discord's push to mute); a Jarvis session does the same.
- `system.py` loads `on_windows.py` or `on_mac.py`. Both have the same names, and everything that depends on the system
  belongs there. On a Mac `overlay.py` runs as a program of its own, because only a main thread may show windows there, and
  coordinates are points. `JARVIS.mac.md` is added to the prompt.
- `settings.py` reads `settings.json`. Anything personal goes there or in the `.local.md` files, which are not in the repo.

## Speed

Claude's first word takes about as long with a screenshot as without one, so extra round trips and waiting are the cost.
The screen goes along with each request, speech is recognised in the first short pause, `pc.settle` returns as soon as
the screen is still, and `watch` sends several frames over time. Smaller models are a little faster but guess positions.

A simple answer took about 2.6 s from the last word (2026-12-26): 1.0 s of waiting to be sure the user was finished, 0.14 s
screenshot, 0.75 to 1.1 s Claude, 0.2 s ElevenLabs, 0.2 s opening the speakers, 0.2 s in their buffer. So `Brain.guess` sends a
sentence that sounds finished 0.4 s before that wait ends. Its answer is kept back and `tools.py` holds every action (`guess` in
`pc-state.json`) until `confirm`; if the user goes on, `drop` takes it back. The speakers open while the voice is being made.

## Hearing

Requests go through Parakeet 0.6b v2 (about 700 MB while in use). It waits 1 s of quiet after a whole sentence and 2 s
after an unfinished one. The wake phrase uses tiny Moonshine, which returns nothing for most short "hey Claude"s said alone,
so then Parakeet looks at the same audio (`Ears.glance`); it therefore stays loaded all the time.
It also looks again when the small model hears a near miss ("hey Java"). Look for "near miss" in
the log and add what it heard to `NAME` in `Jarvis.py`.

## Acting early and watching

- `Recording.read_ahead` recognises the sentence so far in the background, and `ready_part` hands over a finished part
  ("open notepad" in "open notepad and then ...") once it was heard the same way twice. The whole sentence follows with a
  note of what was already done. Not for long prompts to agents.
- `click_text`, `wait_text` and `wait_change` look many times a second on this PC, so Claude can chain steps through
  screens it has not seen. It is only asked again when something happened.
- `watch_live` returns everything since the last call: `Reel` keeps recording while Claude thinks. Reacts in about 2 s.
- During a session the last 8 s go along with a request if the screen was moving ("what just happened?").

## Safety

- Input is locked to the window it was aimed at. T3 Code, terminals and the Run box are blocked for typing.
- `NO_INPUT` in `tools.py`: games with anti-cheat, where Jarvis never presses anything. Never remove one: it risks a ban.
- A session holds F24, so it must always be easy to end. `leaving` in `Jarvis.py`: "turn off", "stop listening", "bye
  Claude/Jarvis", "that's all" end it at once. Other wordings reach Claude, which answers `[off]`. Esc twice always ends it.
- `callcheck.py`: is Discord (or Zoom, Teams, WhatsApp) using a mic? Then one request per "hey Jarvis", unmuted right after.
- The orb stays up for the whole session. No orb means not listening for requests.

## Tests

GitHub Actions runs `test\real_mac.py` on real Macs; push a branch to test Mac changes. It moves the mouse and types.
On Windows, run with `venv\Scripts\python.exe`. Without AI: `test\aim.py` (input safety), `test\wake.py` (misheard name, lost and new mics), `test\off.py` (ending a session; `off.py words`
checks only the phrases), `test\talk.py` (acts while talking), `test\see.py` (finds words, notices change), `test\short.py`,
`test\session.py`, `test\monitors.py`, `test\bar.py`, `test\video.py` (add `claude` for a real session). `test\check.py` needs
spoken clips (`.wav`) in `test`. `test\live.py "request"` sends a real request, typed. `test\early.py`: real Claude, nothing said or done before `confirm`. `test\voice.py` uses ElevenLabs.
