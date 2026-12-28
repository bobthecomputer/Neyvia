// A shared checklist. The user's screen and agents run this same reducer, and the host
// re-checks `check` before any change is saved.
export const initial = {items: [], nextId: 1};
export const actions = ['add', 'toggle', 'remove', 'clear-done', 'clear'];
const LIMIT = 500;

export function check(state) {
  if (!state || !Array.isArray(state.items)) return 'The list is missing';
  if (!Number.isInteger(state.nextId) || state.nextId < 1) return 'The next item number is broken';
  if (state.items.length > LIMIT) return 'A list holds at most ' + LIMIT + ' items';
  const seen = new Set();
  for (const item of state.items) {
    if (!item || typeof item.id !== 'string' || seen.has(item.id)) return 'Every item needs its own id';
    if (typeof item.text !== 'string' || !item.text.trim() || item.text.length > 200) return 'An item is 1 to 200 characters';
    if (typeof item.done !== 'boolean') return 'An item is either done or not';
    seen.add(item.id);
  }
  return '';
}

function find(state, id) {
  const item = state.items.find(row => row.id === id);
  if (!item) throw new Error('There is no item ' + id);
  return item;
}

export function reducer(state, name, args = {}) {
  switch (name) {
    case 'add': {
      const text = String(args.text ?? '').trim();
      if (!text) throw new Error('Write the item first');
      if (text.length > 200) throw new Error('Keep an item under 200 characters');
      return {...state, items: [...state.items, {id: 'i' + state.nextId, text, done: false}], nextId: state.nextId + 1};
    }
    case 'toggle': find(state, args.id); return {...state, items: state.items.map(row => row.id === args.id ? {...row, done: !row.done} : row)};
    case 'remove': find(state, args.id); return {...state, items: state.items.filter(row => row.id !== args.id)};
    case 'clear-done': return {...state, items: state.items.filter(row => !row.done)};
    case 'clear': return {...state, items: []};
    default: throw new Error('Unknown action: ' + name);
  }
}
