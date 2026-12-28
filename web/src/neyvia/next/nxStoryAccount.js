// Revisions come from the server snapshot. Never reconstruct its JSON in JS.
export function accountFreshness(account, { revision, updating, error, stale, working } = {}) {
  if (error) return 'Could not update. Showing the last account.';
  if (!account?.complete) return 'Earlier history is still loading.';
  if (updating || (revision && account.revision !== revision)) return 'Updating';
  if (stale && working) return 'This account has not caught up with the run.';
  return '';
}

export const recordedResult = row => `${row.title}: ${{passed:'passed', failed:'failed', running:'running', unknown:'result not recorded'}[row.status] || 'result not recorded'}`;
