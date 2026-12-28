// Suggestions never mutate names until the owner confirms in the UI.
export function nameSuggestions(rows) {
  return rows.filter(row => !row.archived && row.suggested_title && row.suggested_title !== row.title
    && /^(?:you(?:['’]re| (?:are|will|must|should|have|own|work))|your (?:task|job|role)|act as)\b/i.test(row.originalTitle || row.title || ''))
    .map(row => ({ id: row.id, before: row.originalTitle || row.title, title: row.suggested_title }));
}
export function chatMatches(row, term) {
  const query = term.trim().toLowerCase();
  return !query || [row.title, row.originalTitle, row.brief, row.project, row.cwd, row.git_branch, row.pc?.name]
    .some(value => String(value || '').toLowerCase().includes(query));
}

export function chatAccessReason(session) {
  const reason = session?.capabilities?.reason || '';
  if (!session?.pc && !session?.id?.startsWith('pc:')) return reason;
  return reason.replace(/on this (?:computer|PC)\b/g, () => `on ${session.pc?.name || 'the other computer'}`);
}

// Local settings cannot install or sign in to a provider on a linked computer.
export function chatSetupApp(session) {
  if (!session || session.pc || session.id?.startsWith('pc:')) return '';
  const { setup_connection, continue_session } = session.capabilities || {};
  return setup_connection === true && continue_session === false && ['codex', 'claude-code'].includes(session.app)
    ? session.app : '';
}
