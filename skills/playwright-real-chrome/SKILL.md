---
name: playwright-real-chrome
description: Drive the user's real Google Chrome window/profile (existing tabs, logins, cookies) through the Playwright Extension, using the cached Playwright CLI. Use for any browser task — open tabs/URLs, read pages, click/fill, snapshot, screenshots in the user's normal Chrome — instead of launching a separate Playwright browser or using desktop GUI clicks.
---

# Playwright — control the user's real Chrome

The user has the **Playwright Extension** installed in Chrome's `Default` profile (id `mmlmfjhmonkocbjadbfplnigmagldckm`, store page https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm ). This drives their everyday Chrome window directly, with all logins intact.

## Fast path (use this)

Run the bundled wrapper — it locates the cached `playwright-core` CLI and forwards all args:

```bash
bash ~/.agents/skills/playwright-real-chrome/scripts/pw.sh <args...>
```

If it prints no session yet, attach once (session persists in the background):

```bash
bash ~/.agents/skills/playwright-real-chrome/scripts/pw.sh attach --cdp="extension://chrome/Default"
```

Session name is `chrome`. Always pass `-s=chrome` for subsequent commands.

### Common commands

```bash
PW="bash ~/.agents/skills/playwright-real-chrome/scripts/pw.sh"
$PW -s=chrome tab-list                      # list controlled tabs
$PW -s=chrome tab-new https://www.bilibili.com   # new tab in current window, navigates
$PW -s=chrome tab-select 2                  # focus tab index
$PW -s=chrome goto https://example.com      # navigate current tab
$PW -s=chrome find "收藏"                    # locate text/ref in snapshot (cheap, returns refs + URL)
$PW -s=chrome click e89                     # click ref from find/snapshot
$PW -s=chrome fill e12 "text"               # fill input
$PW -s=chrome type "text"                   # type into focused element
$PW -s=chrome press Enter
$PW -s=chrome eval "document.title"         # JS evaluation
$PW -s=chrome snapshot                      # full accessibility snapshot (can be large)
$PW -s=chrome screenshot --filename=shot.png
$PW -s=chrome tab-close 2
```

## Behaviour to expect

- Attach opens a new blank tab inside a green tab group titled **chrome** (or the session name). Only tabs in that group (opened by the session, or selected via the extension) are controllable. Existing user tabs are NOT hijacked; a click that opens a new tab (e.g. Bilibili "收藏") appears as a new controlled tab — select it with `tab-select`.
- Chrome shows a yellow "Playwright Extension started debugging this browser" infobar with **取消** (Cancel). Do not click it unless the user asks to stop.
- `tab-list` / `find` are fast; `snapshot` on heavy pages (Bilibili, YouTube, SPAs) is slow and huge — prefer `find "<text>"`, `eval`, or targeted searches over full snapshots.
- After `tab-new <url>`, the returned `Open tabs` list shows indexes; the new tab is `(current)`.

## Why it felt slow (avoid these)

1. **MCP server mismatch**: the Pi Playwright MCP (`~/.pi/agent/mcp.json`) is configured as `--browser chrome`, so `browser_*` tools launch a *separate* Playwright Chrome profile instead of this attached session. Workaround is this CLI; long-term fix is changing MCP to `--extension` (needs a Pi restart).
2. **npx startup each call**: calling `npx @playwright/mcp` or `npx playwright` re-resolves the package; the wrapper points straight at the cached `cli.js` under `%LOCALAPPDATA%\npm-cache\_npx\*\node_modules\playwright-core`.
3. **Giant snapshots**: full `snapshot` output on content-heavy Chinese sites is megabytes of YAML; use `find`/`eval` instead.
4. **Extra round trips**: chain shell commands (`click` then `eval`) in one bash call to cut latency.

## Locating the CLI manually (if wrapper path differs)

```bash
CLI=$(ls "$LOCALAPPDATA"/npm-cache/_npx/*/node_modules/playwright-core/cli.js 2>/dev/null | head -1)
node "$CLI" cli list --all          # shows profiles with the Playwright Extension installed
node "$CLI" cli attach --cdp="extension://chrome/Default"
node "$CLI" cli -s=chrome tab-list
```

No `playwright-cli` binary is on PATH by default; always invoke via `node <cli.js> cli ...`. If the cache is missing, run `npx -y @playwright/mcp@latest --version` once to populate it.
