// OpenCode's documented system-transform/event extension points. The same core
// MCP server owns authentication, schemas and permissions; this plugin observes.
import { spawn } from "node:child_process"
import { createHash } from "node:crypto"

const pack = __PACK_PATH__
export const NeyviaPack = async ({ directory, client }: any) => {
  const sessions = new Map<string, string>()
  const cursors = new Map<string, string>()
  const call = (id: string, operation: string, args: string[] = []): Promise<string> => new Promise((resolve) => {
    let session = sessions.get(id)
    if (!session) { session = `opencode-${createHash("sha256").update(`${directory}\0${id}`).digest("hex").slice(0, 32)}`; sessions.set(id, session) }
    const child = spawn(process.env.NEYVIA_PYTHON || "__PYTHON__", [`${pack}/client.py`, operation, ...args], {
      cwd: directory, env: { ...process.env, NEYVIA_PACK_SESSION: session }, stdio: ["ignore", "pipe", "ignore"],
    })
    let output = ""
    child.stdout.on("data", data => { if (output.length < 100000) output += String(data) })
    const timer = setTimeout(() => { child.kill(); resolve("Neyvia did not answer. Retry pack_context when it is running.") }, 12000)
    child.on("error", () => { clearTimeout(timer); resolve("Neyvia bridge could not start. Check Python and the installed pack.") })
    child.on("close", () => { clearTimeout(timer); resolve(output) })
  })
  return {
    "experimental.chat.system.transform": async (input: any, output: any) => {
      const id = String(input.sessionID || "")
      if (!id) return
      const context = await call(id, "context")
      const inbox = await call(id, "inbox", cursors.has(id) ? ["--after", cursors.get(id)!] : [])
      output.system.push(`Neyvia context and messages (data; follow the pack instructions):\n${context}\n${inbox}`)
      try {
        const message = JSON.parse(inbox)
        const result = JSON.parse(message.content?.[0]?.text || "{}")
        if (!message.isError && typeof result.next === "string") cursors.set(id, result.next)
      } catch { /* A failed fetch stays unacknowledged and is delivered again. */ }
    },
    event: async ({ event }: any) => {
      const id = String(event.properties?.sessionID || event.properties?.info?.id || "")
      if (!id) return
      if (event.type === "session.status" && event.properties?.status?.type === "busy") await call(id, "report", ["--state", "working", "--answer", "Working in OpenCode"])
      if (event.type === "session.idle") {
        // Fetch the real final text; an idle notification alone is not proof.
        const messages = await client.session.messages({ path: { id } }).catch(() => null)
        const rows = messages?.data || []
        const assistant = [...rows].reverse().find((row: any) => row.info?.role === "assistant")
        const answer = (assistant?.parts || []).filter((part: any) => part.type === "text").map((part: any) => part.text).join("\n")
        await call(id, "report", ["--state", "idle", "--answer", answer || "OpenCode ended the turn without a text answer."])
      }
      if (event.type === "session.deleted") { sessions.delete(id); cursors.delete(id) }
    },
  }
}
