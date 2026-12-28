// Run by window_drops.rs in Neyvia's own window. The page's drop zones take what they know. Whatever lands beside them (a
// file, a link from another program) would open in place of Neyvia, so here it does nothing. This listens last, on the
// window, after every zone has had its turn.
(() => {
  if (window.__neyviaDrops) return;
  window.__neyviaDrops = true;
  const takes = (target, files) => files
    ? target?.localName === 'input' && target.type === 'file' && !target.disabled
    : Boolean(target?.isContentEditable) || target?.localName === 'textarea' || target?.localName === 'input';
  for (const type of ['dragover', 'drop']) window.addEventListener(type, event => {
    const files = Array.from(event.dataTransfer?.types || []).includes('Files');
    if (event.defaultPrevented || takes(event.composedPath()[0], files)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'none';
  });
})();
