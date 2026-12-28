// HTTP/1 browsers share a small connection pool with live event streams.
// A steer must not wait behind refreshes. Only these read-only requests can
// yield a connection and retry; mutations and interactive opens never do.
const refreshes = new Set([
  'jbheaven_workshop_refresh_command',
  'connected_sessions_list_command', 'connected_session_read_command',
  'connected_session_run_view_command',
  'connected_agents_dashboard_command', 'connected_events_poll_command',
]);

export function createRequestPriority() {
  let urgent = 0, held = false, holdTimer;
  const reading = new Set(), waiting = new Set();
  const release = () => {
    held = false;
    for (const resume of [...waiting]) resume();
  };
  const aborted = signal => { if (signal?.aborted) throw signal.reason || new DOMException('Aborted', 'AbortError'); };
  const wait = signal => {
    aborted(signal);
    if (!held) return Promise.resolve();
    return new Promise((resolve, reject) => {
      const finish = () => { waiting.delete(finish); signal?.removeEventListener('abort', cancel); resolve(); };
      const cancel = () => { waiting.delete(finish); signal?.removeEventListener('abort', cancel); reject(signal.reason || new DOMException('Aborted', 'AbortError')); };
      waiting.add(finish); signal?.addEventListener('abort', cancel, { once: true });
    });
  };
  return async function request(command, { signal, priority } = {}, execute) {
    if (['jbheaven_workshop_read_command', 'connected_session_steer_command', 'connected_session_send_command',
      'connected_session_new_command', 'connected_session_answer_command', 'connected_session_stop_command'].includes(command)) {
      aborted(signal);
      if (!urgent++) {
        held = true;
        holdTimer = setTimeout(release, 1500);
      }
      if (held) for (const controller of reading) controller.abort();
      try { return await execute(signal); }
      finally { if (!--urgent) { clearTimeout(holdTimer); release(); } }
    }
    if (!refreshes.has(command) || priority === 'high') return execute(signal);
    for (;;) {
      await wait(signal);
      if (held) continue;
      const controller = new AbortController();
      const cancel = () => controller.abort(signal.reason);
      signal?.addEventListener('abort', cancel, { once: true });
      reading.add(controller);
      try {
        aborted(signal);
        const result = await execute(controller.signal);
        // Some transports convert an aborted body read into an empty response.
        // A yielded refresh still retries rather than publishing that as data.
        if (controller.signal.aborted) { aborted(signal); continue; }
        return result;
      } catch (error) {
        // A person's cancellation still cancels; only our yield retries.
        if (!controller.signal.aborted || signal?.aborted) throw error;
      } finally {
        reading.delete(controller); signal?.removeEventListener('abort', cancel);
      }
    }
  };
}

export const prioritizeRequest = createRequestPriority();
