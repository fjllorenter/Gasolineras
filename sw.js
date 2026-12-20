/* Service worker de TusRepostajes: abre la app al instante y sin conexión, y comprueba
   los avisos de precio de vez en cuando con la app cerrada (sincronización periódica). */
const V='gasolineras-v3-8-2';
const SHELL=['./','index.html','manifest.webmanifest','icons/icon-192.png','icons/icon-512.png','icons/apple-touch-icon.png','icons/icon.svg',
  'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js','https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css'];
const API='https://energia.serviciosmin.gob.es/ServiciosRestCarburantes/PreciosCarburantes/';
self.addEventListener('install',e=>{e.waitUntil(caches.open(V).then(c=>Promise.all(SHELL.map(u=>c.add(u).catch(()=>{})))).then(()=>self.skipWaiting()))});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==V).map(k=>caches.delete(k)))).then(()=>self.clients.claim()))});
self.addEventListener('fetch',e=>{
  const req=e.request;if(req.method!=='GET')return;
  const u=new URL(req.url);
  if(u.origin===location.origin&&u.pathname.includes('/ev/t/'))return; /* teselas de puntos de carga: las guarda la app */
  if(u.origin===location.origin&&(u.pathname.endsWith('events.json')||u.pathname.endsWith('/ev/meta.json')||u.pathname.endsWith('/ev/hist.json'))){e.respondWith(fetch(req).then(r=>{const cp=r.clone();caches.open(V).then(c=>c.put(req,cp));return r}).catch(()=>caches.match(req)));return}
  if(req.mode==='navigate'||(u.origin===location.origin&&/\/(index\.html)?$/.test(u.pathname))){
    e.respondWith(fetch(req).then(r=>{const cp=r.clone();caches.open(V).then(c=>c.put('index.html',cp));return r}).catch(()=>caches.match('index.html').then(r=>r||caches.match('./'))));
    return;
  }
  if(u.origin===location.origin||u.hostname==='cdnjs.cloudflare.com'||u.hostname==='fonts.googleapis.com'||u.hostname==='fonts.gstatic.com'){
    e.respondWith(caches.open(V).then(async c=>{const hit=await c.match(req);const net=fetch(req).then(r=>{if(r.ok||r.type==='opaque')c.put(req,r.clone());return r}).catch(()=>hit);return hit||net}));
  }
});

/* ---------- avisos con la app cerrada ---------- */
function db(){return new Promise((res,rej)=>{const r=indexedDB.open('gasolineras',1);r.onupgradeneeded=()=>r.result.createObjectStore('kv');r.onsuccess=()=>res(r.result);r.onerror=()=>rej(r.error)})}
async function kv(mode,fn){const d=await db();return new Promise(res=>{const t=d.transaction('kv',mode);const q=fn(t.objectStore('kv'));t.oncomplete=()=>res(q&&q.result);t.onerror=t.onabort=()=>res(undefined)})}
const get=k=>kv('readonly',s=>s.get(k)),put=(k,v)=>kv('readwrite',s=>s.put(v,k));
const PKEY={4:'Gasoleo A',1:'Gasolina 95 E5',3:'Gasolina 98 E5',5:'Gasoleo Premium',20:'Gasolina 95 E5 Premium',17:'Gases licuados del petróleo',27:'Diésel Renovable',26:'Adblue',6:'Gasoleo B',23:'Gasolina 95 E10',21:'Gasolina 98 E10',28:'Gasolina Renovable',18:'Gas Natural Comprimido',19:'Gas Natural Licuado',31:'Biogas Natural Comprimido',32:'Biogas Natural Licuado',8:'Biodiesel',16:'Bioetanol',22:'Hidrogeno'};
const num=s=>{const v=parseFloat(String(s||'').replace(',','.'));return isFinite(v)&&v>0?v:null};
const dmy=d=>`${String(d.getDate()).padStart(2,'0')}-${String(d.getMonth()+1).padStart(2,'0')}-${d.getFullYear()}`;
const eur=v=>v.toLocaleString('es-ES',{minimumFractionDigits:3,maximumFractionDigits:3})+' €';
/* bajadas en los puntos de carga favoritos (los datos se actualizan una vez al día) */
async function evCheck(){
  const bg=await get('vbg');if(!bg||!bg.on||!bg.favs||!bg.favs.length)return;
  const base=new URL('./',self.registration.scope);
  const m=await (await fetch(new URL('ev/meta.json',base),{cache:'no-cache'})).json();if(!m||m.generated===bg.gen)return;
  const tiles={},msgs=[],b=bg.base||{};
  for(const f of bg.favs){if(!(f.t in tiles)){try{tiles[f.t]=await (await fetch(new URL(`ev/t/${f.t}.json?g=${encodeURIComponent(m.generated)}`,base))).json()}catch(e){tiles[f.t]=[]}}
    const s=tiles[f.t].find(x=>x.i===f.i);if(!s||!s.pr)continue;const now={};for(const k of ['ac','dc'])if(s.pr[k]&&s.pr[k].e)now[k]=s.pr[k].e;
    const old=b[f.id]||{};const lk=Object.keys(now).sort((x,y)=>now[x]-now[y])[0];const fm=v=>v.toLocaleString('es-ES',{minimumFractionDigits:2,maximumFractionDigits:2});
    if(f.al&&lk&&now[lk]<=f.al&&!(old[lk]&&old[lk]<=f.al))msgs.push(`${f.n}: ${fm(now[lk])} €/kWh, por debajo de tu aviso (${fm(f.al)})`);
    else for(const k of Object.keys(now))if(old[k]&&old[k]-now[k]>=0.02)msgs.push(`${f.n}: ${now[k].toLocaleString('es-ES',{minimumFractionDigits:2,maximumFractionDigits:2})} €/kWh (antes ${old[k].toLocaleString('es-ES',{minimumFractionDigits:2,maximumFractionDigits:2})})`);
    b[f.id]=now}
  await put('vbg',Object.assign(bg,{base:b,gen:m.generated}));
  if(msgs.length)await self.registration.showNotification('TusRepostajes: baja la recarga',{body:msgs.join('\n'),icon:'icons/icon-192.png',badge:'icons/icon-192.png',tag:'recarga',data:{url:'./#vfav'}});
}
async function check(){
  await evCheck().catch(()=>{});
  const bg=await get('bg');if(!bg||(!bg.alerts&&!bg.good))return;
  const f=bg.fuel,pids=[...new Set([...bg.favs.map(x=>x.pid),bg.good?bg.home:null].filter(Boolean))];
  const sent=(await get('bgSent'))||{};const today=dmy(new Date());const msgs=[];
  for(const pid of pids){
    let list=[];const pr=e=>num(e.PrecioProducto)??num(e['Precio '+PKEY[f]]);
    for(const u of [API+`EstacionesTerrestres/FiltroProvinciaProducto/${pid}/${f}`,API+`EstacionesTerrestres/FiltroProvincia/${pid}`,`https://raw.githubusercontent.com/fjllorenter/Gasolineras/datos/gas/p/${pid}.json`]){try{const r=await fetch(u,{headers:{Accept:'application/json'}});if(!r.ok)continue;list=((await r.json()).ListaEESSPrecio||[]).filter(e=>pr(e));if(list.length)break}catch(e){}}
    if(!list.length)continue;
    const by=new Map(list.map(e=>[e.IDEESS,pr(e)]));
    if(bg.alerts)for(const x of bg.favs.filter(z=>z.pid===pid)){
      const p=by.get(x.id);if(p==null)continue;const pe=p-((bg.disc||{})[x.key]||0)/100;
      let why=null;
      if(x.alert!=null&&pe<=x.alert)why=`por debajo de tu aviso (${eur(x.alert)})`;
      if(!why&&x.drop){let s=0,n=0;for(let i=1;i<=7;i++){const d=new Date();d.setDate(d.getDate()-i);const a=await get(`h|${f}|${pid}|${dmy(d)}`);const h=a&&a.find(y=>y[2]===x.id);if(h){s+=h[1];n++}}if(n>=3&&s/n-p>=x.drop/100)why=`${((s/n-p)*100).toFixed(1).replace('.',',')} cts por debajo de su media`}
      const key=x.id+'|'+f+'|'+pe.toFixed(3);
      if(why&&!sent[key]){msgs.push(`${x.brand} (${x.town}): ${eur(pe)}, ${why}`);sent[key]=today}
    }
    if(bg.good&&pid===bg.home){
      const ps=list.map(pr).filter(Boolean);const avg=ps.reduce((a,b)=>a+b,0)/ps.length;
      let s=0,n=0;for(let i=1;i<=14;i++){const d=new Date();d.setDate(d.getDate()-i);const a=await get(`h|${f}|${pid}|${dmy(d)}`);if(a&&a.length){s+=a.reduce((q,y)=>q+y[1],0)/a.length;n++}}
      if(n>=5&&avg<=s/n*0.99&&!sent['good|'+today]){msgs.push(`Buen momento para repostar: la media de hoy está ${((s/n-avg)*100).toFixed(1).replace('.',',')} cts por debajo de lo normal`);sent['good|'+today]=today}
    }
  }
  for(const k of Object.keys(sent))if(sent[k]!==today&&Object.keys(sent).length>200)delete sent[k];
  await put('bgSent',sent);
  if(msgs.length)await self.registration.showNotification('TusRepostajes: bajada de precio',{body:msgs.join('\n'),icon:'icons/icon-192.png',badge:'icons/icon-192.png',tag:'precio',data:{url:'./#favoritas'}});
}
self.addEventListener('periodicsync',e=>{if(e.tag==='precios')e.waitUntil(check().catch(()=>{}))});
self.addEventListener('notificationclick',e=>{e.notification.close();const url=(e.notification.data&&e.notification.data.url)||'./';
  e.waitUntil(self.clients.matchAll({type:'window',includeUncontrolled:true}).then(cs=>{for(const c of cs){if('focus' in c){c.navigate&&c.navigate(url);return c.focus()}}return self.clients.openWindow(url)}))});
