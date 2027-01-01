/** Pi Desktop's local Markdown diary. */
import { readFile, readdir } from "node:fs/promises";
import { join } from "node:path";
import { Type } from "typebox";
import { getAgentDir, type ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { saveAtomic } from "../../local_files.ts";

function diaryDir(): string {
  return join(getAgentDir(), "diary");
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

export function registerDiary(pi: ExtensionAPI): void {
  pi.registerTool({
    name: "desktop_diary",
    label: "Diary",
    description:
      "The user's private Pi Desktop diary. Use add to write an entry when asked. " +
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
}
