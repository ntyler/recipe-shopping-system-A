/* One shared list, two views. The recipient never needs the account shell. */
(() => {
'use strict';
const config = document.currentScript.dataset, owner = config.owner || '';
const link = owner ? '' : location.hash.slice(1);
const api = owner ? '/api/shopping/handoff' : '/api/shop-trip';
if (owner) window.aiPantryHandoff = true;
const $ = (q, el = document) => el.querySelector(q);
const all = (q, el = document) => [...el.querySelectorAll(q)];
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({
    '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
}[c]));
const paths = {
    send:'M21 3 3 10l8 3 3 8 7-18M11 13 21 3',
    camera:'M3 6h4l2-3h6l2 3h4v14H3z M16 13a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
    shield:'M12 2 3 6v6q0 5 9 10 9-5 9-10V6z M8 12l3 3 5-6',
    check:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6',
    chat:'M4 17a9 9 0 1 1 3 3l-5 1zM8 10h8M8 14h5',
    swap:'M3 7h17l-4-4m5 14H4l4 4M3 17l4-4M21 7l-4 4',
    clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 6v6l4 2',
    link:'M9 15l6-6M11 6l2-2a5 5 0 0 1 7 7l-3 3M13 18l-2 2a5 5 0 0 1-7-7l3-3',
    close:'M5 5l14 14M19 5 5 19', more:'M5 12h.1M12 12h.1M19 12h.1',
    cart:'M2 3h3l3 12h11l3-9H6M10 20h.1M18 20h.1',
    leaf:'M4 19C1 4 14 4 21 3c0 12-2 20-17 16l10-9M4 19l-2 3',
    upload:'M4 15v5h16v-5M12 15V3m-5 5 5-5 5 5'
};
const icon = k => `<svg aria-hidden="true" class="ho-icon" viewBox="0 0 24 24"><path d="${paths[k] || paths.check}"/></svg>`;
const button = (act,title,style='',symbol='',attr='') => `<button type="button" class="${style}" data-ho="${act}" ${attr}>${symbol ? icon(symbol) : ''}${esc(title)}</button>`;
const mini = (act,title,symbol,attr='') => button(act,'','ho-mini',symbol,`aria-label="${esc(title)}" title="${esc(title)}" ${attr}`);
const field = (label,name,value='',extra='') => `<label>${label}<input name="${name}" value="${esc(value)}" ${extra}></label>`;
const popup = document.createElement('dialog');
popup.className='ho ho-dialog';
popup.setAttribute('aria-labelledby','ho-title');
const alert = document.createElement('div');
alert.className='ho ho-alert';
alert.setAttribute('role','status');
alert.hidden=true;
document.body.append(popup,alert);
let trip, listing=[], page='list', mode='', picked, draft, pendingScan, files=[], photoURLs=[], seenMsg=0;
let busy=false, polling=false, offline=false, toastTimer, closed=false, folded=false;
const seen = new Set(), thumbnails=new Map();
const row = id => trip.rows.find(i=>i.id===id);
const count = () => trip.rows.filter(i=>i.checked).length;
const who = () => owner ? esc(trip.shopper) : 'you';
const withRow = r => `data-line="${r.id}"`;
const byId = (id) => trip.scans.find(s=>s.id===id);
const stamp = time => new Date(time*1000).toLocaleTimeString([], {hour:'numeric',minute:'2-digit'});
const quantity = item => item.qty==='Set quantity'?'As needed':item.qty || [item.amount,item.unit].join(' ');
const localOnly = url => ['localhost','127.0.0.1','0.0.0.0','[::1]'].includes(new URL(url,location.origin).hostname);
const remaining = () => {
    const minutes=Math.max(0,Math.ceil((trip.expires*1000-Date.now())/60000));
    return minutes>59 ? Math.floor(minutes/60)+'h '+minutes%60+'m left' : minutes+' min left';
};
const auth = () => owner ? {'X-Viewer-User-Id':owner, 'X-CSRF-Token':config.csrf} : {'X-Shopping-Link':link};
async function request(payload, query='', photos=null) {
    const headers=auth();
    let body;
    if(payload && photos) {
        body=new FormData(); body.append('data',JSON.stringify(payload));
        photos.forEach(file=>body.append('photo',file));
    } else if(payload) {
        headers['Content-Type']='application/json';
        body=JSON.stringify(payload);
    }
    const res=await fetch(api+query,{method:body?'POST':'GET',headers,body,cache:'no-store',credentials:owner?'same-origin':'omit'});
    const data=await res.json().catch(()=>({error:res.status===413?'Photos too large. Try a smaller file.':'Could not reach AI Pantry. Reopen the list.'}));
    if(!res.ok || !data.ok) throw Object.assign(Error(data.error||'Could not save the change.'),{code:res.status});
    return data;
}
function clearPhotos(){
    photoURLs.forEach(url=>URL.revokeObjectURL(url)); photoURLs=[];
}
function releaseTrip(){
    for(const url of thumbnails.values()) URL.revokeObjectURL(url);
    thumbnails.clear(); seen.clear(); seenMsg=0; trip=null;
}
function thumbnail(id,alt='View label photo'){
    return id ? `<button type="button" data-ho="zoom" data-photo="${id}" class="ho-thumb" aria-label="${alt}"><img data-jpeg="${id}" alt="Product label"></button>` : '';
}
async function hydrate(){
    if(!trip) return;
    const current=trip.id;
    for(const el of all('.ho img[data-jpeg]:not([src])')){
        const key=el.dataset.jpeg;
        if(!el.isConnected) continue;
        try {
            if(!thumbnails.has(key)){
                const res=await fetch('/api/shop-trip/photo/'+key+(owner?'?id='+current:''),{headers:auth(),credentials:owner?'same-origin':'omit'});
                if(!res.ok || !trip || trip.id!==current) continue;
                const blob=await res.blob();
                if(!thumbnails.has(key) && trip && trip.id===current) thumbnails.set(key,URL.createObjectURL(blob));
            }
            if(thumbnails.has(key)) el.src=thumbnails.get(key);
        } catch { el.alt='Photo unavailable'; }
    }
}
function toast(text, action='', name=''){
    clearTimeout(toastTimer);
    alert.innerHTML=`<span>${esc(text)}</span>${action?button(action,name,'ho-main'):''}${mini('hide-toast','Dismiss','close')}`;
    alert.hidden=false;
    toastTimer=setTimeout(()=>alert.hidden=true,action?15000:4800);
}
function error(e){
    const msg=e.message||'Check your connection and try again.';
    if(popup.open) {
        const area=$('.ho-error',popup);
        area.textContent=msg; area.scrollIntoView({block:'nearest'});
    } else toast(msg);
}
function dialog(kind,title,html,mark=''){
    mode=kind;
    popup.innerHTML=`<div class="ho-top"><h2 id="ho-title">${mark?icon(mark):''}${esc(title)}</h2>${mini('close','Close','close')}</div>
        <div class="ho-body">${html}<div role="alert" class="ho-error"></div></div>`;
    if(!popup.open) popup.showModal();
    popup.scrollTop=0;
    alert.hidden=true;
    hydrate();
}
function close(){
    popup.close(); mode=''; clearPhotos(); files=[]; pendingScan=null;
}
popup.addEventListener('cancel',ev=>{ev.preventDefault();if(!busy) close();});
function badge(s){
    if(!s) return '';
    const title={match:'No conflict found',conflict:'Rule conflict',review:'Check the label'}[s.status];
    return `<span class="ho-badge ${s.status}">${icon(s.status==='conflict'?'close':'shield')}${title}</span>`;
}
function photoStrip(s){
    return `<div class="ho-photos">${s.photos.map(k=>thumbnail(k)).join('')}</div>`;
}
function rules(labels){
    return labels.length ? `<details class="ho-rule"><summary>${icon('shield')}${esc(labels[0])}${labels.length>1?' + '+(labels.length-1):''}</summary>
        <div>${labels.map(esc).join(' · ')}</div></details>` : '<small>No food rules selected</small>';
}
function line(r){
    const a=withRow(r), checked=r.checked, pending=r.pending, disabled=pending?'disabled':'';
    const name=esc(r.name), note=esc(quantity(r));
    let state='';
    if(r.original) state=`<small class="match">${icon('swap')}Replaces ${esc(r.original)}</small>`;
    if(r.scanning*1000>Date.now()) state+='<small class="match">Scanning now…</small>';
    else if(pending) state+=`<small class="review">${icon('swap')}${owner?'Substitution requested':'Waiting for approval'}</small>`;
    else if(r.skipped) state+='<small class="review">Unavailable</small>';
    else if(r.decision==='decline') state+='<small class="review">Declined · Try another product</small>';
    else if(r.decision==='approve'&&!checked) state+='<small class="match">Approved · Waiting for checkoff</small>';
    if(r.scan&&!pending) state+=button('inspect',r.scan.status==='match'?'Label checked':r.scan.status==='review'?'Check label':'Rule conflict','ho-flat '+r.scan.status,'shield',`data-scan="${r.scan.id}"`);
    const box=`<input type="checkbox" aria-label="${name}" data-tick="${r.id}" ${checked?'checked':''} ${disabled} ${owner?'disabled':''}>`;
    return `<div class="ho-item ${pending?'ho-wait':''}" ${a}>
      <label>${box}<span class="${checked?'ho-done':''}">${name}</span></label><span class="ho-qty">${note}</span>
      ${owner ? pending ? button('review-swap','Review','ho-secondary','',a):'' :
          (pending?button('withdraw','Withdraw','','',a):mini('camera','Scan '+name,'camera',a)+mini('options','Options for '+name,'more',a))}
      ${state?`<div class="ho-caption">${state}</div>`:''}</div>`;
}
function rows(){
    const groups=new Map();
    for(const r of trip.rows){
        if(!groups.has(r.section)) groups.set(r.section,[]);
        groups.get(r.section).push(r);
    }
    return [...groups].map(([name,list])=>`<div class="ho-section">${icon(name.toLowerCase().includes('produce')?'leaf':'cart')}${esc(name)} <small>(${list.length})</small></div>
        ${list.map(line).join('')}`).join('');
}
function proposal(r){
    const p=r.pending;
    return `<article class="ho-proposal"><strong class="review">${icon('swap')} Needs your approval</strong>
        <h3>${esc(r.name)} unavailable</h3>${p.note?`<p>“${esc(p.note)}”</p>`:''}
        <div class="ho-pair">${thumbnail(p.photo||p.scan?.photos[0])}<div><b>${esc(p.name)}</b>
        <small>${esc(p.amount)} ${esc(p.unit)}</small>${p.scan?badge(p.scan):'<small>Label not checked</small>'}</div></div>
        ${button('review-swap','Review substitution','ho-main ho-wide','',withRow(r))}</article>`;
}
function feed(){
    const feed=trip.events.slice(0,35).map(e=>{
        const scan=byId(e.scan);
        return `<div class="ho-entry">${scan?.photos.length?thumbnail(scan.photos[0]):icon(({scan:'shield',request:'swap',approve:'swap',open:'link'})[e.kind]||'check')}
        <div><b>${esc(e.label)}</b>${scan?`${badge(scan)}<small>${esc(scan.details[0]||scan.product)}</small>
        ${button('inspect','View label','ho-flat','','data-scan="'+scan.id+'"')}`:''}
        <small>${stamp(e.time)}</small></div></div>`;
    }).join('');
    return `<h3>${who()}’s activity</h3>${trip.rows.filter(r=>r.pending).map(proposal).join('')}
        ${feed || '<p>Waiting for the shopper to open the link.</p>'}`;
}
function status(){
    return `<div class="ho-progress"><div><b><span class="ho-dot"></span>${owner ? who()+(trip.state==='finished'?' finished shopping':trip.opened?' is shopping':' · Link ready'):'Shopping list'}</b>
        <strong>${count()} of ${trip.rows.length} in cart</strong></div>
        <progress aria-label="Items in cart" max="${trip.rows.length}" value="${count()}"></progress></div>`;
}
function paint(){
    const root=$('#ho-live');
    if(!root) return;
    root.hidden=!trip;
    root.closest('#shoppingListsPage')?.classList.toggle('ho-following',!!trip && !folded);
    if(!trip){root.innerHTML='';return;}
    const messages=trip.messages.filter(m=>m.owner!==!!owner).length;
    const chat=button('chat',(owner?'Message '+trip.shopper:'Message sender')+(messages>seenMsg?' ('+(messages-seenMsg)+')':''),'','chat');
    const finished=trip.state==='finished';
    const notice=`<div class="ho-offline" ${offline?'':'hidden'}>Updates paused. Reconnecting…</div>`;
    if(owner){
        const choices=listing.length>1 ? `<select id="ho-choose" aria-label="Shared trip">${listing.map(t=>`<option value="${t.id}" ${t.id===trip.id?'selected':''}>${esc(t.title || t.list)} · ${esc(t.shopper)}</option>`).join('')}</select>`:'';
        const pending=trip.rows.filter(r=>r.pending).length;
        root.innerHTML=notice+`<div class="ho-bar">${status()}<div class="ho-actions">${choices}
            ${finished?button('review','Review purchases','ho-main','check'):chat+(trip.list==='current'?'':button('manage','Manage link','','link'))}
            ${button('fold',folded?'Show live list':'Original list','ho-flat')}</div></div>
            ${folded?'':`<div class="ho-switch"><button data-ho="list" aria-pressed="${page==='list'}">List</button>
            <button data-ho="activity" aria-pressed="${page==='activity'}">Activity${pending?' ('+pending+')':''}</button></div>
            <div class="ho-columns" data-page="${page}"><section class="ho-card"><div class="ho-between"><h3>${esc(trip.title)}</h3>${finished?'':`<small data-ho-expiry>${remaining()}</small>`}</div>
            ${rules(trip.labels)}${rows()}</section><aside class="ho-card">${feed()}</aside></div>`}`;
    } else {
        root.innerHTML=notice+`<div class="ho-between"><h1>${esc(trip.title)}</h1><small data-ho-expiry>${remaining()}</small></div>
            ${trip.note?`<p>${esc(trip.note)}</p>`:''}${status()}${rules(trip.labels)}
            ${rows()}
            <footer>${button('choose-scan','Scan product','','camera')}${button('finish','Finish shopping','ho-main','check')}</footer>`;
        const inbox=$('#ho-messages');
        if(inbox) inbox.innerHTML=chat;
        else root.insertAdjacentHTML('beforeend',chat);
    }
    hydrate();
}

function currentChecks(rows){
    return rows.filter(r=>r.members?.length && r.members.every(n=>
        localStorage.getItem('item-checked:'+n.trim().toLowerCase().replace(/\s+/g,' '))==='1')).map(r=>r.id);
}
async function start(list){
    dialog('loading','Send to shopper','<p>Checking quantities and food rules…</p>','send');
    try{
        const res=await request(null,'?preview='+encodeURIComponent(list));
        if(!popup.open) return;
        draft=res.preview;
        const local=localOnly(res.base || location.origin);
        const write=res.sms?'Send text':'Open text message';
        dialog('start','Send to shopper',`<div class="ho-pair">${icon('cart')}<b>${esc(draft.title)}</b><span class="ho-pill">${draft.rows.length} items</span></div>
            <div class="ho-fields">${field('Shopper name','shopper','','maxlength="40" placeholder="Dad" autocomplete="off"')}
            ${field('Mobile number','phone','','type="tel" maxlength="30" placeholder="For text messages"')}</div>
            <label>Message<textarea name="note" maxlength="240" rows="2">Can you grab these on your way home?</textarea></label>
            <div class="ho-entry">${icon('check')}<div><b>This list only</b><small>Anyone with the link can check off items, scan labels and ask for substitutions. Changes to your original list won’t be shared.</small></div></div>
            <b>Food rules shared with shopper</b>${rules(draft.labels)}
            <label class="ho-choice"><input name="ai" type="checkbox">Allow up to 12 AI label readings using my allowance</label>
            <p>${icon('clock')} Link ends when shopping finishes or after 24 hours.</p>
            ${local?'<small class="review">This address only works on this computer. To text the list, open AI Pantry at an address your shopper can reach.</small>':
                !res.sms?'<small>Use your device’s messaging app or copy the link.</small>':''}
            <div class="ho-actions">${button('create-copy','Copy link',local?'ho-main':'','link')}${button('close','Cancel')}${local?'':button('create-sms',write,'ho-main','send')}</div>`,'send');
    } catch(e){close();throw e;}
}
function tripURL(){ return new URL(trip.link,location.origin).href; }
function manage(phone='',info=''){
    const url=tripURL();
    const local=localOnly(url);
    const sms='sms:'+encodeURIComponent(phone)+( /iPad|iPhone|iPod/.test(navigator.userAgent)?'&':'?')+'body='+encodeURIComponent(trip.note+'\n'+url);
    dialog('manage','Shopper link',`${info?`<strong class="match">${esc(info)}</strong>`:''}
        <p>${who()} · ${esc(trip.title)} · ${remaining()}</p>
        ${local?'<p class="review">This address only works on this computer. Open AI Pantry at its phone-accessible address before copying a link.</p>':''}
        ${field('Shopping link','url',url,'readonly')}
        <div class="ho-actions">${button('copy','Copy link','','link')}${navigator.share?button('share','Share…','','send'):''}
        ${!local?`<a class="ho-button" href="${esc(sms)}">Open text message</a>`:''}</div>
        <small>Anyone with the link can use this shopping list until access ends.</small>
        <div class="ho-actions">${button('revoke','Turn off link','ho-danger')}${button('close','Done','ho-main')}</div>`,'link');
}
async function copy(){
    const input=$('[name=url]',popup);
    input.select();
    try { await navigator.clipboard.writeText(input.value); }
    catch{ if(!document.execCommand('copy')) throw Error('Select and copy the link above.'); }
    $('h2',popup).textContent='Link copied';
}
async function create(text){
    const phone=$('[name=phone]',popup).value.trim(), shopper=$('[name=shopper]',popup).value.trim();
    if(text && !/^\+?[\d .()\-]+$/.test(phone) || text && phone.replace(/\D/g,'').length<7)
        throw Error('Enter a mobile number or use Copy link.');
    const res=await request({action:'create', list:draft.list, fingerprint:draft.fingerprint,
        shopper, ai:$('[name=ai]',popup).checked, note:$('[name=note]',popup).value,
        checks:draft.list==='current'?currentChecks(draft.rows):[]});
    accept(res.trip);
    manage(phone);
    if(!text) return copy();
    if(res.sms){
        await request({action:'sms',id:trip.id,phone});
        manage(phone,'Text sent to '+trip.shopper);
    } else {
        const local=$('a.ho-button',popup);
        if(local) local.click();
    }
}
function reviewSwap(r){
    picked=r;
    const p=r.pending, s=p.scan;
    if(!p) throw Error('This request has been resolved.');
    dialog('review-swap','Review substitution',`<div class="ho-pair">${icon('swap')}<div><h3>${esc(r.name)} · ${esc(quantity(r))}</h3><small class="review">Unavailable</small></div></div>
        <strong>${who()} suggests</strong>
        <div class="ho-pair">${thumbnail(p.photo||s?.photos[0])}<div><h3>${esc(p.name)}</h3>
        <p>${esc(p.amount)} ${esc(p.unit)}</p>${s?badge(s):'<span class="review">No label check</span>'}</div></div>
        ${p.note?`<p>“${esc(p.note)}”</p>`:''}
        ${s?`<details><summary>View label</summary>${photoStrip(s)}<p>${esc(s.text)}</p>${s.details.map(esc).join('<br>')}</details>`:''}
        <small>Approving changes this trip only. ${who()} still has to check it off.</small>
        ${button('approve','Approve '+p.name,'ho-main ho-wide')}
        <div class="ho-actions">${button('decline','Try another')}${button('skip','Skip item')}${button('chat','Message '+trip.shopper,'','chat')}</div>`);
}
function review(){
    const bought=trip.rows.filter(r=>r.checked), left=trip.rows.filter(r=>!r.checked);
    dialog('review',trip.shopper+' finished shopping',`<b>${esc(trip.title)} · ${count()} of ${trip.rows.length} items bought</b>
        <h3>Review purchases</h3><small>Confirm actual quantities and units before adding items to the pantry.</small>
        <div>${bought.map(r=>`<div class="ho-buy" ${withRow(r)}>
            <label><input type="checkbox" checked data-include><span>${esc(r.name)}${r.original?`<small>Replaces ${esc(r.original)}</small>`:''}</span></label>
            <input name="amount" aria-label="Amount of ${esc(r.name)}" value="${esc(r.amount)}" placeholder="Qty" maxlength="32">
            <input name="unit" aria-label="Unit of ${esc(r.name)}" value="${esc(r.unit)}" maxlength="40" placeholder="unit"></div>`).join('')}</div>
        ${left.length?`<b class="review">Not purchased · Keep on list</b><div>${left.map(r=>esc(r.name)).join(', ')}</div>`:''}
        <small>Your pantry hasn’t changed yet. Confirming closes this trip.</small>
        <div class="ho-actions">${button('revoke','Dismiss trip','ho-flat')}${button('close','Review later')}
        ${bought.length?button('confirm','Add '+count()+' to pantry','ho-main'):''}</div>`,'check');
}
function chat(){
    dialog('chat',owner?'Message '+trip.shopper:'Message sender',`<div class="ho-thread" aria-live="polite"></div>
        <label>Message<textarea name="chat" placeholder="Write a message…" maxlength="500" rows="2"></textarea></label>
        ${button('say','Send','ho-main','send')}`,'chat');
    messages();
    $('textarea',popup).focus();
}
function messages(){
    const area=$('.ho-thread',popup);
    if(!area) return;
    area.innerHTML=trip.messages.map(m=>`<p class="${m.owner===!!owner?'ho-mine':''}">${esc(m.text)}<small>${stamp(m.time)}</small></p>`).join('')||'<small>Messages are shared only on this trip.</small>';
    area.scrollTop=area.scrollHeight;
    seenMsg=trip.messages.filter(m=>m.owner!==!!owner).length;
}
function substitution(r,scan){
    picked=r; pendingScan=scan;
    const defaults=draft?.replacement || {};
    dialog('substitute','Request substitution',`<h3>${esc(r.name)} · ${esc(quantity(r))}</h3>
        ${field('Suggested replacement','product',defaults.product||scan?.product||'','maxlength="100" placeholder="Lime juice"')}
        <div class="ho-fields">${field('Amount','amount',defaults.amount||'1','maxlength="25"')}${field('Unit','unit',defaults.unit||'each','maxlength="32"')}</div>
        <label>Message<textarea name="note" rows="2" maxlength="300" placeholder="They’re out. Does this work?">${esc(defaults.note||'')}</textarea></label>
        ${scan?`${photoStrip(scan)}${badge(scan)}<small>Photo and label check included</small>`:
            button('scan-replacement','Scan replacement','','camera')}
        <label>Product photo (optional)<input type="file" accept="image/*" data-replacement-photo></label>
        <small>The sender will see your suggestion and photo before the item changes.</small>
        ${button('ask','Send request','ho-main ho-wide','send')}`,'swap');
}
function options(r){
    picked=r;
    dialog('options',r.name,`${r.checked?button('uncheck','Uncheck item'):button('replace','Request substitution','','swap')+
        button(r.skipped?'restore':'unavailable',r.skipped?'Mark available':'Unavailable · Skip item')}
        ${button('chat','Message sender','','chat')}${button('close','Cancel','ho-flat')}`);
}
function scanner(r,alternative=false){
    picked=r; pendingScan=null; files=[]; clearPhotos();
    dialog(alternative?'alt-camera':'camera','Scan products',`<b>${alternative?'Replacement for ':''}${esc(r.name)}</b>
        ${rules(trip.labels)}
        <div class="ho-inset"><h3>Add package photos</h3>
        <p>Photograph the ingredients, warnings and nutrition label on one product.</p>
        <div class="ho-photos" id="ho-images"></div>
        <div class="ho-actions">${button('take','Take photo','ho-main','camera')}${button('upload','Upload photos','','upload')}</div>
        <input hidden type="file" name="take" accept="image/*" capture="environment">
        <input hidden type="file" name="upload" multiple accept="image/jpeg,image/png,image/webp,image/heic">
        <small>Up to 4 photos. Photos and results are shared with the list owner.</small></div>
        ${trip.ai?`<label class="ho-choice"><input name="consent" type="checkbox">Send photos for AI reading using the sender’s allowance.</label>`:
            '<small>AI reading isn’t enabled for this trip. Enter the label below.</small>'}
        <details ${trip.ai?'':'open'}><summary>Review manually</summary>
        <label>Ingredients and warnings<textarea name="ingredients" rows="4" maxlength="3000" placeholder="Enter the full label, separated by commas"></textarea></label>
        <label class="ho-choice"><input name="complete" type="checkbox">I entered the complete label</label>
        ${button('manual','Check rules','ho-wide','shield')}</details>
        ${trip.ai?button('read','Read with AI','ho-main ho-wide','camera','disabled'):''}`,'camera');
}
function showFiles(){
    clearPhotos();
    $('#ho-images',popup).innerHTML=files.map((f,i)=>{
        const url=URL.createObjectURL(f); photoURLs.push(url);
        return `<button type="button" data-ho="drop" data-index="${i}" title="Remove photo"><img src="${url}" alt="Remove photo ${i+1}">${icon('close')}</button>`;
    }).join('');
    const read=$('[data-ho="read"]',popup);
    if(read) read.disabled=!files.length||!$('[name=consent]',popup).checked;
}
function result(s,inspect=false,alternative=false){
    pendingScan=s;
    picked=row(s.row);
    const retry=button('again','Scan another product','','camera');
    const good=s.status==='match';
    const action=alternative?'attach':'checked';
    dialog(inspect?'inspect':alternative?'alt-result':'result','Check product',`<div><b>${esc(s.name)}</b> · ${s.ai?'AI reading':'Manual review'}</div>
        ${photoStrip(s)}${badge(s)}
        ${s.product?`<strong>${esc(s.product)}</strong>`:''}
        <div>${s.details.map(esc).join('<br>')}</div>
        <details><summary>View label text</summary><p>${esc(s.text)}</p></details>
        <small>Check the package yourself before buying. A scan can miss ingredients or warnings.</small>
        ${inspect?button('close','Done','ho-main'):`<div class="ho-actions">${retry}
        ${s.status!=='conflict'?button(action,alternative?'Use for request':good?'Check off item':'I verified it · Check off','ho-main','check'):button('chat','Message sender','','chat')}</div>`}`,'shield');
}
async function read(ai){
    const alternative=mode==='alt-camera';
    const data=await request({action:'scan', row:picked.id, name:picked.name,
        alternative, ai, consent:!!$('[name=consent]',popup)?.checked, complete:$('[name=complete]',popup).checked,
        ingredients:$('[name=ingredients]',popup).value},'',files);
    accept(data.trip);
    clearPhotos(); files=[];
    result(byId(data.result),false,alternative);
}

const alertsMuted = () => owner && document.documentElement.hasAttribute("data-handoff-muted");
if (owner) document.addEventListener("notifications:handoff", attention);
function attention(){
    if(!trip || !owner) return;
    const pending=trip.rows.filter(r=>r.pending), finished=trip.state==='finished';
    const pop=$('#notificationPopover'),bell=$('#notificationBell');
    if(!pop || !bell) return;
    if(alertsMuted()){
        bell.classList.remove("ho-notice");
        $('#ho-inbox',pop)?.replaceChildren();
        return;
    }
    let slot=$('#ho-inbox',pop);
    if(!slot){
        slot=document.createElement('div');slot.id='ho-inbox';slot.className='ho';
        $('[data-notice-list]',pop)?.before(slot);
    }
    const unread=trip.messages.filter(m=>!m.owner).length>seenMsg;
    bell.classList.toggle('ho-notice',!!pending.length||finished||unread);
    slot.innerHTML=finished ? `<article class="ho-proposal"><b>${who()} finished shopping</b>
        <p>${count()} of ${trip.rows.length} items bought. Your pantry hasn’t changed yet.</p>
        ${button('review','Review purchases','ho-main')}</article>` : pending.map(proposal).join('')+
        (unread?button('chat','Message from '+trip.shopper,'ho-wide','chat'):'');
}
function accept(next){
    if(trip && next.id!==trip.id) {releaseTrip();folded=false;}
    const old=trip;
    trip=next;
    if(!trip) return;
    const main=$('[data-handoff-list="current"] span');
    if(main) main.textContent=trip.list==='current'?(trip.state==='finished'?'Review purchases':'Manage link'):'Send to shopper';
    if(mode==='chat' && popup.open) messages();
    if(!busy && owner && trip.state==='finished' && old?.state==='active' && popup.open && mode!=='review') close();
    paint();attention();
    if(alertsMuted()) return;
    if(owner){
        const pending=trip.rows.find(r=>r.pending&&!seen.has(r.pending.id));
        if(pending){
            seen.add(pending.pending.id);
            toast(trip.shopper+' needs a substitution for '+pending.name,'requests','Review');
        } else if(trip.state==='finished' && old?.state==='active'){
            toast(trip.shopper+' finished shopping','review','Review');
        }
    } else if(old){
        for(const item of trip.rows){
            if(old.rows.some(r=>r.id===item.id&&r.pending)&&!item.pending&&item.decision){
                const message={approve:'Approved · '+item.name,skip:'Skip '+item.name,decline:'Try another replacement for '+item.name};
                toast(message[item.decision]);
            }
        }
    }
    if(old && trip.messages.length>old.messages.length && mode!=='chat' && trip.messages.at(-1)?.owner!==!!owner)
        toast('New trip message','chat','View');
}
function ended(title,description){
    close(); releaseTrip(); closed=true; alert.hidden=true;
    $('#ho-messages')?.replaceChildren();
    $('#ho-live').innerHTML=`<section class="ho-card"><h1>${esc(title)}</h1><p>${esc(description)}</p></section>`;
}
function resetOwner(){
    releaseTrip(); close(); paint();
    const main=$('[data-handoff-list="current"] span');
    if(main) main.textContent='Send to shopper';
    $('#notificationBell')?.classList.remove('ho-notice');
    $('#ho-inbox')?.replaceChildren();
}
async function loadOwner(id){
    const data=await request(null,'?id='+encodeURIComponent(id));
    accept(data.trip);
}
async function poll(){
    if(closed||busy||polling||document.hidden) return;
    polling=true;
    try{
        if(owner){
            const info=await request();
            if(busy) return;
            listing=info.trips;
            const focus=listing.find(x=>x.id===trip?.id)||listing[0];
            if(!focus){
                if(trip) resetOwner();
            } else if(focus.id!==trip?.id || focus.rev!==trip.rev || offline){
                const data=await request(null,'?id='+focus.id);
                if(!busy && (trip?.id!==focus.id || trip.rev<=data.trip.rev)) accept(data.trip);
            }
        } else {
            const data=trip?await request(null,'?rev='+trip.rev):await request({action:'open'});
            if(!busy && data.trip && (!trip || trip.rev<=data.trip.rev)) accept(data.trip);
        }
        if(offline){offline=false;paint();}
        if(trip) for(const el of all('[data-ho-expiry]')) el.textContent=remaining();
    }catch(e){
        if(!owner && e.code===410) ended('Link closed','This trip has finished or the link expired. Ask the sender for a new link.');
        else if(!owner && !trip) $('#ho-live').textContent='Couldn’t open the list. Reconnecting…';
        else if(trip&&!offline){offline=true;paint();}
    }finally{polling=false;}
}
function schedule(){
    poll().finally(()=>setTimeout(schedule,document.hidden?12000:trip?2400:11000));
}
async function update(action,r,fields={}){
    const data=await request({action,id:trip.id,row:r?.id,name:r?.name,...fields});
    if(data.finished) return ended('Shopping complete','Your purchases were sent for review. This shopping link is now closed.');
    if(data.trip) accept(data.trip);
    return data;
}
function warnRevoke(){
    const end=trip.state==='finished';
    dialog('revoke',end?'Dismiss this trip?':'Turn off link?',`<p>${end?'Nothing will be added to your pantry.':'The shopper will lose access now.'} Trip messages, photos and progress will be deleted.</p>
    <div class="ho-actions">${button('close','Cancel')}${button('delete',end?'Dismiss trip':'Turn off link','ho-danger')}</div>`);
}
function finish(){
    const skipped=trip.rows.filter(r=>!r.checked);
    if(trip.rows.some(r=>r.pending)) throw Error('Wait for a decision or withdraw the pending request.');
    const shownRev=trip.rev;
    dialog('finish','Finish shopping?',`<h3>${count()} of ${trip.rows.length} in cart</h3>
        ${skipped.length?`<b class="review">Not purchased</b><div>${skipped.map(r=>esc(r.name)).join(', ')}</div>`:''}
        <p>Send the checked purchases for review and end access to this list?</p>
        <div class="ho-actions">${button('close','Go back')}${button('done','Finish shopping','ho-main','check','data-rev="'+shownRev+'"')}</div>`);
}
async function action(el){
    const k=el.dataset.ho;
    const r=el.dataset.line!==undefined?row(el.dataset.line):picked;
    if(el.hasAttribute('data-handoff-list')){
        const list=el.dataset.handoffList;
        listing=(await request()).trips;
        const existing=listing.find(t=>t.list===list);
        if(existing){
            await loadOwner(existing.id);
            return trip.state==='finished'?review():manage();
        }
        return start(list);
    }
    if(k==='close') return close();
    if(k==='hide-toast'){alert.hidden=true;return;}
    if(k==='create-copy'||k==='create-sms') return create(k==='create-sms');
    if(k==='activity'||k==='list'){page=k;paint();return;}
    if(k==='fold'){folded=!folded;paint();return;}
    if(k==='zoom'){
        const viewer=document.createElement('dialog'); viewer.className='ho ho-zoom';
        viewer.innerHTML=`<img alt="Package label" src="${esc(thumbnails.get(el.dataset.photo))}"><button type="button">Close</button>`;
        document.body.append(viewer);viewer.onclick=()=>viewer.close();viewer.onclose=()=>viewer.remove();viewer.showModal();return;
    }
    if(k==='manage') return manage();
    if(k==='share') return navigator.share({title:trip.title,text:trip.note,url:tripURL()});
    if(k==='copy') return copy();
    if(k==='revoke') return warnRevoke();
    if(k==='delete'){await update('revoke');resetOwner(); toast('Trip closed');return;}
    if(k==='chat') return chat();
    if(k==='say'){
        await update('message',null,{text:$('[name=chat]',popup).value});
        $('[name=chat]',popup).value='';return;
    }
    if(k==='requests') return reviewSwap(trip.rows.find(item=>item.pending));
    if(k==='review-swap') return reviewSwap(r);
    if(['approve','skip','decline'].includes(k)){
        await update(k,r,{request:r.pending.id});close();
        toast(k==='approve'?'Approval sent. Waiting for the shopper to check it off.':'Decision sent');return;
    }
    if(k==='review') return review();
    if(k==='confirm'){
        const entries=all('.ho-buy',popup).filter(b=>$('[data-include]',b).checked).map(b=>({
            row:b.dataset.line, amount:$('[name=amount]',b).value,unit:$('[name=unit]',b).value}));
        await update('confirm',null,{entries}); resetOwner();
        toast('Purchases added to pantry');
        window.dispatchEvent(new Event('pantry-updated'));
        window.dispatchEvent(new CustomEvent('shopping-check-changed'));
        window.workspaceHistory?.update();
        if(window.pantryWorkspace?.active()) window.pantryWorkspace.refresh();
        return;
    }
    if(k==='finish') return finish();
    if(k==='done') return update('finish',null,{rev:Number(el.dataset.rev)});
    if(k==='options') return options(r);
    if(k==='withdraw'||k==='unavailable'||k==='restore'||k==='uncheck'){
        await update(k==='withdraw'?k:k==='uncheck'?'check':'skip',r,{value:k==='unavailable'});close();return;
    }
    if(k==='replace'){draft={};return substitution(r);}
    if(k==='ask'){
        const values=Object.fromEntries(all('[name]',popup).map(x=>[x.name,x.value]));
        const attached=$('[data-replacement-photo]',popup).files[0];
        const result=await request({action:'substitute',row:r.id,name:r.name,...values,scan:pendingScan?.id},
            '',attached?[attached]:null);
        accept(result.trip);close();toast('Request sent');return;
    }
    if(k==='choose-scan') return dialog('choose','Scan product',trip.rows.filter(item=>!item.pending)
        .map(item=>button('camera',item.name,'','camera',withRow(item))).join(''),'camera');
    if(k==='scan-replacement'){
        draft={replacement:Object.fromEntries(all('[name]',popup).map(x=>[x.name,x.value]))};
        return scanner(r,true);
    }
    if(k==='camera'||k==='again') return scanner(r,mode==='alt-result');
    if(k==='take'||k==='upload') return $('input[name='+k+']',popup).click();
    if(k==='drop'){files.splice(Number(el.dataset.index),1);showFiles();return;}
    if(k==='read'||k==='manual') return read(k==='read');
    if(k==='inspect') return result(byId(el.dataset.scan),true);
    if(k==='attach') return substitution(r,pendingScan);
    if(k==='checked'){await update('check',r,{value:true});close();toast('Item checked off');}
}
async function run(fn){
    if(busy) return;
    busy=true;
    popup.classList.add('ho-busy');
    document.body.classList.add('ho-working');
    try{await fn();}
    catch(e){
        if(!owner&&e.code===410) ended('Link closed','Ask the sender for a new shopping link.');
        else if(e.name!=='AbortError'){error(e);if(e.code===409) setTimeout(poll,20);}
    }finally{busy=false;popup.classList.remove('ho-busy');document.body.classList.remove('ho-working');}
}
document.addEventListener('click',event=>{
    const el=event.target.closest('[data-ho],[data-handoff-list]');
    if(!el) return;
    event.preventDefault();
    if(el.closest('#notificationPopover')) $('#notificationBell')?.click();
    run(()=>action(el));
});
document.addEventListener('change',event=>{
    const el=event.target;
    if(el.matches('[data-tick]')){
        const r=row(el.dataset.tick), value=el.checked;
        el.checked=r.checked;
        run(()=>update('check',r,{value}));
    }
    if(el.id==='ho-choose') run(()=>loadOwner(el.value));
    if(!popup.contains(el))return;
    if(el.matches('[type=file]:not([data-replacement-photo])')){
        const selected=[...el.files];el.value='';
        if(files.length+selected.length>4 || selected.some(f=>f.size>10485760)) return error(Error('Choose up to 4 photos, each under 10 MB.'));
        files.push(...selected);showFiles();
    }
    if(el.name==='consent') showFiles();
    if(el.hasAttribute('data-include')){
        const n=all('[data-include]:checked',popup).length, btn=$('[data-ho=confirm]',popup);
        btn.textContent='Add '+n+' to pantry';btn.disabled=!n;
    }
});
document.addEventListener('visibilitychange',()=>{if(!document.hidden) poll();});
window.addEventListener('online',poll);
if(!owner) window.addEventListener('hashchange',()=>location.reload());
schedule();
})();
