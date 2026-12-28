// A browser hides the submit of a form inside another form from the page, then does its default: it loads the address
// again with the fields in it. That restarted the app and put what was typed in the address. Never let that happen.
export function installNestedForms(target = window) {
  target.addEventListener("submit", event => { if (event.target?.parentElement?.closest?.("form")) event.preventDefault(); }, true);
}
