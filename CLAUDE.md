# Talkdive

- `HeyClaude.py` listens all the time. "Hey Claude" / "bye Claude" dictate into T3 Code. "Hey Jarvis" starts a live session.
  `HeyClaude.log` records what happened.
- `restart.ps1`: the only way to restart the listener on Windows. It sets up the scheduled task `HeyClaude`, which starts the
  listener and brings it back within a minute if it dies. `restart.ps1 -Off` turns it off. Never start `HeyClaude.py` from an
  agent's shell. In the log, "started" with no "exited" after it means it was killed; errors are in `HeyClaude.err.log`.
- `install.py` / `install.ps1` / `install.sh`: one-command setup wizard (venv, models, Claude subscription, Anthropic API key,
  or Gemini API key, optional ElevenLabs key, agent hooks) and `install.py --check` health checker.
- `api_brain.py`: pure-stdlib streaming Anthropic Messages API (`DirectSession`) and Google Gemini API (`GeminiSession`, with native MP4
  video & multi-frame screen watching via `reel.video_parts`), so Talkdive works without Claude Code CLI installed.
- `Jarvis.py`: the live session. Records requests, does the simple ones itself, and sends the rest to a warm
  `claude -p` process on the subscription (or `api_brain.DirectSession` in API key mode). Never add `--bare` (it needs an API key).
- `lines.py`: how Claude writes its steps (`> click 640 300`). `Brain.read` cuts them out of the answer while it arrives and
  `Brain.work` carries them out meanwhile.
- `orders.py`: requests that need no Claude ("scroll down", "next tab", "click Settings"). Only what does no harm if misheard.
- `JARVIS.md`: Jarvis's system prompt. Edit this to change how it behaves. `JARVIS.local.md` is added to it.
- `tools.py`: the only things Jarvis can do on the PC: the steps (class `Work`, run inside `Jarvis.py`) and an MCP server for
  the rest. It has no shell and no file access on purpose: speech gets misheard.
- `pc.py`: screenshot, mouse, keyboard, windows, apps, voice. Waits while the user is using the mouse.
- `speech.py`: Jarvis's voice, from ElevenLabs. When that fails (offline, used up) Supertonic-3 (`voice-supertonic/`) or
  Kokoro (`voice/`) speaks locally and the log says why; after that the OS voice. `speech.py george "text"` plays one,
  `speech.py local:m1 "text"` (or `local:george`) plays a local voice.
- `agents.py`: local HTTP bridge (`127.0.0.1:8789`) and idempotent hook installer (`agents.py install|uninstall|status`)
  for Claude Code, Codex and Cursor. Surfaces pending permissions in the overlay (`ask` card), answers them by voice
  ("allow" / "deny"), reports status ("agent status"), probes Claude plan limits with zero tokens (`get_usage`), and
  classifies API/quota/network failures. Always fails open if Talkdive is not running.
- `dictate.py`: verified dictation into any focused app (`"dictate ..."`, `"last dictation"`). Snapshots and restores the
  user's clipboard, locks to the target window, highlights the focused field, and falls back to clipboard + `dictations.jsonl`
  history if focus shifts or the target is blocked.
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
the screen is still, and `watch` sends several frames over time.

Steps are lines and not tool calls since 2026-12-27. A tool call runs only when all of it was written, and needs a second
answer after it. Same task, warm session, Sonnet 5.6: first step 1.27 s as a tool call, 0.87 s as a line; finished 2.12 s and
0.95 s. Python is not what costs time: 0.07 s for a screenshot, so a rewrite in another language would gain next to nothing.

`simple` sends easy requests to Haiku 5.5 (`QUICK`), which starts in about half the time. It hit 36 of 36 small buttons on drawn
screens. It hands over with `> think`, and `carry_out` switches to Sonnet after two failures or three looks. The first
`set_model` of a session takes 0.7 s, so `warm` does it.

Every message has an id, and Claude Code repeats it (`--replay-user-messages`) when it starts on that message. Only what comes
after that belongs to it. A correction kills the `Turn`, interrupts Claude and sends the new words with a new screenshot.

A simple answer took about 2.6 s from the last word (2026-12-26): 1.0 s of waiting to be sure the user was finished, 0.14 s
screenshot, 0.75 to 1.1 s Claude, 0.2 s ElevenLabs, 0.2 s opening the speakers, 0.2 s in their buffer. So `Brain.guess` sends a
sentence that sounds finished 0.4 s before that wait ends. Its answer is kept back and `tools.py` holds every action (`guess` in
`pc-state.json`) until `confirm`; if the user goes on, `drop` takes it back. The speakers open while the voice is being made.

## Hearing

Requests go through Parakeet 0.6b (`model-parakeet-v3` if present, else `model-parakeet`; about 700 MB while in use). It waits 1 s of quiet after a whole sentence and 2 s
after an unfinished one. The wake phrase uses tiny Moonshine, which returns nothing for most short "hey Claude"s said alone,
so then Parakeet looks at the same audio (`Ears.glance`); it therefore stays loaded all the time.
It also looks again when the small model hears a near miss ("hey Java"). Look for "near miss" in
the log and add what it heard to `NAME` in `Jarvis.py`. `pick_mics` avoids Bluetooth headset mics (AirPods, Hands-Free)
when a built-in or wired mic is available so headphone audio does not drop to call quality.

## Acting early and watching

- `Recording.read_ahead` recognises the sentence so far in the background, and `ready_part` hands over a finished part
  ("open notepad" in "open notepad and then ...") once it was heard the same way twice. The whole sentence follows with a
  note of what was already done. Not for long prompts to agents.
- `click_text`, `wait_text` and `wait_change` look many times a second on this PC, so Claude can chain steps through
  screens it has not seen. It is only asked again when something happened.
- `watch_live` returns everything since the last call: `Reel` keeps recording while Claude thinks. Reacts in about 2 s.
- During a session the last 8 s go along with a request if the screen was moving ("what just happened?").

## Safety

- `ASK` in `tools.py`: before each click the words under the mouse are read, and Send, Delete, Buy and the like are refused
  unless the user has just said yes to a question (`Turn.yes`). Claude is told to ask as well, but forgot it once in testing.
  Enter in a chat is not covered.
- Input is locked to the window it was aimed at. T3 Code, terminals and the Run box are blocked for typing.
- `NO_INPUT` in `tools.py`: games with anti-cheat, where Jarvis never presses anything. Never remove one: it risks a ban.
- A session holds F24, so it must always be easy to end. `leaving` in `Jarvis.py`: "turn off", "stop listening", "bye
  Claude/Jarvis", "that's all" end it at once. Other wordings reach Claude, which answers `[off]`. Esc twice always ends it.
- `callcheck.py`: is a call app (Discord, Zoom, Teams, WhatsApp, FaceTime, Slack, OBS, Loom), a browser mic, or any webcam
  active? Then one request per "hey Jarvis", unmuted right after.
- The orb stays up for the whole session. No orb means not listening for requests.

## Tests

GitHub Actions runs `test\real_mac.py` on real Macs; push a branch to test Mac changes. It moves the mouse and types.
On Windows, run with `venv\Scripts\python.exe`. Without AI: `test\upgrades.py`, `test\aim.py` (input safety), `test\wake.py` (misheard name, lost and new mics), `test\off.py` (ending a session; `off.py words`
checks only the phrases), `test\talk.py` (acts while talking), `test\see.py` (finds words, notices change), `test\short.py`,
`test\session.py`, `test\monitors.py`, `test\bar.py`, `test\steps.py` (steps while Claude writes, stop, corrections), `test\ask.py` (recognises Send and Delete), `test\video.py` (add `claude` for a real session). `test\check.py` needs
spoken clips (`.wav`) in `test`. `test\live.py "request"` sends a real request, typed. `test\quality.py`: real Claude on drawn screens, is it right and how fast; run it after changing `JARVIS.md` or a model. `test\real_windows.py` takes the mouse, so it runs on GitHub.
`test\early.py`: real Claude, nothing said or done before `confirm`. `test\voice.py` uses ElevenLabs.
