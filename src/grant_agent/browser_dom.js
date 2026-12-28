/* Shared CL projection and effect checks for WebView2 and Obscura. */
(() => {
  if (globalThis.__neyviaProjection) return;
  const selector='button,input,select,textarea,a[href],[role],[draggable=true],h1,h2,h3,table,img,canvas,svg';
  // A page's "Show password" button turns the field into a text field: it stays secret until it is emptied.
  const passwords=new WeakSet();
  const secret=e=>{if(e.type==='password')passwords.add(e);else if(passwords.has(e)&&!e.value)passwords.delete(e);
    return passwords.has(e)||/password|cc-number|cc-csc|one-time-code/.test(e.autocomplete||'');};
  const disabled=e=>{if(e.disabled||e.hasAttribute('disabled')||e.getAttribute('aria-disabled')==='true')return true;try{if(e.matches(':disabled'))return true;}catch(_){}for(let p=e.parentElement;p;p=p.parentElement)if(p.matches('fieldset[disabled]')&&!Array.from(p.children).find(n=>n.tagName==='LEGEND')?.contains(e))return true;return false;};
  const readOnly=e=>!!e.readOnly||e.hasAttribute('readonly');
  const editable=e=>e.matches('textarea')||(e.matches('input')&&!['checkbox','radio','button','submit','image','reset','hidden'].includes(e.type));
  const searchEditable=e=>editable(e)&&(e.type==='search'||e.getAttribute('role')==='searchbox'||e.getAttribute('name')==='q'||/search|query|keyword/i.test([e.getAttribute('aria-label'),e.getAttribute('placeholder')].join(' ')));
  const semanticClick=e=>['button','link','checkbox','radio','switch','tab','option','menuitem','menuitemcheckbox','menuitemradio','treeitem','gridcell'].includes(e.getAttribute('role'))&&e.getAttribute('aria-readonly')!=='true';
  const baseActions=e=>secret(e)||disabled(e)||e.matches('input[type=hidden]')?[]:e.matches('select')?['select']:editable(e)?[...(!readOnly(e)?['fill']:[]),...(e.form||searchEditable(e)&&!readOnly(e)?['submit']:[])]:[...(e.matches('button,a,input')||semanticClick(e)?['click']:['scroll']),...(e.getAttribute('draggable')==='true'?['drag']:[])];
  const actions=e=>{
    const allowed=baseActions(e);
    if(!geometryRequired && allowed.length && !secret(e) && !disabled(e) && e.matches('input,textarea,select,button,[tabindex]'))allowed.push('key');
    return allowed;
  };
  // Some non-layout DOM engines return script/style source in innerText.
  // In semantic mode read only user content, retaining visible labels and values.
  const text=e=>{
    if(!e)return '';
    if(geometryRequired)return String(e.innerText??e.textContent??'');
    // Keep this linear and bounded. Calling layout/computed style for every
    // text node makes large public pages many seconds slower in Obscura.
    const chunks=[];let length=0;
    const read=n=>{
      if(length>40000)return;
      if(n.nodeType===3){const value=String(n.textContent||'').replace(/\s+/gu,' ').slice(0,40001-length);chunks.push(value);length+=value.length;return;}
      if(n.nodeType!==1||['SCRIPT','STYLE','NOSCRIPT','TEMPLATE','HEAD'].includes(n.tagName)||n.hasAttribute('hidden')||n.getAttribute('aria-hidden')==='true'||n.style?.display==='none'||n.style?.visibility==='hidden'||(n.ownerDocument!==document&&declaredHidden(n)))return;
      for(const child of Array.from(n.childNodes||[])){read(child);if(length>40000)break;}
      // Inline spans may split a single word or IPA symbol. Only block-like
      // elements introduce a separator; never invent spaces inside that word.
      if(length<40001&&['P','DIV','SECTION','ARTICLE','LI','TR','H1','H2','H3','BR'].includes(n.tagName)){chunks.push('\n');length++;}
    };read(e);return chunks.join('');
  };
  let geometryRequired=true;
  let hiddenCache=new WeakMap();
  let documentHidden=new WeakMap();
  const declaredHidden=e=>{
    if(e.style?.display==='none'||e.style?.visibility==='hidden')return true;
    const doc=e.ownerDocument;
    if(!documentHidden.has(doc)){
      const hidden=new WeakSet();
      const rules=items=>{for(const r of Array.from(items||[])){
        if(r.selectorText&&(r.style?.display==='none'||r.style?.visibility==='hidden')){try{for(const node of Array.from(doc.querySelectorAll(r.selectorText)))hidden.add(node);}catch(_){}}
        if(r.cssRules&&(!r.conditionText||doc.defaultView.matchMedia(r.conditionText).matches))rules(r.cssRules);
      }};
      for(const sheet of Array.from(doc.styleSheets||[])){try{if(!sheet.disabled)rules(sheet.cssRules);}catch(_){}}
      documentHidden.set(doc,hidden);
    }
    return documentHidden.get(doc).has(e);
  };
  const hidden=e=>{
    if(hiddenCache.has(e))return hiddenCache.get(e);
    // Obscura aliases child computed styles to parent layout slots, hiding
    // unrelated child BODY/P nodes. In semantic frames use their own rules.
    let value;
    if(!geometryRequired&&e.ownerDocument!==document)value=declaredHidden(e);
    else {const s=e.ownerDocument.defaultView.getComputedStyle(e);value=s.visibility==='hidden'||s.display==='none';}
    hiddenCache.set(e,value);return value;
  };
  const visible=e=>{const r=e.getBoundingClientRect();if((geometryRequired&&!(r.width>0&&r.height>0))||hidden(e)||e.closest('[hidden],[aria-hidden="true"]'))return false;
    if(!geometryRequired)for(let p=e.parentElement;p;p=p.parentElement){if(hidden(p))return false;}
    return true;};
  const labelText=e=>Array.from(e.childNodes||[]).map(n=>n.nodeType===3?n.textContent:n.nodeType===1&&!n.matches('input,select,textarea,button')?labelText(n):'').join(' ').trim();
  const words=s=>String(s||'').replace(/\s+/gu,' ').trim();
  // What a control shows without a word of its own: the pictures inside it, its shadow tree and the text its style draws.
  const drawn=e=>{
    const said=[];
    const look=root=>{for(const n of Array.from(root?.querySelectorAll?.('img,svg,[aria-label],[title]')||[]).slice(0,20))
      said.push(n.getAttribute('aria-label')||n.getAttribute('alt')||n.getAttribute('title')||Array.from(n.children||[]).find(c=>String(c.tagName).toLowerCase()==='title')?.textContent||'');};
    look(e);
    if(e.shadowRoot){look(e.shadowRoot);for(const n of Array.from(e.shadowRoot.childNodes||[]))if(!/^(?:style|script|template)$/i.test(n.tagName||''))said.push(n.nodeType===1?text(n):n.nodeType===3?n.textContent:'');}
    if(!words(said.join('')))for(const part of ['::before','::after'])try{
      const shown=e.ownerDocument.defaultView.getComputedStyle(e,part)?.content;if(/^".*"$/.test(shown))said.push(shown.slice(1,-1));
    }catch(_){}
    return words(said.join(' '));
  };
  // A press can hand something in, whatever the button is called and in whatever language. `holds` on a button says what its
  // form, or what stands around it, holds; browser_owner_steps reads it before an agent presses.
  const lookup=/search|suche?\b|recherche|buscar|busca|cerca\b|procur|zoek|szukaj|wyszuk|\bara\b|query|keyword|filter|location|\bcity\b|destination|where|postcode|post code|\bzip\b|postleitzahl|\bplz\b|\bort\b|\bville\b|ciudad|citt\u00e0|\u043f\u043e\u0438\u0441\u043a|\u043d\u0430\u0439\u0442\u0438|s\u00f6k|s\u00f8k|s\u00f8g|haku|hledat|\u641c|\u691c\u7d22|\uac80\uc0c9|\u0628\u062d\u062b|\u05d7\u05d9\u05e4\u05d5\u05e9/i;
  const cardWords=/card.?(?:number|no\b)|\bcc.?(?:num|number|csc|cvc|exp)|\bcvc\b|\bcvv2?\b|\biban\b|kartennummer|num[e\u00e9]ro de (?:la )?(?:carte|tarjeta)|n[u\u00fa]mero (?:de (?:la )?tarjeta|do cart[a\u00e3]o)|numero (?:della )?carta|kaartnummer|numer karty|\u043d\u043e\u043c\u0435\u0440 \u043a\u0430\u0440\u0442\u044b|\u5361\u53f7|\u5361\u865f|\u30ab\u30fc\u30c9\u756a\u53f7|\uce74\ub4dc ?\ubc88\ud638/i;
  const payFrame=/\/\/(?:[^/]*\.)?(?:stripe\.com|braintreegateway\.com|adyen\.com|checkout\.com|squarecdn\.com|squareup\.com|mollie\.com|paypal\.com|worldpay\.com|authorize\.net|cybersource\.com)\//i;
  const savedCard=/(?:visa|master ?card|amex|american express|maestro|card|karte|carte|tarjeta|carta|cart[a\u00e3]o|kaart|kart|\u043a\u0430\u0440\u0442|\u30ab\u30fc\u30c9|\u5361)[^\n]{0,40}?(?:[\u2022\u25cf\u2219\u00b7*xX.]{2,}[\s-]*\d{4}\b|(?:ending|endet|terminant|finissant|termina\w*|finisce|final) (?:in|with|auf|mit|par|en|con|em)? ?\d{4}\b)|\b(?:visa|master ?card|amex|maestro)\W{1,3}\d{4}\b/i;
  const notCharged=/(?:won.t|will not|not|no|never|without|nicht|kein\w*|ne sera pas|n.est pas|sans|no se|sin|non|senza|n[a\u00e3]o|sem)\b[^.\n]{0,30}?(?:charg\w*|abgebucht|belastet|kosten\w*|d[e\u00e9]bit\w*|pr[e\u00e9]lev\w*|cobr\w*|addebit\w*)/gi;
  const charged=/\b(?:(?:is|be|are|get) (?:charged|billed)|we(?:.ll| will) (?:charge|bill)|charges? your|abgebucht|belastet|zahlungspflichtig|kostenpflichtig|sera (?:d[e\u00e9]bit|factur|pr[e\u00e9]lev)\w*|se (?:te |le )?cobrar[a\u00e1]|(?:verr[a\u00e0]|sar[a\u00e0]) addebitat\w*|ser[a\u00e1] cobrad\w*|wordt (?:afgeschreven|in rekening)|zostanie obci[a\u0105]\u017con\w*|\u0431\u0443\u0434\u0435\u0442 \u0441\u043f\u0438\u0441\u0430\u043d\w*|debiteras)|\u8acb\u6c42\u3055\u308c\u307e\u3059|\u5c06\u6263|\u5c07\u6263|\uccad\uad6c\ub429\ub2c8\ub2e4/i;
  const typedIn=e=>{
    if(secret(e)||disabled(e)||readOnly(e)||!visible(e))return '';
    const box=e.hasAttribute('contenteditable');
    if(!box&&!e.matches('textarea')&&!['text','email','tel','url',''].includes(String(e.type||'')))return '';
    const own=['type','role','name','id','placeholder','aria-label'].map(k=>e.getAttribute(k)||'').join(' ')+' '+Array.from(e.labels||[]).map(labelText).join(' ');
    if(lookup.test(own)&&!e.matches('textarea'))return '';
    const typed=words(box?text(e):e.value);
    if(!/\p{L}.*\p{L}|(?:\d\D*){5}/u.test(typed))return '';
    return box||e.matches('textarea')||['email','tel'].includes(e.type)?'long':'line';
  };
  const fieldsIn=scope=>Array.from(scope.querySelectorAll?.('input,textarea,[contenteditable=""],[contenteditable=true],[contenteditable=plaintext-only]')||[]).slice(0,200);
  const submits=e=>e.matches('button,input')&&['submit','image'].includes(e.type)&&!!e.form;
  let scopes=new Map(), around=new Map(), near=new Map();
  const heldBy=scope=>{
    if(scopes.has(scope))return scopes.get(scope);
    const held=new Set(),isForm=String(scope.tagName).toLowerCase()==='form';
    let typed='';
    for(const f of [...fieldsIn(scope),...(isForm?Array.from(scope.elements||[]).filter(f=>f.closest?.('form')!==scope&&f.matches?.('input,textarea')):[])]){
      if(!isForm&&f.form)continue;
      const own=[f.getAttribute('name'),f.id,f.getAttribute('placeholder'),f.getAttribute('aria-label'),...Array.from(f.labels||[]).map(labelText)].join(' ');
      if(/^cc-/.test(f.getAttribute('autocomplete')||'')||cardWords.test(own)&&!/gift|loyalty|library|geschenk|cadeau|regalo/i.test(own)){if(visible(f))held.add(f.value?'card':'cardField');continue;}
      if(secret(f)){if(f.value&&visible(f))held.add('password');continue;}
      const how=typedIn(f);if(how)typed=typed==='long'?typed:how;
    }
    if(!geometryRequired||isForm)for(const f of Array.from(scope.querySelectorAll?.('iframe')||[]))if(payFrame.test(f.getAttribute('src')||'')&&visible(f)&&(!geometryRequired||f.getBoundingClientRect().height>15))held.add('card');
    // A form that only asks the site for a page puts one line into its address, like opening that address.
    const asks=isForm&&String(scope.method).toLowerCase()==='get'&&/^[^#]/.test(scope.getAttribute('action')||'')&&!scope.hasAttribute?.('onsubmit');
    if(typed&&!(asks&&typed==='line')&&scope.getAttribute('role')!=='search')held.add('text');
    scopes.set(scope,held);return held;
  };
  // What is typed near a button that is in no form. One that says nothing counts with a message typed anywhere on the page.
  const typedNear=p=>{
    if(!near.has(p))near.set(p,!fieldsIn(p).some(f=>!f.form&&typedIn(f))?'none':words(p.textContent).length<3000?'near':'far');
    return near.get(p);
  };
  const scopeOf=(e,wordless)=>{
    if(e.form)return e.form;
    let found='none';
    for(let p=e.parentElement,up=0;p&&up<6&&found==='none';p=p.parentElement,up++){
      found=typedNear(p);if(found==='near')return p;
    }
    const all=wordless&&e.ownerDocument.body;
    return all&&fieldsIn(all).some(f=>!f.form&&typedIn(f)==='long')?all:null;
  };
  const besides=e=>{ // the largest block of at most 1500 characters around the button
    let found='';
    for(let p=e.parentElement,up=0;p&&up<6;p=p.parentElement,up++){
      if(!around.has(p))around.set(p,String(p.textContent||'').length>6000?null:words(text(p)));
      const said=around.get(p);if(said===null||said.length>1500)break;
      found=said;
    }
    return found;
  };
  const holds=(e,row)=>{
    if(disabled(e))return [];
    if(editable(e)){
      const form=e.form;
      if(form)return Array.from(form.elements||fieldsIn(form)).some(f=>submits(f)&&visible(f))?[]:[...heldBy(form)];
      return typedIn(e)?['text']:[];
    }
    if(row.role!=='button'&&!(row.role==='link'&&/^(?:#|javascript:|$)/i.test(e.getAttribute('href')||'')))return [];
    const form=e.form,helps=e.type==='reset'||['aria-pressed','aria-haspopup','aria-expanded'].some(k=>e.hasAttribute(k))||e.closest('[role=toolbar],[role=menubar],[role=tablist]')
      ||form&&!submits(e)&&Array.from(form.elements||[]).some(f=>f!==e&&submits(f)&&visible(f));
    if(helps)return [];
    const scope=scopeOf(e,!/[\p{L}\p{N}]/u.test(row.name+(row.text||'')+(row.title||''))),held=new Set(scope?heldBy(scope):[]),beside=besides(e);
    if(savedCard.test(beside))held.add('savedCard');
    if(charged.test(beside.replace(notCharged,' ')))held.add('charged');
    if(submits(e)&&String(form.method).toLowerCase()==='post')held.add('post');
    return [...held];
  };
  const signIn=/sign in|log ?in|authenticate|anmelden|einloggen|se connecter|connexion|iniciar sesi[o\u00f3]n|acceder|accedi|iniciar sess[a\u00e3]o|entrar|inloggen|zaloguj|giri\u015f yap|\u0432\u043e\u0439\u0442\u0438|\u0443\u0432\u0456\u0439\u0442\u0438|logga in|logg inn|log ind|kirjaudu|p\u0159ihl\u00e1sit|\u30ed\u30b0\u30a4\u30f3|\u30b5\u30a4\u30f3\u30a4\u30f3|\u767b\u5f55|\u767b\u5165|\ub85c\uadf8\uc778|\u062a\u0633\u062c\u064a\u0644 \u0627\u0644\u062f\u062e\u0648\u0644|\u05d4\u05ea\u05d7\u05d1\u05e8\u05d5\u05ea/i;
  const nodeKeys=new WeakMap(), documentKey=Math.random().toString(36).slice(2);
  let serial=0;
  let indexed=new Map();
  const snapshot=(options={})=>{
    geometryRequired=options.geometryRequired!==false;
    hiddenCache=new WeakMap();
    documentHidden=new WeakMap();
    indexed=new Map();scopes=new Map();around=new Map();near=new Map();
    const elements=[],tables=[],frames=[],texts=[],secrets=[];
    let totalElements=0,tablesTruncated=false,frameLimit=false;
    const visit=(doc,prefix,depth)=>{
      texts.push(text(doc.body));
      for(const e of Array.from(doc.querySelectorAll('input')).filter(secret))if(e.value)secrets.push(String(e.value));
      const all=Array.from(doc.querySelectorAll(selector)).filter(visible);
      totalElements+=all.length;
      const selected=all.map((e,i)=>({e,i}));
      if(all.length>500-elements.length){
        // Keep the bounded snapshot useful when portals append menus after
        // long result lists. IDs stay tied to actual document positions.
        // Secret fields remain observable (redacted) for authentication guards.
        const priority=e=>secret(e)?0:actions(e).some(a=>a!=='scroll')?1:2;
        selected.sort((a,b)=>priority(a.e)-priority(b.e)||a.i-b.i);
      }
      for(const {e,i} of selected.slice(0,500-elements.length)){
        const id=prefix+i,r=e.getBoundingClientRect(),hidden=secret(e);
        indexed.set(id,e);
        const labels=Array.from(e.labels||[]);if(!labels.length&&e.closest('label'))labels.push(e.closest('label'));
        const labelledBy=String(e.getAttribute('aria-labelledby')||'').split(/\s+/).filter(Boolean).slice(0,16).map(key=>text(doc.getElementById(key))).join(' ').trim();
        let name=String(labelledBy||e.getAttribute('aria-label')||labels.map(labelText).join(' ')||e.getAttribute('alt')||(e.matches('input[type=submit],input[type=button],input[type=reset]')?e.value:'')||text(e)||e.getAttribute('title')||'').replace(/\s+/gu,' ').trim();
        if(!name&&(e.matches('button,a[href]')||['button','link'].includes(e.getAttribute('role'))))name=drawn(e);
        const value='value' in e?String(e.value):null;
        const row={id,frame:prefix||null,role:e.getAttribute('role')||({checkbox:'checkbox',radio:'radio',button:'button',submit:'button',image:'button',reset:'button'}[e.type])||({INPUT:'textbox',TEXTAREA:'textbox',BUTTON:'button',A:'link',SELECT:'combobox',TABLE:'table',IMG:'image'}[e.tagName]||e.tagName.toLowerCase()),
          name,nameTruncated:name.length>2000,value:hidden?'[redacted]':value,valueTruncated:!hidden&&value!==null&&value.length>10000,secret:hidden,enabled:!disabled(e),checked:'checked' in e?e.checked:null,
          actions:actions(e),geometryAvailable:r.width>0&&r.height>0,bounds:{x:r.x,y:r.y,w:r.width,h:r.height}};
        if(hidden&&passwords.has(e)&&e.type!=='password')row.revealed=true;
        if(row.role==='button'||row.role==='link'){
          // Its label for screen readers and what it shows can differ, and either may be the one that says Pay. A link with
          // many words is something to read, not a button.
          const more=[e.getAttribute('aria-label'),e.matches('input')?e.type==='image'?e.getAttribute('alt'):e.value:text(e),row.role==='button'?drawn(e):''].map(words)
            .filter((s,at,all)=>s&&!name.includes(s)&&all.indexOf(s)===at&&(row.role==='button'||s.length<=40)).join(' ');
          if(more)row.text=more.slice(0,200);
          const title=words(e.getAttribute('title'));
          if(row.role==='button'&&title&&!(name+' '+more).includes(title))row.title=title.slice(0,200);
        }
        const held=hidden?[]:holds(e,row);if(held.length)row.holds=held;
        if(!geometryRequired){
          if(!nodeKeys.has(e))nodeKeys.set(e,documentKey+"-"+(++serial));
          row.nodeKey=nodeKeys.get(e);row.focused=doc.activeElement===e;
        }
        if(e.matches('a[href]')){row.href=String(e.href||e.getAttribute('href')||'');row.hrefTruncated=row.href.length>4000;}
        // Keep dates attached to their own article/result. A flat page text
        // cannot safely associate one card's age with a neighboring headline.
        if(e.matches('a[href],h1,h2,h3')){
          const container=e.closest('article,[itemtype*="Article"],li')||e.parentElement;
          const dates=Array.from(container?.querySelectorAll('time')||[]).slice(0,8);
          if(dates.length)row.dates=dates.map(d=>({text:text(d).slice(0,200),datetime:String(d.getAttribute('datetime')||'').slice(0,100)}));
        }
        if(e.hasAttribute('aria-expanded'))row.expanded=e.getAttribute('aria-expanded')==='true';
        if(e.hasAttribute('aria-selected'))row.selected=e.getAttribute('aria-selected')==='true';
        if(e.matches('input,textarea,select,button')){
          row.type=String(e.type||e.tagName.toLowerCase()).slice(0,100);
          row.autocomplete=String(e.getAttribute('autocomplete')||'').slice(0,100);
          row.placeholder=String(e.getAttribute('placeholder')||'').slice(0,1000);
          row.inputName=String(e.getAttribute('name')||'').slice(0,500);
          row.readOnly=readOnly(e);
          if(editable(e)&&actions(e).includes('submit'))row.submission=e.form?'form':'enter';
          // Native .form also covers controls associated through a form= ID.
          // These are observed semantics; actions never synthesize search URLs.
          if(e.form){const f=e.form;row.form={method:String(f.method||'get').slice(0,20),action:String(f.action||doc.location.href),role:String(f.getAttribute('role')||'').slice(0,100),name:String(f.getAttribute('aria-label')||f.getAttribute('name')||'').slice(0,500)};row.form.actionTruncated=row.form.action.length>4000;}
        }
        if(e.matches('select')){
          const options=Array.from(e.options||e.querySelectorAll('option'));
          row.options=options.slice(0,200).map(o=>({value:String(o.value||''),label:String(o.label||text(o)).replace(/\s+/gu,' ').trim(),selected:!!o.selected,enabled:!o.disabled&&!o.hasAttribute('disabled')&&!o.closest('optgroup[disabled]')}));
          row.optionsTruncated=options.length>200||row.options.some(o=>o.value.length>2000||o.label.length>1000);
        }
        elements.push(row);
      }
      for(const t of Array.from(doc.querySelectorAll('table')).filter(visible)){
        if(tables.length>=20){tablesTruncated=true;break;}
        // Obscura does not always implement HTMLTableElement.rows/cells.
        const rows=Array.from(t.rows||t.querySelectorAll('tr')).filter(r=>r.closest('table')===t);
        if(rows.length>100)tablesTruncated=true;
        tables.push(rows.slice(0,100).map(r=>{
          const cells=Array.from(r.cells||r.querySelectorAll('th,td'));
          if(cells.length>100)tablesTruncated=true;
          return cells.slice(0,100).map(c=>{const s=text(c);if(s.length>4000)tablesTruncated=true;return s;});
        }));
      }
      const children=Array.from(doc.querySelectorAll('iframe,frame')).filter(visible);
      for(let i=0;i<children.length;i++){
        if(frames.length>=30||depth>=4){frameLimit=true;break;}
        const e=children[i],id=prefix+'f'+i+'.';
        try{
          const child=e.contentDocument;
          if(!child?.body)throw Error('Unavailable or cross-origin frame');
          // Only same-origin frames inherit this tab's observation/action grant.
          const url=child.location.href;
          if(url!=='about:blank'&&child.location.origin!==location.origin)throw Error('Frame origin needs an owner grant');
          frames.push({id,url,status:'observed',title:child.title});visit(child,id,depth+1);
        }catch(_){frames.push({id,url:e.getAttribute('src')||'',status:'origin_or_loading_boundary',actions:[]});}
      }
    };
    visit(document,'',0);
    const mask=s=>secrets.sort((a,b)=>b.length-a.length).reduce((v,p)=>v.split(p).join('[redacted]'),String(s??''));
    const rawText=texts.join('\n'),body=mask(rawText);
    for(const e of elements){
      e.name=mask(e.name).slice(0,2000);if(e.value!==null)e.value=mask(e.value).slice(0,10000);
      if(e.href!==undefined)e.href=mask(e.href).slice(0,4000);
      for(const field of ['placeholder','inputName','text','title'])if(e[field]!==undefined)e[field]=mask(e[field]);
      if(e.form){e.form.action=mask(e.form.action).slice(0,4000);e.form.name=mask(e.form.name);}
      if(e.dates)for(const d of e.dates){d.text=mask(d.text);d.datetime=mask(d.datetime);}
      if(e.options)for(const o of e.options){o.value=mask(o.value).slice(0,2000);o.label=mask(o.label).slice(0,1000);}
    }
    for(const table of tables)for(const row of table)for(let i=0;i<row.length;i++)row[i]=mask(row[i]).slice(0,4000);
    const login=Array.from(indexed.values()).some(e=>(e.type==='password'||passwords.has(e))&&e.closest('form')&&signIn.test(text(e.closest('form'))+' '+Array.from(e.closest('form').elements||[]).filter(f=>f.type==='submit').map(f=>f.value||'').join(' ')));
    const value={title:mask(document.title),url:location.href,text:body.slice(0,40000),elements,totalElements,truncated:totalElements>500||body.length>40000||frameLimit,tables,tablesTruncated,frames,readyState:document.readyState,
      authentication:{required:login,needs:login?'owner':null},automation:{userAgent:navigator.userAgent,webdriver:navigator.webdriver},
      frontier:['Cross-origin frames need a separate owner grant; canvas pixels and closed shadow roots need visual observation.']};
    if(!geometryRequired)value.scrollPosition=[globalThis.scrollX||0,globalThis.scrollY||0];
    value.accessibility=elements.map(e=>`${e.id} ${e.role} ${e.name}${e.value===null?'':' value='+e.value}`).join('\n');
    // Animated transforms and layout reflow do not invalidate a semantic DOM
    // action. Values, names, IDs, URLs, enabled state and content still do.
    const raw=JSON.stringify(value,(key,v)=>['bounds','geometryAvailable'].includes(key)?undefined:v);let hash=2166136261;for(let i=0;i<raw.length;i++)hash=Math.imul(hash^raw.charCodeAt(i),16777619);
    value.revision=(hash>>>0).toString(16);return value;
  };
  const get=(value,path)=>{
    if(typeof path!=='string'||!path.startsWith('/')||path.length>1000)throw Error('Verification needs a bounded JSON Pointer');
    for(const raw of path.slice(1).split('/')){const key=raw.replace(/~1/g,'/').replace(/~0/g,'~');if(['__proto__','prototype','constructor'].includes(key))throw Error('Invalid verification pointer');value=value?.[key];}
    return value;
  };
  const verify=(before,after,args)=>{
    if(args.expect){
      const expected=args.expect,actual=get(after,expected.path);
      if(Object.keys(expected).some(k=>!['path','equals','contains'].includes(k))||('equals' in expected)===('contains' in expected))throw Error('Verification needs exactly equals or contains');
      return {verified:'equals' in expected?JSON.stringify(actual)===JSON.stringify(expected.equals):typeof actual==='string'&&actual.includes(String(expected.contains)),check:expected,actual};
    }
    const row=after.elements.find(e=>e.id===String(args.element));
    if(args.action==='fill'||args.action==='select')return {verified:!!row&&row.value===String(args.value??''),check:{element:args.element,value:String(args.value??'')}};
    if(args.action==='scroll'){const e=indexed.get(String(args.element)),r=e?.getBoundingClientRect();return {verified:!!r&&r.top>=0&&r.top<e.ownerDocument.defaultView.innerHeight,check:'target_in_view'};}
    return {verified:before.revision!==after.revision,check:'observed_state_changed'};
  };
  const act=args=>{
    const e=indexed.get(String(args.element));
    if(!e||!actions(e).includes(args.action))throw Error('Target unavailable');
    if(args.action==='click'){
      const win=e.ownerDocument.defaultView,r=e.getBoundingClientRect();
      const init={bubbles:true,cancelable:true,composed:true,view:win,button:0,clientX:r.x+r.width/2,clientY:r.y+r.height/2};
      // Menus commonly activate on pointerdown, while links/forms activate on
      // click. Send one press/release sequence and exactly one click; never
      // retry a dispatch because its effect was not confirmed.
      if(typeof win.PointerEvent==='function')e.dispatchEvent(new win.PointerEvent('pointerdown',{...init,buttons:1,pointerId:1,pointerType:'mouse',isPrimary:true}));
      e.dispatchEvent(new win.MouseEvent('mousedown',{...init,buttons:1}));
      if(typeof win.PointerEvent==='function')e.dispatchEvent(new win.PointerEvent('pointerup',{...init,buttons:0,pointerId:1,pointerType:'mouse',isPrimary:true}));
      e.dispatchEvent(new win.MouseEvent('mouseup',{...init,buttons:0}));
      e.click();
    }
    else if(args.action==='fill'){
      const win=e.ownerDocument.defaultView,proto=e.tagName==='TEXTAREA'?win.HTMLTextAreaElement.prototype:win.HTMLInputElement.prototype;
      // WebView2 exposes a native prototype setter; semantic DOM engines may
      // put value on the instance instead. Both paths still require a fresh
      // observed value match in verify(), so assignment alone is no receipt.
      const setter=Object.getOwnPropertyDescriptor(proto,'value')?.set;
      if(setter)setter.call(e,String(args.value??''));
      else e.value=String(args.value??'');
      e.dispatchEvent(new win.Event('input',{bubbles:true}));e.dispatchEvent(new win.Event('change',{bubbles:true}));
    }else if(args.action==='select'){e.value=String(args.value??'');e.dispatchEvent(new e.ownerDocument.defaultView.Event('change',{bubbles:true}));}
    else if(args.action==='submit'){
      const form=e.form,win=e.ownerDocument.defaultView;
      if(!form){
        if(!searchEditable(e)||readOnly(e))throw Error('Observed input has no submission affordance');
        // Search widgets often submit through their Enter handler rather than
        // an HTML form. Dispatch one keyboard sequence to the observed field;
        // handlers own navigation, and the executor still checks the effect.
        const init={key:'Enter',code:'Enter',keyCode:13,which:13,charCode:13,bubbles:true,cancelable:true,composed:true};
        const allowed=e.dispatchEvent(new win.KeyboardEvent('keydown',init));
        if(allowed)e.dispatchEvent(new win.KeyboardEvent('keypress',init));
        e.dispatchEvent(new win.KeyboardEvent('keyup',init));
      }
      else if(typeof form.requestSubmit==='function')form.requestSubmit();
      else {
        if(typeof form.checkValidity==='function'&&!form.checkValidity())return;
        const event=new win.Event('submit',{bubbles:true,cancelable:true});
        if(form.dispatchEvent(event)){
          const submit=win.HTMLFormElement?.prototype?.submit;
          if(typeof submit!=='function')throw Error('Form submission unavailable in this engine');
          submit.call(form);
        }
      }
    }
    else if(args.action==='drag'){
      const target=indexed.get(String(args.destination)),win=e.ownerDocument.defaultView;
      if(!target||target.ownerDocument!==e.ownerDocument||secret(target)||disabled(target)||!visible(target))throw Error('Drag destination unavailable');
      if(typeof win.DataTransfer!=='function'||typeof win.DragEvent!=='function')throw Error('This engine does not support drag events');
      const dataTransfer=new win.DataTransfer(),start=e.getBoundingClientRect(),end=target.getBoundingClientRect();
      const dispatch=(node,type,r)=>node.dispatchEvent(new win.DragEvent(type,{bubbles:true,cancelable:true,composed:true,dataTransfer,clientX:r.x+r.width/2,clientY:r.y+r.height/2}));
      if(dispatch(e,'dragstart',start)){
        dispatch(target,'dragenter',end);
        // HTML drop targets opt in by cancelling dragover. Never manufacture a drop.
        if(!dispatch(target,'dragover',end))dispatch(target,'drop',end);
      }
      dispatch(e,'dragend',end);
    }
    else if(args.action==='scroll')e.scrollIntoView({block:'center',behavior:'instant'});
    else throw Error('Unknown action');
  };
  const focusKeyTarget=id=>{
    const e=indexed.get(String(id));
    if(!e||!e.isConnected||!actions(e).includes('key'))throw Error('Key target unavailable');
    e.focus();
    return e.ownerDocument.activeElement===e;
  };
  Object.defineProperty(globalThis,'__neyviaProjection',{value:Object.freeze({snapshot,verify,act,focusKeyTarget,secret}),writable:false,configurable:false});
})();
