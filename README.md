# Pi Desktop DeepSeek — Windows development build

Pi Desktop is a Windows mascot that runs its own Pi session. This build uses the existing Pi user profile for authentication, tools and MCP, but has its own workspace and conversation files. Unlike the older public release, it does **not** create an isolated Pi profile or run a first-run setup wizard.

## Run

Use Windows with Python 3.10+ and Tk, Node.js 22.19+, and Pi (tested with 1.12.0):

```powershell
npm install -g @earendil-works/pi-coding-agent@1.12.0
pi auth login deepseek
py -3.13 desktop.py
```

The default is `deepseek/deepseek-flash` with low thinking. The mascot's **Model** and **Thinking** menus show the available choices and save your preferences. If you already have a Windows Startup shortcut, keep it pointed at the root `desktop.py` (using `pythonw.exe` for no console).

For voice input, use the same Python interpreter to install `faster-whisper`, `sounddevice`, `numpy` and `vosk` (`py -3.13 -m pip install faster-whisper sounddevice numpy vosk`). Voice capture is off by default on a fresh setup. Typed chat doesn't need these packages.

## Controls

- **Alt+/** opens or refocuses the input. With voice capture off, you can also choose **Type a message** in the right-click menu. **Enter** sends, **Shift+Enter** adds a line, and **Esc** closes the box. Typed drafts never auto-send or time out.
- When voice capture is on, **Alt+/** or **“Hey Pi”** starts dictation. Audio chunks close after **0.5 seconds of quiet**. Prompts auto-send after **3 seconds without transcript changes** regardless of punctuation. In **Long input mode**, pauses don't send prompts: press Enter or say **“send”**. The normal dictation idle timeout is 60 seconds after the assistant settles, or 5 minutes in long input mode.
- While a task is unfinished, the mascot shows up to the three most recent messages you submitted. Spoken endings such as **“that's all”** stay visible, but are stripped from the prompt when they trigger auto-send. This is only a display history: while interrupting, only the latest replacement prompt is sent.
- **Auto-listen after reply** (on by default) resumes dictation only when capture is on. The **Speech-to-text** menu offers **DeepSeek STT (cloud)**, **ElevenLabs Scribe v2 (cloud)**, and **Local Whisper (offline)**. The choice is saved and applies to the next utterance. Cloud failures fall back to local Whisper. Wake detection uses local Whisper by default.
- Say or type **“move to top left”**, **“move to center”**, **“move to 400, 250”**, or **“move home”**. Coordinates are the top-left of the resting mascot window on the Windows virtual desktop and may be negative. The input box follows without moving the mouse or taking focus.
- **Open history** hands this bot's session to Pi's TUI in Windows Terminal (or a new console). Closing the TUI returns control to the mascot. **Duplicate mascot**, **Restart mascot**, and **Quit mascot** also work as local typed or spoken commands.
- **Esc** closes input or stops a running task when the mascot has focus. Right-click also provides model, thinking, voice capture and display preferences. Long replies can be scrolled with the mouse wheel.

## MCP

The mascot and history TUI use Pi's native MCP support. Keep personal server definitions (including Obsidian vault paths) in `~/.pi/agent/mcp.json`; put desktop-only overrides in `%LOCALAPPDATA%\PiDesktop\workspace\.pi\mcp.json`. This doesn't change the coding Pi configuration. Keep that workspace under your control; the desktop launcher trusts its project configuration.

To opt into foreground-capable Agent Desktop on that workspace, copy your existing `agent-desktop` server definition into the workspace `mcp.json` and change its `args` from `["mcp"]` to `["mcp", "--headed"]`. Keep any existing `env`, `cwd` or other launch arguments. Use only on a desktop you intend Pi to operate: headed mode allows focus changes and real keyboard, pointer and supported clipboard operations. Windows integrity boundaries, tool preconditions, and unsupported platform features still apply. To restore the default headless behavior, remove `--headed`. Restart the mascot after a change; `/mcp` in the history TUI shows server status.

## Data and privacy

- Local preferences, workspace, sessions, voice models, and logs live in `%LOCALAPPDATA%\PiDesktop`. Pi's chat auth and shared reminder/diary/memory data stay in its user profile. Standard Pi tools can access files available to the Windows account; a separate session is not a sandbox.
- Cloud dictation sends recorded audio only to the selected provider. **ElevenLabs Scribe v2** reads `ELEVENLABS_API_KEY` from the environment and uses automatic language detection. The key is not saved in Pi Desktop's settings. **DeepSeek STT** uses its existing key setup and `https://api.deepseek.com/v1/tools/asr` by default (`DEEPSEEK_STT_BASE_URL` and `DEEPSEEK_STT_LANGUAGE` can override that setup).
- Select **Local Whisper (offline)** to keep dictation audio local, or disable capture to leave the microphone off. `PI_DESKTOP_STT_ENGINE=deepseek|elevenlabs|whisper` overrides the saved dictation choice; `PI_DESKTOP_WAKE_ENGINE=whisper|vosk|porcupine|auto` controls wake-word detection. `PI_DESKTOP_VOICE_CAPTURE=0` starts with capture off; `PI_DESKTOP_TTS=1` opts into spoken replies.
- The development ZIP contains only allowlisted app source, bundled skills and assets. It does **not** contain credentials, preferences, workspace MCP configuration, sessions, voice models, logs, caches, or generated previews.

## Project layout

- `desktop.py` — stable launcher for the mascot and its history subprocess.
- `pi_desktop/kernel/` — Windows app lifecycle, bot coordination and shared paths.
- `pi_desktop/features/chat/` — mascot UI, rendering and movement.
- `pi_desktop/features/voice/` — wake detection, dictation, language and TTS.
- `pi_desktop/features/history/` — history subprocess bridge.
- `pi_desktop/integrations/pi/` — Pi launcher/RPC and bundled desktop tools; `integrations/windows/` provides hotkeys and focus handling.
- `assets/`, `skills/` — runtime assets and Pi skills. Bundled skills load into desktop sessions without rewriting the user skill store.
- `tests/`, `scripts/` — Windows regression suite and reproducible packaging script.

```powershell
py -3.13 -B -m unittest discover -s tests
py -3.13 -B scripts/package_latest.py
```

The package is written to `dist/pi-desktop-deepseek-latest-windows.zip`.
