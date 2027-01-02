/**
 * Tools for the dedicated Pi Desktop session only (loaded with --extension).
 *
 * Reminders and Diary normally expose only slash commands, so the model has no
 * tool for them and never sees diary content. These wrappers give the desktop
 * assistant explicit tools backed by the same files:
 *   - reminders bank: %agentDir%/reminders/bank.md (PI_REMINDER_BANK overrides)
 *   - diary:          %agentDir%/diary/YYYY-MM-DD.md (PI_DIARY_DIR overrides)
 */
import { mkdir, readFile, readdir, writeFile, rename } from "node:fs/promises";
import { dirname, join } from "node:path";
import { homedir } from "node:os";
import { Type } from "typebox";
import { getAgentDir, type ExtensionAPI } from "@earendil-works/pi-coding-agent";

function agentDir(): string {
  try {
    return getAgentDir();
  } catch {
    return process.env.PI_CODING_AGENT_DIR?.trim() || join(homedir(), ".pi", "agent");
  }
}

function reminderBankPath(): string {
  return process.env.PI_REMINDER_BANK?.trim() || join(agentDir(), "reminders", "bank.md");
}

function diaryDir(): string {
  return process.env.PI_DIARY_DIR?.trim() || join(agentDir(), "diary");
}

function voiceControlPath(): string {
  return process.env.PI_DESKTOP_VOICE_CONTROL?.trim() ||
    join(process.env.LOCALAPPDATA || homedir(), "PiDesktop", "voice_control.json");
}

function voiceAckPath(): string {
  return join(dirname(voiceControlPath()), "voice_control_ack.json");
}

function stripMarkup(text: string): string {
  return text.replace(/\{[^{}:]+:([^{}]*)\}/g, "$1").replace(/[{}]/g, "");
}

type ReminderItem = {
  n: number;
  line: number;
  category: string;
  done: boolean;
  kind: "task" | "event" | "goal" | "dream";
  date?: string;
  text: string;
};

function parseReminders(raw: string): { lines: string[]; items: ReminderItem[]; unreadable: number } {
  const lines = raw.replace(/^\uFEFF/, "").split(/\r?\n/);
  const items: ReminderItem[] = [];
  let category = "";
  let unreadable = 0;
  for (let index = 0; index < lines.length; index++) {
    const line = lines[index] ?? "";
    const heading = /^##\s+(.+?)\s*$/.exec(line);
    if (heading) {
      category = heading[1].trim();
      continue;
    }
    if (!/^\s*-\s*\[( |x|X)\]/.test(line)) continue;
    const match = /^\s*-\s*\[( |x|X)\]\s+(.*)$/.exec(line);
    if (!match) {
      unreadable++;
      continue;
    }
    const done = match[1].toLowerCase() === "x";
    let body = match[2].trim();
    let kind: ReminderItem["kind"] = "task";
    let date: string | undefined;

    if (body.startsWith("@event")) {
      kind = "event";
      body = body.slice(6).trim();
      const eventDate = /^(\d{4}-\d{2}-\d{2})\s+(.*)$/.exec(body);
      if (eventDate) {
        date = eventDate[1];
        body = eventDate[2].trim();
      }
    } else if (body.startsWith("@goal")) {
      kind = "goal";
      body = body.slice(5).trim();
      const goalDate = /^(\d{4}-\d{2}-\d{2})\s*-?\s*(.*)$/.exec(body);
      if (goalDate) {
        date = goalDate[1];
        body = goalDate[2].trim();
      }
    } else if (body.startsWith("@dream")) {
      kind = "dream";
      body = body.slice(6).trim();
    } else {
      const taskDate = /^(\d{4}-\d{2}-\d{2})\s+(.*)$/.exec(body);
      if (taskDate) {
        date = taskDate[1];
        body = taskDate[2].trim();
      }
    }
    if (!date && kind === "task") {
      unreadable++;
      continue;
    }
    items.push({
      n: items.length + 1,
      line: index,
      category: category || "Uncategorized",
      done,
      kind,
      date,
      text: stripMarkup(body),
    });
  }
  return { lines, items, unreadable };
}

async function saveAtomic(path: string, content: string): Promise<void> {
  await mkdir(dirname(path), { recursive: true });
  const tmp = `${path}.tmp-${process.pid}-${Date.now()}`;
  await writeFile(tmp, content, "utf8");
  await rename(tmp, path);
}

function validIsoDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const d = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === value;
}

function todayIso(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

function insertUnderCategory(lines: string[], category: string, entry: string): string[] {
  const out = [...lines];
  const wanted = category.trim().toLowerCase();
  let sectionEnd = -1;
  let inside = false;
  for (let i = 0; i < out.length; i++) {
    const heading = /^##\s+(.+?)\s*$/.exec(out[i] ?? "");
    if (heading) {
      if (inside) break;
      if (heading[1].trim().toLowerCase() === wanted) {
        inside = true;
        sectionEnd = i;
      }
      continue;
    }
    if (inside) sectionEnd = i;
  }
  if (sectionEnd >= 0) {
    // Insert after the last non-empty line of the section.
    while (sectionEnd > 0 && !(out[sectionEnd] ?? "").trim()) sectionEnd--;
    out.splice(sectionEnd + 1, 0, entry);
    return out;
  }
  if (out.length > 0 && (out[out.length - 1] ?? "").trim() !== "") out.push("");
  out.push(`## ${category.trim()}`, entry);
  return out;
}

function formatReminder(item: ReminderItem): string {
  const box = item.done ? "[x]" : "[ ]";
  const date = item.date ? ` ${item.date}` : "";
  const tag = item.kind === "task" ? "" : ` @${item.kind}`;
  return `#${item.n} ${box}${tag}${date} [${item.category}] ${item.text}`;
}

function reminderList(raw: string, view: string, includeDone: boolean): string {
  const { items, unreadable } = parseReminders(raw);
  const today = todayIso();
  let selected = items;
  if (!includeDone) selected = selected.filter((item) => !item.done);
  if (view === "today") {
    selected = selected.filter((item) => item.date !== undefined && item.date <= today);
    selected.sort((a, b) => (a.date || "9999").localeCompare(b.date || "9999"));
  } else if (view === "upcoming") {
    selected = selected.filter((item) => item.done || item.date === undefined || item.date >= today);
    selected.sort((a, b) => (a.date || "9999").localeCompare(b.date || "9999"));
  }
  if (!selected.length) return `No reminders in view "${view}".${unreadable ? ` (${unreadable} unreadable lines)` : ""}`;
  return selected.map(formatReminder).join("\n") + (unreadable ? `\n(${unreadable} unreadable lines)` : "");
}

type DiaryEntry = { iso: string; time: string; text: string };

function parseDiary(iso: string, raw: string): DiaryEntry[] {
  const out: DiaryEntry[] = [];
  let time: string | undefined;
  let body: string[] = [];
  const flush = () => {
    if (time !== undefined) {
      const text = body.join("\n").trim();
      if (text) out.push({ iso, time, text });
    }
    time = undefined;
    body = [];
  };
  for (const line of raw.replace(/^\uFEFF/, "").split(/\r?\n/)) {
    const heading = /^## (\d{2}:\d{2})\s*$/.exec(line);
    if (heading) {
      flush();
      time = heading[1];
      continue;
    }
    if (time !== undefined) body.push(line);
  }
  flush();
  return out;
}

async function diaryDayFiles(): Promise<string[]> {
  try {
    const names = await readdir(diaryDir());
    return names.filter((name) => /^\d{4}-\d{2}-\d{2}\.md$/.test(name)).sort().reverse();
  } catch (error: any) {
    if (error?.code === "ENOENT") return [];
    throw error;
  }
}

async function appendDiary(text: string): Promise<string> {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  const iso = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  const hhmm = `${pad(now.getHours())}:${pad(now.getMinutes())}`;
  const path = join(diaryDir(), `${iso}.md`);
  let existing = "";
  try {
    existing = await readFile(path, "utf8");
  } catch (error: any) {
    if (error?.code !== "ENOENT") throw error;
  }
  const body = text.trim();
  if (!existing.trim()) {
    await saveAtomic(path, `# Diary — ${iso}\n\n## ${hhmm}\n${body}\n`);
  } else {
    const prefix = existing.endsWith("\n\n") ? "" : existing.endsWith("\n") ? "\n" : "\n\n";
    await saveAtomic(path, `${existing}${prefix}## ${hhmm}\n${body}\n`);
  }
  return `${iso} ${hhmm}`;
}

async function recentDiary(limit: number): Promise<DiaryEntry[]> {
  const out: DiaryEntry[] = [];
  for (const name of await diaryDayFiles()) {
    const iso = name.slice(0, 10);
    const entries = parseDiary(iso, await readFile(join(diaryDir(), name), "utf8"));
    for (let i = entries.length - 1; i >= 0 && out.length < limit; i--) out.push(entries[i]);
    if (out.length >= limit) break;
  }
  return out;
}

async function searchDiary(query: string): Promise<DiaryEntry[]> {
  const needle = query.toLowerCase();
  const out: DiaryEntry[] = [];
  for (const name of await diaryDayFiles()) {
    const iso = name.slice(0, 10);
    const entries = parseDiary(iso, await readFile(join(diaryDir(), name), "utf8"));
    for (let i = entries.length - 1; i >= 0; i--) {
      if (entries[i].text.toLowerCase().includes(needle)) out.push(entries[i]);
    }
  }
  return out;
}

export default function desktopTools(pi: ExtensionAPI): void {
  pi.registerTool({
    name: "desktop_reminders",
    label: "Reminders",
    description:
      "The user's local Reminders extension bank (same bank.md as /reminders). " +
      "Use only for important reminders the user might forget when there are too many important things—not routine to-dos. " +
      "Actions: list (view today|upcoming|all, include_done), add (category, date YYYY-MM-DD, text), done (number), reopen (number).",
    promptSnippet: "Use desktop_reminders for the user's important reminders; it shares the Reminders extension bank.",
    promptGuidelines: [
      "Use desktop_reminders when the user asks to view, add, complete, or reopen an important reminder; do not use it for ordinary daily to-dos.",
      "Read output #numbers from desktop_reminders list before marking an item done or reopened.",
    ],
    parameters: Type.Object({
      action: Type.String({ description: "list | add | done | reopen" }),
      view: Type.Optional(Type.String({ description: "For list: today | upcoming | all (default today)" })),
      include_done: Type.Optional(Type.Boolean({ description: "For list: include completed items" })),
      category: Type.Optional(Type.String({ description: "For add: category/section name (default Personal)" })),
      date: Type.Optional(Type.String({ description: "For add: due date YYYY-MM-DD" })),
      text: Type.Optional(Type.String({ description: "For add: reminder text" })),
      number: Type.Optional(Type.Integer({ description: "For done/reopen: #number from list" })),
    }, { additionalProperties: false }),
    async execute(_id, args) {
      const action = String(args.action || "").toLowerCase();
      const path = reminderBankPath();
      try {
        if (action === "list") {
          let raw = "";
          try {
            raw = await readFile(path, "utf8");
          } catch (error: any) {
            if (error?.code !== "ENOENT") throw error;
          }
          const view = String(args.view || "today").toLowerCase();
          const text = reminderList(raw, view, Boolean(args.include_done));
          return { content: [{ type: "text", text }], details: { action, path, view } };
        }
        let raw = "";
        try {
          raw = await readFile(path, "utf8");
        } catch (error: any) {
          if (error?.code !== "ENOENT") throw error;
        }
        const { lines, items } = parseReminders(raw);
        if (action === "add") {
          const text = String(args.text || "").trim();
          const date = String(args.date || "").trim();
          const category = String(args.category || "Personal").trim() || "Personal";
          if (!text) throw new Error("Reminder text is required.");
          if (!validIsoDate(date)) throw new Error("A valid YYYY-MM-DD date is required.");
          const entry = `- [ ] ${date} ${text}`;
          const updated = insertUnderCategory(lines, category, entry);
          const saved = updated.join("\n").replace(/\n+$/, "") + "\n";
          await saveAtomic(path, saved);
          return { content: [{ type: "text", text: `Added reminder: ${date} [${category}] ${text}` }], details: { action, path, date, category } };
        }
        if (action === "done" || action === "reopen") {
          const number = Number(args.number);
          const item = items.find((candidate) => candidate.n === number);
          if (!item) throw new Error(`No reminder #${args.number}. List reminders first to get the current #number.`);
          const wantDone = action === "done";
          if (item.done === wantDone) return { content: [{ type: "text", text: `#${number} is already ${wantDone ? "done" : "open"}.` }], details: { action, number } };
          const updated = [...lines];
          updated[item.line] = (updated[item.line] ?? "").replace(/\[[ xX]\]/, wantDone ? "[x]" : "[ ]");
          await saveAtomic(path, updated.join("\n").replace(/\n+$/, "") + "\n");
          return { content: [{ type: "text", text: `${wantDone ? "Marked done" : "Reopened"} #${number}: ${item.text}` }], details: { action, number } };
        }
        throw new Error("Unknown action. Use list, add, done, or reopen.");
      } catch (error: any) {
        return { content: [{ type: "text", text: `Reminders error: ${error?.message || String(error)}` }], details: { action, isError: true }, isError: true };
      }
    },
  });

  pi.registerTool({
    name: "desktop_diary",
    label: "Diary",
    description:
      "The user's private local Diary extension (same files as /diary). Use add to write an entry when asked. " +
      "Only use recent or search when the user explicitly asks to read/search their diary. Actions: add (text), recent (limit), search (query).",
    promptSnippet: "Use desktop_diary to write diary entries; read/search diary only on explicit user request.",
    promptGuidelines: [
      "Diary content is private: never read, search, or mention diary entries unless the user explicitly asks you to.",
      "Use desktop_diary add when the user asks to add/write/dictate a diary entry; keep the user's first-person wording.",
    ],
    parameters: Type.Object({
      action: Type.String({ description: "add | recent | search" }),
      text: Type.Optional(Type.String({ description: "For add: diary entry text" })),
      limit: Type.Optional(Type.Integer({ description: "For recent: number of entries (1-20)" })),
      query: Type.Optional(Type.String({ description: "For search: text to find" })),
    }, { additionalProperties: false }),
    async execute(_id, args) {
      const action = String(args.action || "").toLowerCase();
      try {
        if (action === "add") {
          const text = String(args.text || "").trim();
          if (!text) throw new Error("Diary text is required.");
          const when = await appendDiary(text);
          return { content: [{ type: "text", text: `Diary entry saved (${when}).` }], details: { action, when } };
        }
        if (action === "recent") {
          const limit = Math.max(1, Math.min(20, Number(args.limit) || 5));
          const entries = await recentDiary(limit);
          const text = entries.length ? entries.map((e) => `[${e.iso} ${e.time}] ${e.text}`).join("\n\n") : "No diary entries yet.";
          return { content: [{ type: "text", text }], details: { action, count: entries.length } };
        }
        if (action === "search") {
          const query = String(args.query || "").trim();
          if (!query) throw new Error("Search query is required.");
          const entries = await searchDiary(query);
          const text = entries.length ? entries.slice(0, 20).map((e) => `[${e.iso} ${e.time}] ${e.text}`).join("\n\n") : "No matching diary entries.";
          return { content: [{ type: "text", text }], details: { action, count: entries.length } };
        }
        throw new Error("Unknown action. Use add, recent, or search.");
      } catch (error: any) {
        return { content: [{ type: "text", text: `Diary error: ${error?.message || String(error)}` }], details: { action, isError: true }, isError: true };
      }
    },
  });

  pi.registerTool({
    name: "desktop_voice_capture",
    label: "Voice capture",
    description:
      "Turn this bot's microphone/voice capture on or off, toggle it, or check its status (actions: on | off | toggle | status). " +
      "Applies immediately and never aborts or interrupts an in-flight assistant task.",
    promptSnippet: "Use desktop_voice_capture to switch this bot's voice capture on/off yourself (on | off | toggle | status).",
    promptGuidelines: [
      "Use desktop_voice_capture when the user asks you to turn voice capture / the microphone on or off yourself, or to check whether it is on.",
      "Toggling voice capture does not interrupt a running task; confirm the resulting state briefly.",
    ],
    parameters: Type.Object({
      action: Type.String({ description: "on | off | toggle | status" }),
    }, { additionalProperties: false }),
    async execute(_id, args) {
      const action = String(args.action || "").trim().toLowerCase();
      const supported = action === "on" || action === "off" || action === "toggle" || action === "status";
      if (!supported) {
        return { content: [{ type: "text", text: "Unknown action. Use on, off, toggle, or status." }], details: { action, isError: true }, isError: true };
      }
      const control = voiceControlPath();
      const ackPath = voiceAckPath();
      const myPid = process.ppid;
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
      try {
        await saveAtomic(control, JSON.stringify({ id, action, pid: myPid }));
      } catch (error: any) {
        return { content: [{ type: "text", text: `Voice capture error: ${error?.message || String(error)}` }], details: { action, isError: true }, isError: true };
      }
      const deadline = Date.now() + 2500;
      while (Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 50));
        try {
          const ack = JSON.parse(await readFile(ackPath, "utf8"));
          if (ack && ack.id === id && Number(ack.pid) === myPid) {
            if (!ack.ok) {
              return { content: [{ type: "text", text: `Voice capture error: ${ack.detail || "request failed"}` }], details: { action, enabled: ack.enabled, isError: true }, isError: true };
            }
            const state = ack.enabled ? "ON" : "OFF";
            const text = action === "status" ? `Voice capture is currently ${state}.` : `Voice capture is now ${state}.`;
            return { content: [{ type: "text", text }], details: { action, enabled: Boolean(ack.enabled), pid: myPid } };
          }
        } catch {
          // Ack not written yet (or unreadable mid-write); keep polling.
        }
      }
      return {
        content: [{ type: "text", text: "Voice capture request timed out: the mascot did not answer. It may be running an older build and need a restart to load this skill." }],
        details: { action, pid: myPid, isError: true },
        isError: true,
      };
    },
  });
}
