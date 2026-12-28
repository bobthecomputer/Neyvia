/* A credential delivery is never a normal DOM action or a model-visible value. */
(payload => {
  const refuse = status => ({ok:false,status,filled:false});
  if (window !== window.top || location.origin !== payload.origin) return refuse('sign_in_origin_changed');
  const projection = globalThis.__neyviaProjection;
  if (!projection || projection.snapshot({geometryRequired:payload.semantic!==true}).revision !== payload.revision) return refuse('stale_projection');
  const visible = e => {
    if(e.disabled||e.readOnly||e.closest('[hidden],[inert],[aria-hidden="true"],fieldset[disabled]'))return false;
    for(let p=e;p;p=p.parentElement){const s=getComputedStyle(p);if(s.display==='none'||s.visibility==='hidden'||s.visibility==='collapse')return false;}
    const r=e.getBoundingClientRect();return payload.semantic===true||r.width>0&&r.height>0;
  };
  const inputs = [...document.querySelectorAll('input')].filter(visible);
  if (inputs.some(e=>e.autocomplete==='one-time-code')) return refuse('owner_mfa_required');
  const passwords = inputs.filter(e=>e.type==='password');
  if (passwords.length>1 || passwords.some(e=>e.autocomplete==='new-password')) return refuse('new_or_ambiguous_password_form');
  const password = passwords[0];
  const users = inputs.filter(e=>['email','text','tel'].includes(e.type)&&
    (e.autocomplete==='username'||e.type==='email'||/user|email|login/i.test(e.name+' '+e.id))&&(!password||e.form===password.form));
  if (users.length>1 || !password&&!users.length) return refuse('sign_in_form_ambiguous');
  const username=users[0], form=password?.form||username?.form;
  if (!form || new URL(form.action||location.href,location.href).origin!==payload.origin ||
      form.target && !['_self',''].includes(form.target) ||
      [...form.querySelectorAll('button[type="submit"],input[type="submit"]')].some(e=>/sign.?up|register|create (an? )?account|reset password/i.test(e.innerText||e.value||''))) return refuse('sign_in_form_untrusted');
  // Validate every destination before the first value is written. No hidden fields, frames,
  // signup forms, card fields, arbitrary selectors or automatic password changes.
  const set = (e,value) => {
    if(location.origin!==payload.origin||e.ownerDocument!==document||!visible(e)||
        new URL(form.action||location.href,location.href).origin!==payload.origin||
        e===password&&e.type!=='password')throw Error('Sign-in destination changed');
    const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value')?.set;
    // Native WebView2 has a prototype setter; Obscura may own value on the
    // instance. Both are checked against the actual field immediately after.
    if(setter)setter.call(e,value);else e.value=value;
    e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));};
  try {
    if (payload.verifyOnly === true) {
      const matched=(!username||username.value===payload.username)&&(!password||password.value===payload.password);
      return {ok:true,status:'sign_in_verified',filled:false,submitted:false,phase:password?'password':'username',authenticated:false,
        verification:{verified:matched,check:'exact_origin_form_values',authenticated:false}};
    }
    if (username) set(username,payload.username);
    if (password) set(password,payload.password);
    const filled=(!username||username.value===payload.username)&&(!password||password.value===payload.password);
    if (!filled) return refuse('sign_in_fill_unconfirmed');
    if (payload.submit) {
      if(location.origin!==payload.origin||new URL(form.action||location.href,location.href).origin!==payload.origin) return refuse('sign_in_origin_changed');
      form.requestSubmit();
    }
    return {ok:true,status:payload.submit?'sign_in_submitted':'sign_in_filled',filled:true,
      submitted:!!payload.submit,phase:password?'password':'username',authenticated:false,
      verification:{verified:true,check:'exact_origin_form_values',authenticated:false}};
  } catch {return refuse('sign_in_fill_failed');}
})
