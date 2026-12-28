// Never append a search window to the paged transcript. There may be hundreds
// of messages between these two pages, and the transcript owns the live cursor.
export async function readSearchWindow(call, sessionId, hit, signal) {
  const page = await call('connected_session_read_command',
    { id: sessionId, beforeSeq: hit.seq + 1, limit: 8 }, { signal, priority: 'high' });
  if ((page?.redirectSessionId || page?.session?.id || sessionId) !== sessionId) return null;
  const items = page?.items || [];
  const at = items.findIndex(item => item.id === hit.id && ['user', 'assistant', 'tool', 'goal'].includes(item.kind));
  return at < 0 ? null : items.slice(Math.max(0, at - 7), at + 1);
}

export function matchingBlock(blocks, hit) {
  return hit && blocks.find(block => (block.items || [block.item]).some(item => item?.id === hit.id));
}
