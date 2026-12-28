import {createApp} from './sdk.js';
import {initial, reducer, actions, check} from './model.js';
import {confirmInPlace, copyButton, strike, emptyState, haptic, announce} from './details/details.js';
let app;
const message = document.querySelector('#message');
async function act(name, args) {
  try { await app.act(name, args); message.textContent = ''; haptic(); return true; }
  catch (error) { message.textContent = error.message; return false; }
}
const form = document.querySelector('#add');
const field = document.querySelector('#new-item');
form.addEventListener('submit', async event => {
  event.preventDefault();
  if (await act('add', {text: field.value})) { field.value = ''; field.focus(); }
});
const list = document.querySelector('#items');
const status = document.querySelector('#status');
const empty = document.querySelector('#empty');
const clearDone = document.querySelector('#clear-done');
confirmInPlace(clearDone, {question: 'Clear the finished items?', confirmLabel: 'Clear finished', keepLabel: 'Keep them', doneText: 'Finished items cleared', onConfirm: () => act('clear-done')});
function render(state) {
  const done = state.items.filter(row => row.done).length;
  list.replaceChildren(...state.items.map(row => {
    const item = document.createElement('li');
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'item nxd-press';
    toggle.setAttribute('aria-pressed', String(row.done));
    const label = document.createElement('span');
    label.textContent = row.text;
    strike(label, row.done);
    toggle.append(label);
    toggle.addEventListener('click', async () => { if (await act('toggle', {id: row.id})) announce(row.text + (row.done ? ' not done' : ' done')); });
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'remove';
    remove.textContent = 'Remove';
    remove.setAttribute('aria-label', 'Remove ' + row.text);
    remove.addEventListener('click', () => act('remove', {id: row.id}));
    item.append(toggle, remove);
    return item;
  }));
  empty.replaceChildren(...(state.items.length ? [] : [emptyState({title: 'Nothing on the list yet', hint: 'Add the first item above.'})]));
  status.textContent = state.items.length ? done + ' of ' + state.items.length + ' done' : 'Empty list';
  clearDone.disabled = done === 0;
}
app = await createApp({initial, reducer, actions, check, render});
copyButton(document.querySelector('#copy'), () => app.state().items.map(row => (row.done ? '[x] ' : '[ ] ') + row.text).join('\n'), {label: 'Copy list', showLabel: true});
if (app.describe().transport === 'device-local') message.textContent = 'Saved on this device';
try {
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('./sw.js').catch(() => {});
} catch (error) {
  // Sandboxed previews use an opaque origin and prohibit service workers.
  if (error.name !== 'SecurityError') throw error;
}
