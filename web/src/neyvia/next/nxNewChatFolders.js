// The folders a new chat can start in, newest first, and where it starts when this device has saved no choice.

/** Git creates a checkout from the project root even if the chat is in a subfolder. */
export function newCopyPreset(session, storage) {
  const path = session.project_root || session.cwd;
  storage.set("new.worktree", { on: true, sourcePath: path, branch: "" });
  return {
    app: session.category === "connected" ? session.app : "neyvia",
    folder: { path, name: session.project || folderName(path) },
  };
}

export function copyDraft(saved, folder) {
  if (!saved?.on || !folder?.path || (saved.sourcePath && saved.sourcePath !== folder.path)) return { on: false, branch: "" };
  return { on: true, sourcePath: folder.path, branch: typeof saved.branch === "string" ? saved.branch : "" };
}

/** Recheck a saved job on retry. Only the service can say where it finished. */
export async function prepareCopy(path, branch, saved, checkout, remember) {
  const same = saved?.jobId && saved.sourcePath === path && saved.branch === branch && saved.status !== "failed";
  let job = await checkout(same ? { jobId: saved.jobId } : { path, branch, confirm: true });
  for (;;) {
    if (!job?.jobId || job.branch !== branch) throw new Error("The separate copy could not be verified. Check the branch name.");
    remember({ ...job, sourcePath: path });
    if (!["queued", "running"].includes(job.status)) break;
    await new Promise(resolve => setTimeout(resolve, 750));
    job = await checkout({ jobId: job.jobId });
  }
  if (job.status !== "completed" || !job.path || job.path === path) {
    throw new Error(job.error || "The separate copy isn't ready. Check the destination before trying again.");
  }
  return job.path;
}

export function folderName(path) {
  return String(path || "").split(/[\\/]/).filter(Boolean).pop() || path;
}

export function recentFolders(sessions) {
  const seen = new Map();
  const busy = new Set();
  for (const session of Object.values(sessions)) {
    if (!session?.cwd || session.archived || session.origin === "neyvia-harness" || /[\\/]\.neyvia[\\/]chats[\\/][0-9a-f]{24}([\\/]|$)/i.test(session.cwd)) continue;
    if (session.status === "working") busy.add(session.cwd);
    const current = seen.get(session.cwd);
    const chats = (current?.chats || 0) + (session.background ? 0 : 1);
    if (!current || String(session.updated_at || "") > String(current.updated_at || "")) {
      seen.set(session.cwd, { path: session.cwd, name: session.project || folderName(session.cwd), branch: session.git_branch, updated_at: session.updated_at, chats });
    } else current.chats = chats;
  }
  return [...seen.values()].sort((a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || ""))).slice(0, 8)
    .map(row => busy.has(row.path) ? { ...row, busy: true } : row);
}

/**
 * Where a new chat starts when this device has no choice saved: of the recent folders no agent is working in, the one
 * you started the most chats in (your project), newest first on a tie. The newest folder alone was nearly always a
 * script's scratch folder or another agent's worktree, and it changed from one load to the next.
 */
export function defaultFolder(folders) {
  const idle = folders.filter(item => !item.busy || (item.chats || 0) >= 3); // a worktree mid-run has a chat or two
  const pool = idle.length ? idle : folders;
  // A git project beats a plain folder (Downloads gathers many quick chats); then the most chats; then the newest.
  const score = item => (item.branch ? 100000 : 0) + (item.chats || 0);
  const best = pool.reduce((top, item) => (!top || score(item) > score(top) ? item : top), null);
  const { busy, chats, ...row } = best || {};
  return row.path ? row : null;
}
