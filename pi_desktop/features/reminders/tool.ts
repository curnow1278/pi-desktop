/** Pi Desktop's dated reminder bank. */
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { Type } from "typebox";
import { getAgentDir, type ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { saveAtomic } from "../../local_files.ts";

function reminderBankPath(): string {
  return join(getAgentDir(), "reminders", "bank.md");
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

export function registerReminders(pi: ExtensionAPI): void {
  pi.registerTool({
    name: "desktop_reminders",
    label: "Reminders",
    description:
      "The user's Pi Desktop reminder bank. " +
      "Use only for important reminders the user might forget when there are too many important things—not routine to-dos. " +
      "Actions: list (view today|upcoming|all, include_done), add (category, date YYYY-MM-DD, text), done (number), reopen (number).",
    promptSnippet: "Use desktop_reminders for the user's important reminders stored in Pi Desktop.",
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
}
