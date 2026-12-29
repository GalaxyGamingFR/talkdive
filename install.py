"""One-command setup wizard and health checker for Talkdive (Windows & macOS).

  python install.py                  interactive setup (models, auth, voice, agent hooks)
  python install.py --check          health / doctor check (no changes made)
  python install.py --models-only    download local speech models only
  python install.py --non-interactive --auth subscription|api_key [--anthropic-key KEY] [--elevenlabs-key KEY] [--hooks]
"""
import argparse, json, os, platform, re, shutil, subprocess, sys, tarfile, tempfile, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS = [
    (
        "model",
        "tokens.txt",
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-moonshine-tiny-en-int8.tar.bz2",
        "Wake-word ASR (Moonshine Tiny, ~35 MB)",
    ),
    (
        "model-parakeet-v3",
        "tokens.txt",
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2",
        "Speech recognition (Parakeet v3, ~640 MB)",
    ),
    (
        "voice-supertonic",
        "tts.json",
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2",
        "Local voice (Supertonic-3, ~135 MB)",
    ),
]


def _say(msg):
    print(msg, flush=True)


def _ask(prompt, default=""):
    suffix = f" [{default}]" if default else ""
    try:
        ans = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        return default
    return ans or default


def _yes(prompt, default=True):
    hint = "Y/n" if default else "y/N"
    try:
        ans = input(f"{prompt} [{hint}]: ").strip().lower()
    except EOFError:
        return default
    if not ans:
        return default
    return ans in ("y", "yes", "1", "true")


def set_env_var(key, value, env_path=None):
    """Safely add or update KEY=VALUE in .env without losing other keys."""
    path = env_path or os.path.join(HERE, ".env")
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    pat = re.compile(rf"^\s*{re.escape(key)}\s*=")
    updated = False
    out = []
    for line in lines:
        if pat.match(line):
            if value is not None:
                out.append(f"{key}={value}")
            updated = True
        else:
            out.append(line)
    if not updated and value is not None:
        out.append(f"{key}={value}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + ("\n" if out else ""))
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return path


def update_settings(patch, settings_path=None):
    """Merge patch dict into settings.json (preserving existing keys)."""
    path = settings_path or os.path.join(HERE, "settings.json")
    data = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8-sig") as f:
                data = json.load(f)
        except ValueError:
            data = {}
    for k, v in patch.items():
        if v is None:
            data.pop(k, None)
        else:
            data[k] = v
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    return data


def _download_with_progress(url, dest_path, label):
    req = urllib.request.Request(url, headers={"User-Agent": "talkdive-installer/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest_path, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        last_pct = -1
        while True:
            chunk = resp.read(262144)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total > 0:
                pct = int(done * 100 / total)
                if pct >= last_pct + 5 or pct == 100:
                    last_pct = pct
                    mb = done / 1048576
                    tot_mb = total / 1048576
                    sys.stdout.write(f"\r  {label}: {mb:.1f}/{tot_mb:.1f} MB ({pct}%)   ")
                    sys.stdout.flush()
    sys.stdout.write("\n")
    sys.stdout.flush()


def _extract_strip_one(archive_path, target_dir):
    os.makedirs(target_dir, exist_ok=True)
    with tarfile.open(archive_path, "r:bz2") as tf:
        for member in tf.getmembers():
            parts = member.name.split("/", 1)
            if len(parts) < 2 or not parts[1]:
                continue
            rel = parts[1]
            dest = os.path.normpath(os.path.join(target_dir, rel))
            if not dest.startswith(os.path.abspath(target_dir)):
                continue
            if member.isdir():
                os.makedirs(dest, exist_ok=True)
            elif member.isfile():
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with tf.extractfile(member) as src, open(dest, "wb") as dst:
                    shutil.copyfileobj(src, dst)


def download_models(root=HERE):
    _say("\n[1/4] Local speech models (100% on-device wake word, ASR & voice)")
    for folder, marker, url, label in MODELS:
        target = os.path.join(root, folder)
        if os.path.exists(os.path.join(target, marker)):
            _say(f"  ok  {folder} already installed")
            continue
        fd, tmp = tempfile.mkstemp(suffix=".tar.bz2")
        os.close(fd)
        try:
            _download_with_progress(url, tmp, label)
            _say(f"  extracting into {folder}/ ...")
            _extract_strip_one(tmp, target)
            if not os.path.exists(os.path.join(target, marker)):
                raise RuntimeError(f"{marker} missing after extracting {folder}")
            _say(f"  ok  {folder} ready")
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)


def find_claude_cli():
    found = shutil.which("claude")
    if found:
        return found
    for cand in (
        os.path.expanduser("~/.local/bin/claude.exe"),
        os.path.expanduser("~/.local/bin/claude"),
        "/usr/local/bin/claude",
        "/opt/homebrew/bin/claude",
    ):
        if os.path.exists(cand):
            return cand
    return None


def doctor(root=HERE):
    """Print a concise status report of everything Talkdive needs. Returns True if ready."""
    sys.path.insert(0, root)
    import settings
    settings.reload()
    ok = True
    _say("Talkdive health check\n" + "-" * 40)
    py_ok = sys.version_info >= (3, 12)
    _say(f"  [{'ok' if py_ok else '!!'}] Python {platform.python_version()} ({sys.executable})")
    ok = ok and py_ok

    for pkg in ("sherpa_onnx", "sounddevice", "PIL", "numpy"):
        try:
            __import__(pkg)
            _say(f"  [ok] package {pkg}")
        except ImportError:
            _say(f"  [!!] package {pkg} missing (run pip install -r requirements.txt)")
            ok = False

    for folder, marker, _, label in MODELS:
        present = os.path.exists(os.path.join(root, folder, marker))
        if folder == "model-parakeet-v3" and not present:
            present = os.path.exists(os.path.join(root, "model-parakeet", "tokens.txt"))
        if folder == "voice-supertonic" and not present:
            present = os.path.exists(os.path.join(root, "voice", "model.onnx"))
        _say(f"  [{'ok' if present else '!!'}] {label}")
        ok = ok and present

    mode = str(settings.get("auth_mode") or "auto").lower()
    ak = settings.anthropic_api_key(include_environ=True)
    gk = settings.gemini_api_key(include_environ=True)
    claude_bin = find_claude_cli()
    if mode in ("api_key", "anthropic") or (mode == "auto" and settings.anthropic_api_key(include_environ=False)):
        has_k = bool(ak)
        _say(f"  [{'ok' if has_k else '!!'}] Auth: Anthropic API key ({'configured' if has_k else 'MISSING'})")
        ok = ok and has_k
    elif mode == "gemini" or (mode == "auto" and settings.gemini_api_key(include_environ=False)):
        has_k = bool(gk)
        ff = bool(shutil.which("ffmpeg"))
        _say(f"  [{'ok' if has_k else '!!'}] Auth: Google Gemini API ({'configured' if has_k else 'MISSING'})")
        _say(f"  [ok] Gemini video mode: {'native MP4 via ffmpeg' if ff else 'multi-frame JPEG (install ffmpeg for native MP4)'}")
        ok = ok and has_k
    elif claude_bin:
        _say(f"  [ok] Auth: Claude Code subscription ({claude_bin})")
    elif ak:
        _say("  [ok] Auth: Anthropic API key (from environment)")
    elif gk:
        _say("  [ok] Auth: Google Gemini API key (from environment)")
    else:
        _say("  [!!] Auth: Neither Claude Code CLI, ANTHROPIC_API_KEY, nor GEMINI_API_KEY found")
        ok = False

    el = settings.secret("ELEVENLABS_API_KEY", "elevenlabs_api_key", include_environ=True)
    _say(f"  [ok] Voice: {'ElevenLabs (+ local Supertonic-3 fallback)' if el else 'Local Supertonic-3 (free, offline)'}")

    try:
        import agents
        st = agents.hook_status()
        installed = [k for k, v in st.items() if v["installed"]]
        _say(f"  [ok] Agent hooks: {', '.join(installed) if installed else 'not installed (optional: python agents.py install)'}")
    except Exception as e:
        _say(f"  [..] Agent hooks: {e}")

    _say("-" * 40)
    _say("Ready!" if ok else "Some items need attention (run: python install.py)")
    return ok


def configure_interactive():
    _say("\n[2/4] AI backend")
    claude_bin = find_claude_cli()
    if claude_bin:
        _say(f"  Detected Claude Code CLI at: {claude_bin}")
    _say("  1) Claude subscription via Claude Code CLI (uses your existing plan)")
    _say("  2) Anthropic API key (no Claude Code required)")
    _say("  3) Google Gemini API key (free tier available, native video watching)")
    default_choice = "1" if claude_bin else "2"
    choice = _ask("Choose backend (1, 2, or 3)", default_choice)

    patch = {}
    if choice == "2":
        patch["auth_mode"] = "api_key"
        sys.path.insert(0, HERE)
        import settings
        existing = settings.secret("ANTHROPIC_API_KEY", "anthropic_api_key", include_environ=True)
        hint = "keep existing" if existing else ""
        key = _ask("Enter your ANTHROPIC_API_KEY (sk-ant-...)", hint)
        if key and key != "keep existing":
            set_env_var("ANTHROPIC_API_KEY", key)
            _say("  Saved ANTHROPIC_API_KEY to .env")
        base = _ask("Custom Anthropic base URL (leave blank for https://api.anthropic.com)", "")
        if base:
            patch["anthropic_base_url"] = base
    elif choice == "3":
        patch["auth_mode"] = "gemini"
        sys.path.insert(0, HERE)
        import settings
        existing = settings.secret("GEMINI_API_KEY", "gemini_api_key", include_environ=True)
        hint = "keep existing" if existing else ""
        _say("  Note: Google AI Studio's free tier may use prompts/screenshots to improve Google products.")
        key = _ask("Enter your GEMINI_API_KEY (from aistudio.google.com)", hint)
        if key and key != "keep existing":
            set_env_var("GEMINI_API_KEY", key)
            _say("  Saved GEMINI_API_KEY to .env")
        if not shutil.which("ffmpeg"):
            _say("  Tip: install ffmpeg for native MP4 video clips in watch/watch_live (multi-frame works without it).")
    else:
        patch["auth_mode"] = "subscription"
        if claude_bin:
            if _yes("Run `claude auth login` now if you aren't signed in yet?", default=False):
                subprocess.run([claude_bin, "auth", "login"], check=False)
        else:
            _say("  Note: install Claude Code from https://claude.ai/code and run `claude auth login`.")

    _say("\n[3/4] Voice")
    _say("  Local Supertonic-3 voice is ready and completely free.")
    if _yes("Add an optional ElevenLabs API key for cloud voices?", default=False):
        el_key = _ask("Enter ELEVENLABS_API_KEY", "")
        if el_key:
            set_env_var("ELEVENLABS_API_KEY", el_key)
            _say("  Saved ELEVENLABS_API_KEY to .env")

    # Enable CoreML by default on Apple Silicon Macs for fast local ASR.
    if sys.platform == "darwin" and platform.machine() == "arm64":
        patch.setdefault("asr_provider", "coreml")

    update_settings(patch)

    _say("\n[4/4] Coding-agent hooks (voice approvals for Claude Code & Codex; status alerts for Cursor)")
    if _yes("Install Talkdive hooks into detected ~/.claude, ~/.codex, ~/.cursor configs? (backs up first)", default=False):
        sys.path.insert(0, HERE)
        import agents
        try:
            res = agents.install_hooks()
            if res:
                _say("  Installed hooks for: " + ", ".join(res))
                if "codex" in res:
                    _say("  Note: Codex requires trusting new hooks in ~/.codex/hooks.json before they fire.")
            else:
                _say("  No ~/.claude, ~/.codex, or ~/.cursor directories found yet (run `python agents.py install` later).")
        except ValueError as e:
            _say(f"  Skipped hook install: {e}")

    _say("\nSetup complete!")
    if sys.platform == "win32":
        if _yes("Start Talkdive in the background now (and auto-start on login)?", default=True):
            subprocess.run(["powershell", "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, "restart.ps1")], check=False)
    else:
        _say("Start Talkdive with:\n  venv/bin/python HeyClaude.py")
        _say("macOS will prompt for Microphone, Accessibility, and Screen Recording on first run.")


def main():
    p = argparse.ArgumentParser(description="Talkdive installer & health checker")
    p.add_argument("--check", action="store_true", help="Run health check without changing anything")
    p.add_argument("--models-only", action="store_true", help="Download speech models and exit")
    p.add_argument("--non-interactive", action="store_true", help="Run without interactive prompts")
    p.add_argument("--auth", choices=("auto", "subscription", "api_key", "gemini"), default=None)
    p.add_argument("--anthropic-key", default=None)
    p.add_argument("--anthropic-base-url", default=None)
    p.add_argument("--gemini-key", default=None)
    p.add_argument("--elevenlabs-key", default=None)
    p.add_argument("--hooks", action="store_true", help="Install coding-agent hooks")
    args = p.parse_args()

    if args.check:
        sys.exit(0 if doctor() else 1)

    download_models()
    if args.models_only:
        return

    if args.non_interactive:
        patch = {}
        if args.auth:
            patch["auth_mode"] = args.auth
        if args.anthropic_key:
            set_env_var("ANTHROPIC_API_KEY", args.anthropic_key)
            patch.setdefault("auth_mode", "api_key")
        if args.anthropic_base_url:
            patch["anthropic_base_url"] = args.anthropic_base_url
        if args.gemini_key:
            set_env_var("GEMINI_API_KEY", args.gemini_key)
            patch.setdefault("auth_mode", "gemini")
        if args.elevenlabs_key:
            set_env_var("ELEVENLABS_API_KEY", args.elevenlabs_key)
        if patch:
            update_settings(patch)
        if args.hooks:
            sys.path.insert(0, HERE)
            import agents
            agents.install_hooks()
        doctor()
        return

    configure_interactive()


if __name__ == "__main__":
    main()
