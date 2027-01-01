/** Ask this mascot to toggle its own microphone without interrupting a task. */
import { readFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { Type } from "typebox";
import { getAgentDir, type ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { saveAtomic } from "../../local_files.ts";

function voiceControlPath(): string {
  return process.env.PI_DESKTOP_VOICE_CONTROL?.trim() ||
    join(dirname(getAgentDir()), "voice_control.json");
}

export function registerVoiceCapture(pi: ExtensionAPI): void {
  pi.registerTool({
    name: "desktop_voice_capture",
    label: "Voice capture",
    description: "Turn this bot's microphone/voice capture on or off, toggle it, or check its status (actions: on | off | toggle | status). Applies immediately and never interrupts an in-flight assistant task.",
    promptSnippet: "Use desktop_voice_capture to switch this bot's voice capture on/off yourself (on | off | toggle | status).",
    promptGuidelines: [
      "Use desktop_voice_capture when the user asks you to turn voice capture or the microphone on/off, or to check whether it is on.",
      "Toggling voice capture does not interrupt a running task; confirm the resulting state briefly.",
    ],
    parameters: Type.Object({
      action: Type.Union([Type.Literal("on"), Type.Literal("off"), Type.Literal("toggle"), Type.Literal("status")]),
    }, { additionalProperties: false }),
    async execute(_id, args) {
      const { action } = args;
      const control = voiceControlPath();
      // The mascot lives in the parent desktop process, not this Pi RPC child.
      const myPid = process.ppid;
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
      try {
        await saveAtomic(control, JSON.stringify({ id, action, pid: myPid }));
      } catch {
        return { content: [{ type: "text", text: "Voice capture error: could not write the control request." }], details: { action, isError: true }, isError: true };
      }
      const deadline = Date.now() + 2500;
      while (Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 50));
        try {
          const ack = JSON.parse(await readFile(join(dirname(control), "voice_control_ack.json"), "utf8"));
          if (ack?.id === id && Number(ack.pid) === myPid) {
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
        content: [{ type: "text", text: "Voice capture request timed out: the mascot did not answer. Restart Pi Desktop to load this tool." }],
        details: { action, pid: myPid, isError: true },
        isError: true,
      };
    },
  });
}
