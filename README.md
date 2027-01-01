# Pi Desktop for Windows

Pi Desktop is a standalone animated companion that runs a dedicated Pi session. This source release includes the `desktop_tools.ts` extension; the launcher loads it automatically. Do not install the extension into your regular Pi profile.

## Install and set up

1. Install Python 3.10+ with Tk and Node.js 22.19+ on Windows. Install a compatible Pi CLI (tested with 1.12.0):

   ```powershell
   npm install -g @earendil-works/pi-coding-agent@1.12.0
   ```

2. Extract the ZIP and open PowerShell in its `pi-desktop` folder. Run:

   ```powershell
   python desktop.py
   ```

3. The first-run wizard asks how Pi should address you. Leave it blank for neutral language. A name or nickname is stored in the local Desktop profile and included in the instructions sent to the model you choose.
4. **Pi provider:** Enter its [Pi provider ID](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/providers.md) and click **Open Pi sign-in**. Complete the login in Pi's terminal or browser. You can request the API-key flow if the provider supports it. Pi stores the credentials in the Desktop profile, not in this folder. You can sign in to more than one provider.
5. **Your own router:** Click **Add custom router**, then enter its label, base URL, protocol and exact model ID. Supported protocols are OpenAI Chat Completions, OpenAI Responses, and Anthropic Messages. Use HTTPS (HTTP is accepted only for loopback). No service or URL is prefilled. The wizard sets the new provider ID so you can click **Open Pi sign-in** and enter its key in Pi's terminal. To add another model to the same router, repeat with the same label, URL, and protocol. Use a new label for a different endpoint so the old endpoint's credentials are not reused.
6. Select a model and click **Save and start**. No provider or model is selected for you. Model discovery checks Pi's local configuration; it does not send a chat prompt or verify the router's remote API. If the catalog is empty after adding a provider, finish its Pi sign-in and click **Refresh models**.

To reconfigure, quit the mascot and run `python desktop.py --setup`. **Cancel** does not start the mascot or change the saved name/model. A sign-in or router you already saved stays in the Desktop profile. For advanced Pi authentication commands, pass `--agent-dir "$env:LOCALAPPDATA\PiDesktopCompanion\agent"` before the command, for example `pi --agent-dir "$env:LOCALAPPDATA\PiDesktopCompanion\agent" auth logout openai`.

## Memory, reminders, and diary

All three tools are bundled and start empty in a new profile:

- **Memory:** Say or type “Remember that I prefer brief replies,” “What do you remember about my reply preferences?”, or “Forget that preference.” You can also ask to correct a saved memory. Lookups use local text search; there is no separate AI or embedding service, automatic memory capture, or background recall.
- **Reminders:** Ask to add a dated reminder, list today's or upcoming reminders, or mark one done or reopen it. The reminder list does not schedule Windows notifications.
- **Diary:** Ask Pi to write an entry, show recent entries, or search for a phrase. Pi is instructed to read or search the diary only when you explicitly ask.

The Desktop stores are `agent\memory\memories.sqlite`, `agent\reminders\bank.md`, and `agent\diary\` under the Desktop profile. They do not import or sync existing Pi/Mem0 data. Forgetting a memory removes it from the memory store, not from earlier conversation transcripts.

## Privacy and storage

- The ZIP contains application source and instructions only. It does not contain `auth.json`, router configuration, conversation history, memory, reminders, diaries, voice models, or logs.
- `%LOCALAPPDATA%\PiDesktopCompanion` holds the local Desktop profile, sessions, and options. Pi manages its credentials in `agent\auth.json`; do not share that file. Desktop does not import your normal Pi credentials, provider environment variables, project instructions, extensions, or MCP servers. Startup does not create a Windows login shortcut.
- These tools store data locally, but when you use them in chat, your selected provider receives your prompts, relevant conversation context, and tool results used in the response. A third-party router may forward that data to an upstream provider. The local profile is separate from your coding profile, but **it is not a filesystem sandbox**: Pi's standard tools can access files available to your Windows account.

## Controls

- Press **Alt+/** to summon the mascot. Right-click → **Type a message** to chat without the microphone. The same menu has model selection, options, history, and quit. While the mascot or its input has focus, **Esc** can stop the current task.
- Voice capture is off by default. If enabled from the mascot menu, command dictation uses Windows Voice Typing (**Win+H**), which is subject to Windows speech/privacy settings. Typed chat does not require the microphone or extra Python packages.
- To use a local **“Hey Pi”** wake detector, install `faster-whisper` and `sounddevice` (`python -m pip install faster-whisper sounddevice`). The first Whisper use may download the model; models are not bundled. You can set `PI_DESKTOP_WAKE_ENGINE=whisper` to select this engine explicitly. Keep **Voice capture** off to avoid microphone use.
