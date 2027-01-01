/** Shared atomic write for the Markdown-backed tools. */
import { mkdir, writeFile, rename } from "node:fs/promises";
import { dirname } from "node:path";

export async function saveAtomic(path: string, content: string): Promise<void> {
  await mkdir(dirname(path), { recursive: true });
  const tmp = `${path}.tmp-${process.pid}-${Date.now()}`;
  await writeFile(tmp, content, "utf8");
  await rename(tmp, path);
}
