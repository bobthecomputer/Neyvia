// Neyvia coach for OpenCode runs (first tuned for DeepSeek V4.1 Flash).
//
// The bridge (src/grant_agent/opencode_bridge.py --coach) copies this file into
// <workspace>/.agent_control/opencode-coach/config/plugin/ and points OPENCODE_CONFIG_DIR there.
// Its rules reach the model as instructions; this plugin adds hints inside the run, at the moment
// they matter, from the tool results themselves:
// - after a code edit: run something that exercises it before answering (once until a command runs);
// - a shell mismatch: name the shell that actually answered and the syntax it needs;
// - a Python traceback: point at the frame that raised it;
// - a failing command right before the answer: say so instead of claiming success.
// No dependencies: OpenCode loads it as-is.

const CODE = /\.(py|pyw|js|mjs|cjs|ts|tsx|jsx|html?|css|json|rs|go|java|kt|cs|cpp|cc|c|h|hpp|rb|php|sh|ps1|lua|gd|toml|ya?ml|sql|vue|svelte)$/i
const POSIX_MISS = /command not found/i
const WINDOWS_MISS = /is not recognized as|CommandNotFoundException|n'est pas reconnu/i
const FRAME = /File "([^"]+)", line (\d+)/g

type Session = { editedSinceRun: boolean; nudged: boolean; shell: string }

export const NeyviaCoach = async () => {
  const sessions = new Map<string, Session>()
  const session = (id: string) => {
    let value = sessions.get(id)
    if (!value) sessions.set(id, (value = { editedSinceRun: false, nudged: false, shell: "" }))
    return value
  }
  return {
    "tool.execute.after": async (input: any, output: any) => {
      const state = session(String(input.sessionID ?? ""))
      const tool = String(input.tool ?? "")
      const text = typeof output?.output === "string" ? output.output : ""
      if (tool === "edit" || tool === "write" || tool === "patch" || tool === "multiedit") {
        const file = String(input.args?.filePath ?? input.args?.path ?? "")
        if (!CODE.test(file)) return
        state.editedSinceRun = true
        if (!state.nudged) {
          state.nudged = true
          output.output = text + "\n\n[Neyvia] Changed code. Before you answer, run the smallest command that exercises it and read the output."
        }
        return
      }
      if (tool !== "bash") return
      state.editedSinceRun = false
      state.nudged = false
      const hints: string[] = []
      if (POSIX_MISS.test(text) && state.shell !== "posix") {
        state.shell = "posix"
        hints.push("This shell is POSIX sh/bash: use POSIX syntax. For a Windows command use: powershell -NoProfile -Command \"...\".")
      } else if (WINDOWS_MISS.test(text) && state.shell !== "windows") {
        state.shell = "windows"
        hints.push("This shell is PowerShell/cmd: use Windows syntax (Get-ChildItem, Select-String, Get-Content) or python -c for one-liners.")
      }
      if (text.includes("Traceback (most recent call last)")) {
        const frames = [...text.matchAll(FRAME)]
        const last = frames[frames.length - 1]
        if (last) hints.push(`The error is raised at ${last[1]}:${last[2]} (the last frame). Read the lines around it before changing anything.`)
      }
      const exit = output?.metadata?.exit
      if (typeof exit === "number" && exit !== 0) hints.push(`Exit code ${exit}: this command failed. Fix the cause and rerun before you answer.`)
      if (hints.length) output.output = text + "\n\n[Neyvia] " + hints.join(" ")
    },
  }
}
