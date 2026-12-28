(async function(request) {
  let dispatched = false, timer;
  // Every root a script here can reach: the page, its same-site frames and its open components.
  const roots = [document];
  for (const root of roots) for (const element of root.querySelectorAll('*'))
    for (const inner of [element.shadowRoot, element.contentDocument]) if (inner) roots.push(inner);
  // The page's projection also remembers a password shown as plain text by the page's own button.
  const secretValues = roots.flatMap(root => [...root.querySelectorAll('input')])
    .filter(element => element.type === 'password' || /password|cc-number|cc-csc|one-time-code/.test(element.autocomplete || '')
      || globalThis.__neyviaProjection?.secret?.(element))
    .map(element => element.value).filter(Boolean);
  const mask = value => secretValues.reduce((text, secret) => text.split(secret).join('[redacted]'), String(value));
  const failure = (status, message) => ({ok:false,status,message:mask(message).slice(0,1000),dispatched,effectApplied:dispatched ? null : false,untrusted:true});
  if (location.href !== request.expectedUrl) return failure('stale_projection','The page navigated before script evaluation');
  // Masking hides only the exact text, so no script runs beside a filled-in secret, whoever typed it and in any language.
  // This PC's own pages (a site being built here) are left alone: a saved password there is kept apart by the service.
  if (secretValues.length && !/^(localhost|.+\.localhost|127(\.\d+){3}|\[::1\])$/.test(location.hostname))
    return failure('auth_required','A password, code or card number is filled in on this page. Ask the person to finish or clear that form, then run the script');
  if (request.native && !window.__neyviaBrowser?.canEvaluate(request))
    return failure('stale_projection','Tab control or the page revision changed before script evaluation');
  try {
    const fn = (0,eval)('(' + request.script + '\n)');
    if (typeof fn !== 'function') return failure('invalid_script','Supply a JavaScript function, such as arg => document.title');
    dispatched = true;
    const value = await Promise.race([
      Promise.resolve().then(() => fn(request.arg)),
      new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Script evaluation timed out; inspect the page before retrying')),request.timeoutMs); }),
    ]);
    if (location.href !== request.expectedUrl) return failure('page_navigated','The script navigated the page; inspect its new state');
    if (value !== undefined && (typeof value === 'function' || typeof value === 'symbol'))
      return failure('invalid_result','Return a JSON value from the script');
    const raw = JSON.stringify(value === undefined ? null : value, (_, item) => {
      if (typeof item === 'bigint' || typeof item === 'function' || typeof item === 'symbol' || item instanceof Node || (typeof item === 'number' && !Number.isFinite(item)))
        throw new Error('Return finite JSON data; DOM nodes and executable values cannot be returned');
      return item;
    });
    if (new TextEncoder().encode(raw).length > 64000) return failure('result_too_large','Script results must fit in 64 KB; return a smaller selection');
    // A JSON reviver visits string values and object keys without treating a
    // short secret such as ':' as JSON punctuation. No page objects survive.
    const redacted = JSON.parse(raw, (_, item) => {
      if (typeof item === 'string') return mask(item);
      if (typeof item === 'number' && mask(item) !== String(item)) return mask(item);
      if (item && typeof item === 'object' && !Array.isArray(item))
        return Object.fromEntries(Object.entries(item).map(([key, value]) => [mask(key), value]));
      return item;
    });
    if (new TextEncoder().encode(JSON.stringify(redacted)).length > 64000) return failure('result_too_large','Script results must fit in 64 KB; return a smaller selection');
    return {ok:true,status:'done',value:redacted,valueType:value === undefined ? 'undefined' : value === null ? 'null' : typeof value,url:location.href,dispatched,untrusted:true};
  } catch (error) {
    return failure('script_error',error?.message || error);
  } finally { clearTimeout(timer); }
})
