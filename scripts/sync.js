// Published inline so that downloaded articles still work without the server.
(()=>{
  'use strict';
  const api='https://124.222.151.173/gewu-sync/v1';
  const allowed=location.origin==='https://xiaooai.github.io' && location.pathname.startsWith('/native-papers/');
  const prefix='native-papers.sync.v1.', accountKey=prefix+'device', localNotes='native-papers.annotations.v1:';
  const page=document.querySelector('#gw-notes')?.dataset.article;
  const $=s=>document.querySelector(s);
  const readAccount=()=>allowed?localStorage.getItem(accountKey):null;
  let account;
  try{account=readAccount()}catch{return}
  let user=account&&JSON.parse(account), credentials, timer, running, queued=false, lastError='';
  const kinds=['progress','notes'];
  const key=(kind,id=user?.id)=>prefix+(id||'local')+'.'+kind;
  function state(kind){
    if(readAccount()!==account)throw Error('设备连接已改变，请刷新页面。');
    return JSON.parse(localStorage.getItem(key(kind))||'null')||{items:{},version:0,dirty:false};
  }
  function save(kind,value){
    if(readAccount()!==account)throw Error('设备连接已改变，请刷新页面。');
    localStorage.setItem(key(kind),JSON.stringify(value));
  }
  function readNotes(url){
    if(!user)return JSON.parse(localStorage.getItem(localNotes+url)||'[]');
    return Object.values(state('notes').items).filter(n=>n.url===url&&!n.deleted);
  }
  function saveNotes(url,list){
    if(!user){localStorage.setItem(localNotes+url,JSON.stringify(list));return}
    const next=state('notes'), ids=new Set(list.map(n=>n.id));
    for(const [k,n] of Object.entries(next.items)){
      if(n.url===url&&!n.deleted&&!ids.has(n.id)){
        next.items[k]={url,id:n.id,updated:Math.max(n.updated+1,Date.now()),deleted:true};
      }
    }
    for(const n of list){
      const k=url+'#'+n.id,old=next.items[k];
      next.items[k]={...n,url};
      if(old?.deleted)next.items[k].updated=Math.max(n.updated,old.updated+1);
    }
    next.dirty=true;
    save('notes',next);
    schedule(50);
  }
  function positions(){
    try{
      const items=state('progress').items;
      if(!user){
        // These older bookmarks had a paragraph ID but no date or percentage.
        const issue=localStorage.getItem('native-papers.fortune-us-2026-12.position.v1');
        if(issue)items['articles/fortune-us-2026-12-2027-01.html']??={anchor:issue,updated:1};
        try{
          const letter=JSON.parse(localStorage.getItem('native-papers.buffett-letters.position.v1'));
          if(letter?.id)items['articles/buffett-letters.html']??={anchor:letter.id,chapter:letter.title,updated:1};
        }catch{}
      }
      return items;
    }catch{return {}}
  }
  window.Gewu={readNotes,saveNotes,positions};

  // The random device code never goes over the wire. Use independent HKDF outputs
  // for the bearer credential and for encrypting the two versioned documents.
  const utf=new TextEncoder();
  function base64(bytes){
    let s='';
    for(let i=0;i<bytes.length;i+=8192)s+=String.fromCharCode(...bytes.subarray(i,i+8192));
    return btoa(s);
  }
  const bytes=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
  const random=n=>crypto.getRandomValues(new Uint8Array(n));
  const newCode=()=>'gw1-'+base64(random(32)).replaceAll('+','-').replaceAll('/','_').slice(0,-1);
  async function derive(code){
    if(!/^gw1-[A-Za-z0-9_-]{43}$/.test(code))throw Error('请粘贴完整的同步码，开头为 gw1-。');
    const secret=await crypto.subtle.importKey('raw',utf.encode(code),'HKDF',false,['deriveBits','deriveKey']);
    const params=label=>({name:'HKDF',hash:'SHA-256',salt:utf.encode('gewu-sync-v1'),info:utf.encode(label)});
    const bits=await crypto.subtle.deriveBits(params('auth'),secret,256);
    const token=Array.from(new Uint8Array(bits),b=>b.toString(16).padStart(2,'0')).join('');
    const aes=await crypto.subtle.deriveKey(params('data'),secret,{name:'AES-GCM',length:256},false,['encrypt','decrypt']);
    return {token,aes,id:token.slice(0,24)};
  }
  function params(iv,kind,revision){
    return {name:'AES-GCM',iv,additionalData:utf.encode(kind+'/'+revision)};
  }
  async function seal(auth,kind,revision,items){
    const iv=random(12);
    const data=await crypto.subtle.encrypt(params(iv,kind,revision),auth.aes,utf.encode(JSON.stringify(items)));
    return base64(iv)+base64(new Uint8Array(data));
  }
  async function openData(auth,kind,{version,payload}){
    if(version===0&&payload==='')return {};
    const data=bytes(payload);
    const clear=await crypto.subtle.decrypt(params(data.slice(0,12),kind,version),auth.aes,data.slice(12));
    const value=JSON.parse(new TextDecoder().decode(clear));
    if(!value||Array.isArray(value)||typeof value!=='object')throw Error('同步记录格式不正确。');
    return value;
  }
  async function request(auth,body){
    const text=JSON.stringify(body);
    const r=await fetch(api,{method:'POST',mode:'cors',redirect:'error',credentials:'omit',
      headers:{Authorization:'Bearer '+auth.token,'Content-Type':'application/json'},
      body:text,keepalive:text.length<45000,signal:AbortSignal.timeout(12000)});
    if(!r.ok){
      const message={404:'找不到对应的云端记录，请核对同步码。',413:'云端记录过大，请先导出标注备份。',429:'请求过于频繁，请稍后重试。',507:'云端空间已满。'}[r.status];
      throw Object.assign(Error(message||'云端连接失败，请稍后重试。'),{status:r.status});
    }
    return r.json();
  }
  // Merge individual annotations (including deletion markers) and one position per article.
  function merge(remote,local){
    const result={...remote};
    let dirty=false;
    for(const [k,v] of Object.entries(local)){
      const prior=remote[k];
      if(!prior||prior.updated<v.updated||(prior.updated===v.updated&&v.deleted&&!prior.deleted)){
        result[k]=v;dirty=true;
      }
    }
    return {items:result,dirty};
  }
  const changed=kind=>window.dispatchEvent(new CustomEvent('gewu-change',{detail:kind}));
  function guard(auth){
    if(user?.id!==auth.id||readAccount()!==account)throw Error('云同步已断开。');
  }
  async function reconcile(auth,kind){
    for(let i=0;i<5;i++){
      guard(auth);
      const snap=state(kind);
      if(snap.dirty){
        const payload=await seal(auth,kind,snap.version+1,snap.items);
        guard(auth);
        try{
          const out=await request(auth,{op:'write',kind,version:snap.version,payload});
          guard(auth);
          const now=state(kind);
          if(now.version===snap.version){
            now.version=out.version;
            now.dirty=JSON.stringify(now.items)!==JSON.stringify(snap.items);
            save(kind,now);
          }
          if(!now.dirty)return;
          continue;
        }catch(e){if(e.status!==409)throw e}
      }
      const out=await request(auth,{op:'read',kind,version:snap.version});
      if(out.payload===undefined)return;
      const remote=await openData(auth,kind,out);
      guard(auth);
      const now=state(kind);
      if(now.version!==snap.version)continue;
      const next=now.dirty?merge(remote,now.items):{items:remote,dirty:false};
      save(kind,{...next,version:out.version});
      changed(kind);
      if(!next.dirty)return;
    }
    throw Error('其他设备也在更新，稍后重试。');
  }
  function explain(e){
    if(e.name==='QuotaExceededError')return '本机存储空间不足，请先导出标注备份。';
    if(e.name==='OperationError')return '无法解密，请核对同步码。';
    if(e.name==='TypeError'||e.name==='TimeoutError')return '暂时连不上云端，联网后会重试。';
    return e.message;
  }
  function schedule(delay=600){
    if(!user)return;
    clearTimeout(timer);
    timer=setTimeout(sync,delay);
    status();
  }
  function sync(){
    if(!user)return Promise.resolve();
    if(running){queued=true;return running}
    clearTimeout(timer);
    const current=user;
    running=(async()=>{
      const auth=await (credentials??=derive(current.code));
      guard(auth);
      const work=await Promise.allSettled(kinds.map(k=>reconcile(auth,k)));
      const failed=work.find(r=>r.status==='rejected');
      if(failed)throw failed.reason;
      lastError='';
    })().catch(e=>{if(user===current)lastError=explain(e)}).finally(()=>{
      running=null;
      status();
      if(queued){queued=false;schedule(100)}
    });
    status();
    return running;
  }
  function localItems(){
    const notes={};
    for(let i=0;i<localStorage.length;i++){
      const k=localStorage.key(i);
      if(!k?.startsWith(localNotes+'articles/'))continue;
      const url=k.slice(localNotes.length);
      for(const n of JSON.parse(localStorage.getItem(k)))notes[url+'#'+n.id]={...n,url};
    }
    return {notes,progress:positions()};
  }
  async function connect(create){
    const code=create?newCode():$('#gs-code').value.trim();
    const auth=await derive(code);
    const incoming={};
    if(create)await request(auth,{op:'create'});
    await Promise.all(kinds.map(async kind=>{
      const out=await request(auth,{op:'read',kind,version:-1});
      incoming[kind]={version:out.version,items:await openData(auth,kind,out)};
    }));
    if(account!==readAccount()||user)throw Error('已在其他页面连接，请刷新。');
    const source=$('#gs-merge').checked?localItems():{notes:{},progress:{}};
    const profile={code,id:auth.id};
    try{
      for(const kind of kinds){
        const {version,items}=incoming[kind];
        localStorage.setItem(key(kind,auth.id),JSON.stringify({version,...merge(items,source[kind])}));
      }
      localStorage.setItem(accountKey,JSON.stringify(profile));
    }catch(e){
      for(const kind of kinds)localStorage.removeItem(key(kind,auth.id));
      throw e;
    }
    user=profile;account=JSON.stringify(profile);credentials=Promise.resolve(auth);
    $('#gs-code').value='';
    screen(create);
    changed('notes');changed('progress');
    window.dispatchEvent(new Event('gewu-connected'));
    sync();
  }
  async function disconnect(){
    if(kinds.some(k=>state(k).dirty)){
      await sync();
      if(kinds.some(k=>state(k).dirty))throw Error('还有本机改动未上传，请联网同步后再断开。');
    }
    if(!confirm('已保存同步码吗？断开后将移除此设备的云端缓存，保留云端数据和连接前的本地记录。'))return;
    const id=user.id;
    localStorage.removeItem(accountKey);
    account=null;user=null;credentials=null;lastError='';
    for(const k of kinds)localStorage.removeItem(key(k,id));
    screen(false);
    changed('notes');changed('progress');
  }
const dialog=$('#gs-dialog'), button=$('#gs-open');
  function status(){
    let label='云同步',hint='在多台设备上同步批注和进度';
    if(user){
      const pending=kinds.some(k=>state(k).dirty);
      label=lastError?'待同步':running?'同步中':pending?'待同步':'已同步';
      hint=lastError||(running?'正在同步…':pending?'本机改动将在联网后自动同步。':'已连接。批注和阅读位置会自动同步。');
    }
    $('#gs-info').textContent=hint;
    button.title=hint;
    button.toggleAttribute('data-warn',!!lastError);
    button.querySelector('span').textContent=label;
    const help=$('#gw-storage');
    if(help)help.textContent=user?'批注会自动同步。点击顶部云朵可在其他设备连接。':
      allowed?'标注保存在本机。点击顶部「云同步」可跨设备阅读。':'标注保存在本机，可以导出备份。';
  }
  function screen(created){
    $('#gs-start').hidden=!!user;$('#gs-connected').hidden=!user;
    $('#gs-title').textContent=created?'云同步已开启':'云同步';
    $('#gs-msg').textContent=created?'请复制并保存同步码，以便连接其他设备。':'';
    $('#gs-secret').value=user?.code||'';
    $('#gs-secret').type='password';$('#gs-show').textContent='显示';
    status();
  }
  function action(fn){
    return async()=>{
      const controls=dialog.querySelectorAll('button:not(#gs-close)');
      controls.forEach(b=>b.disabled=true);
      $('#gs-msg').textContent='';
      try{await fn()}catch(e){$('#gs-msg').textContent=explain(e)}
      finally{controls.forEach(b=>b.disabled=false)}
    };
  }
  function setup(){
    if(!allowed)return;
    const anchor=page?$('#gw-toggle'):$('#about');
    if(!anchor)return;
    anchor.before(button);
    button.hidden=false;
    button.onclick=()=>{screen(false);dialog.showModal()};
    $('#gs-close').onclick=()=>dialog.close();
    dialog.onclose=()=>{$('#gs-secret').value='';$('#gs-code').value=''};
    $('#gs-create').onclick=action(()=>connect(true));
    $('#gs-join').onclick=action(()=>connect(false));
    $('#gs-code').onkeydown=e=>{if(e.key==='Enter')$('#gs-join').click()};
    $('#gs-now').onclick=action(async()=>{await sync();if(!lastError)$('#gs-msg').textContent='已检查云端更新。'});
    $('#gs-unlink').onclick=action(disconnect);
    $('#gs-show').onclick=()=>{
      const input=$('#gs-secret');
      input.type=input.type==='password'?'text':'password';
      $('#gs-show').textContent=input.type==='password'?'显示':'隐藏';
    };
    $('#gs-copy').onclick=async()=>{
      try{
        await navigator.clipboard.writeText(user.code);
        $('#gs-msg').textContent='同步码已复制，请保存在安全的地方。';
      }catch{
        $('#gs-secret').type='text';$('#gs-secret').select();$('#gs-show').textContent='隐藏';
        $('#gs-msg').textContent='已选中同步码，请手动复制。';
      }
    };
    status();
    addEventListener('online',sync);
    addEventListener('focus',()=>{if(user)schedule(180)});
    setInterval(()=>{if(user&&!document.hidden&&!running)sync()},30000);
  }

  // A position is a block and the offset inside it. The page ratio is a fallback
  // for changed editions, with explicit section and annotation links taking priority.
  function track(){
    const main=$('main')||$('article');
    if(!page||!main)return ()=>{};
    const legacy=main.querySelector('#resume');
    if(legacy)legacy.hidden=true;
    const blocks=[...main.querySelectorAll('h2,h3,h4,p,figure,li,summary,.ledger')]
      .filter(el=>!el.closest('details')||el.tagName==='SUMMARY');
    const top=()=>($('.toolbar')?.offsetHeight||55)+30;
    const max=()=>Math.max(1,document.documentElement.scrollHeight-innerHeight);
    const signature=el=>(el.id||el.textContent.trim()).slice(0,36);
    let interacted=false, moved=false, savedAt=0, wait, autoY=null;
    function restore(){
      if(interacted||(location.hash&&location.hash!=='#gw-resume'))return;
      const pos=positions()[page];
      if(!pos||savedAt===pos.updated)return;
      const node=pos.anchor?document.getElementById(pos.anchor):blocks[pos.block];
      let y=pos.ratio*max();
      if(pos.anchor&&node&&main.contains(node)){
        y=scrollY+node.getBoundingClientRect().top-top();
      }else if(node&&signature(node)===pos.start&&pos.ratio<.999&&pos.ratio>.001){
        const rect=node.getBoundingClientRect();
        y=scrollY+rect.top+rect.height*pos.offset-top();
      }
      if(Number.isFinite(y)){
        scrollTo({top:Math.min(max(),Math.max(0,y)),behavior:'instant'});
        autoY=scrollY;savedAt=pos.updated;
      }
    }
    function store(){
      clearTimeout(wait);
      if(!moved)return;
      moved=false;
      const target=top(), ratio=Math.min(1,Math.max(0,scrollY/max()));
      let lo=0,hi=blocks.length;
      while(lo<hi){
        const m=(hi+lo)>>1;
        if(blocks[m].getBoundingClientRect().bottom<=target)lo=m+1;else hi=m;
      }
      const node=blocks[lo],rect=node?.getBoundingClientRect();
      try{
        const s=state('progress');
        s.items[page]={ratio,block:lo,offset:rect?(target-rect.top)/Math.max(rect.height,1):0,
          start:node?signature(node):'',chapter:$('#current')?.textContent.trim().slice(0,90)||'',updated:Date.now()};
        s.dirty=true;save('progress',s);schedule(350);
      }catch(e){lastError=explain(e);status()}
    }
    addEventListener('gewu-connected',()=>requestAnimationFrame(restore));
    addEventListener('scroll',()=>{
      if(scrollY===autoY||document.hidden)return;
      autoY=null;interacted=true;
      moved=true;
      clearTimeout(wait);wait=setTimeout(store,420);
    },{passive:true});
    addEventListener('hashchange',()=>{interacted=true});
    const flush=()=>{store();if(user&&kinds.some(k=>state(k).dirty))sync()};
    addEventListener('pagehide',flush);
    document.addEventListener('visibilitychange',()=>{if(document.hidden)flush()});
    return restore;
  }
  addEventListener('storage',e=>{
    if(e.key===accountKey||e.key===null){if(readAccount()!==account)location.reload();return}
    for(const kind of kinds)if(e.key===key(kind)){changed(kind);status()}
  });
  addEventListener('pageshow',e=>{
    if(!e.persisted)return;
    if(readAccount()!==account){location.reload();return}
    changed('progress');changed('notes');sync();
  });
  document.addEventListener('DOMContentLoaded',()=>{
    setup();
    const restore=track();
    const first=sync();
    if(page){
      const ready=document.fonts.ready;
      Promise.all([ready,Promise.race([first,new Promise(r=>setTimeout(r,1800))])]).then(()=>requestAnimationFrame(restore));
      first.then(()=>ready.then(restore));
      addEventListener('load',()=>requestAnimationFrame(restore));
    }
  });
})();
