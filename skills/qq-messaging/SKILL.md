---
name: qq-messaging
description: Drive Windows QQ (QQNT) with Agent Desktop to open a conversation and send a message, including launch, account selection and login. Use when the user asks to text/message someone on QQ or to operate the QQ window.
---

# QQ messaging via Agent Desktop (verified procedure)

Prefer Agent Desktop tools; only use screenshots/desk.ps1 when a step explicitly says so.

## 0. Delivery modes
- In headless mode, foreground activation, absolute pointer input, and clipboard writes can be refused. Prefer accessibility refs and window-relative targets for headless work.
- If Pi Desktop's server was explicitly configured in headed mode, foreground input and clipboard writes are available where the server and Windows support them. Treat clipboard contents as private and change them only as needed for the requested task.
- `desktop_click` on unnamed groups/images can be `AMBIGUOUS_TARGET` or a no-op on static text. Named buttons/checkboxes/menuitems work.
- Coordinates: `desktop_list_windows` bounds + agent-desktop window screenshot pixels line up (screenshot is the physical window content, e.g. 2880x1824 for a 2906x1850 window at -13,-13). For real OS clicks via `tools/desk.ps1`, use absolute screen px = window.x + window-relative px.

## 1. Launch / find QQ
1. `desktop_list_windows` → look for `QQ.exe`.
2. If missing: `desktop_launch({ app: "C:\\Program Files\\Tencent\\QQNT\\QQ.exe", timeout: 20000 })` (no `activate`).

## 2. Login / account selection (only if a login window is showing)
1. `desktop_snapshot` the QQ window; click button `更多账号` → view "选择要同时登录的账号".
2. Clicking `添加账号` via semantic click does NOT work. Use `tools/desk.ps1 -Action click -X <sx> -Y <sy>` on the "+" tile center in the window screenshot (plus tile centre was window-relative ~(319,192) for the 640x920 chooser window).
3. Password-login view appears:
   - `desktop_click` the `展开账号列表` button; saved accounts appear as `menuitem "<QQ number>"`; click the requested one.
   - Focus password box with a real click (`desk.ps1`) at the input centre (was window-relative ~(322,458)), then let the user type the password themselves.
   - Tick `checkbox "已阅读并同意 服务协议 和 隐私政策"` with `desktop_click` on its ref (a physical click once failed to register; semantic toggle works).
   - `desktop_click` the `登录` button ref → wait ~4 s → `desktop_list_windows` should show a large QQ main window with a new id.

## 3. Open a conversation
1. `desktop_snapshot({ window_id, max_depth: 40 })` — default depth 10 hides chat names. Names then appear as `statictext` under `window "会话列表"`.
2. If the chat is already open in another window, just use that window.
3. To select a conversation, prefer semantic click on its named element; if the row doesn't respond, take a window screenshot, locate the row, and click it. (Verified working: `tools/desk.ps1 -Action click -X 290 -Y 220` on the first row of the list at the top-left.)

## 4. Send a message (the chat input is not in the UIA tree — this part is fixed)
1. Focus the input box: `desktop_mouse_click({ window_id, window_xy: "<x>,<y>", button: "left" })` on the message-entry area (bottom-left of the chat pane; for the maximized 2906x1850 window ~(877,1597) works). This uses semantic hit-testing but does put the caret in the box.
2. Type text: `desktop_press({ window_id, combo: "<char>" })` one character at a time (letters, digits; "h","e","l","l","o"). `desktop_type` needs a snapshot ref (unavailable), and headless clipboard paste can be refused. Non-letter characters/Chinese were not verified with this route — for those consider `desktop_press` per character or ask the user.
3. Send with `desktop_press({ window_id, combo: "enter" })`.
   - IMPORTANT: `combo: "return"` delivered but did NOT send. Use `"enter"`.
4. Verify with a window screenshot (`desktop_screenshot({ window_id })`): the sent bubble should appear on the right and the input box should clear. (Snapshot can't see chat messages, so one screenshot is justified here.)

## Quick recap (short message, chat already open)
1. `desktop_mouse_click window_id, window_xy` on input area
2. `desktop_press` per character
3. `desktop_press combo "enter"`
4. screenshot to confirm
