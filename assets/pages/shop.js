DB.ready.then(()=>{
let submitting=false,requestId=null;const newKey=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
hub('index');
const catalogOnly=document.body.hasAttribute('data-catalog-only');
$('#shop-brand').innerHTML=brand();
let cat='Todas',q='',cart=catalogOnly?{}:JSON.parse(sessionStorage.getItem('horno-web-cart')||'{}');
function R(){const d=DB.get(),s=d.site,fa=document.activeElement,fk=fa&&fa!==document.body&&$('#menu').contains(fa)?focusKey(fa):null;if(!catalogOnly){
 sessionStorage.setItem('horno-web-cart',JSON.stringify(cart));
 $('#promo').textContent=s.promo;$('#h1').textContent=s.hero;$('#sub').textContent=s.sub;$('#addr').textContent=s.addr;$('#hrs').textContent=`Todos los días · ${s.open}:00 a ${s.close}:00 h`;$('#tel').textContent=s.phone;$('#tel').href='tel:+52'+s.phone.replace(/\D/g,'');$('#ig').textContent=s.ig;$('#ig').href='https://instagram.com/'+s.ig.replace(/^@/,'');
 $('#wa').href='https://wa.me/52'+s.wa;$('#maps').href='https://www.google.com/maps/search/?api=1&query='+encodeURIComponent(s.addr);
 }
 $('#cats').innerHTML=['Todas',...CATS].map(c=>`<button class="chip ${c===cat?'on':''}" data-c="${c}" aria-pressed="${c===cat}">${c}</button>`).join('');
 const ps=d.products.filter(p=>(cat==='Todas'||p.c===cat)&&p.n.toLowerCase().includes(q));
 $('#grid').innerHTML=ps.map(p=>`<article class="card"><button class="pic" data-v="${p.id}" aria-label="Ver detalle de ${esc(p.n)}">${photo(p)}</button><div class="pad"><small>${p.c}${p.l?` · pedir con ${p.l} h`:''}</small><h3>${esc(p.n)}</h3><div class="row"><b>${$m(p.p)}</b>${catalogOnly?`<button class="btn ghost sm" data-v="${p.id}">Ver detalle</button>`:`<button class="btn sm" data-a="${p.id}" ${p.s<1?'disabled':''}>${p.s<1?'Agotado':'Agregar'}</button>`}</div></div></article>`).join('')||'<p class="muted">No encontramos ese producto.</p>';
 if(!catalogOnly)$('#cn').textContent=Object.values(cart).reduce((a,b)=>a+b,0);if(fk)$('#menu').querySelector(fk)?.focus({preventScroll:true})}
function slots(){const s=DB.get(),lead=Math.max(0,...Object.keys(cart).map(i=>s.products.find(p=>p.id===i).l)),min=Date.now()+Math.max(lead*36e5,45*6e4),out=[];
 for(let day=0;day<4&&out.length<16;day++)for(let m=s.site.open*60;m<s.site.close*60;m+=30){const t=new Date();t.setHours(0,m,0,0);t.setDate(t.getDate()+day);if(t.getTime()>min)out.push({value:t.getTime(),label:`${['Hoy','Mañana','En 2 días','En 3 días'][day]} ${String(t.getHours()).padStart(2,'0')}:${String(t.getMinutes()).padStart(2,'0')}`})}return out}
let slotSig='';
function lines(){const d=DB.get(),ids=Object.keys(cart),f=$('#f'),la=document.activeElement,lk=la&&la!==$('#cart')&&$('#cart').contains(la)?focusKey(la):null;
 $('#lines').innerHTML=ids.length?ids.map(i=>{const p=d.products.find(x=>x.id===i);return`<div class="row"><span>${esc(p.n)}<br><small>${$m(p.p)}</small></span><span class="qty"><button type="button" class="btn ghost sm" data-l="${i}" data-d="-1" aria-label="Quitar uno">−</button><b>${cart[i]}</b><button type="button" class="btn ghost sm" data-l="${i}" data-d="1" aria-label="Agregar uno">+</button></span></div>`}).join(''):'<p class="muted">Tu bolsa está vacía.</p>';
 const sub=cartSubtotal(cart,d.products),dl=f.ty.value==='delivery',fee=dl&&sub<d.site.freeFrom?d.site.fee:0;
 $('#tot').innerHTML=`Subtotal ${$m(sub)}<br>Envío ${dl?(fee?$m(fee):'Gratis'):'—'}<br><b>Total ${$m(sub+fee)}</b>`;
 $('#adr').hidden=!dl;f.adr.required=dl;f.adr.minLength=dl?8:0;const cur=f.sl.value,opts=slots().map(s=>`<option value="${s.value}">${s.label}</option>`).join('');
 // No se reconstruye la lista de horarios mientras el cliente la está usando.
 if(slotSig!==opts&&document.activeElement!==f.sl){slotSig=opts;f.sl.innerHTML=opts;if([...f.sl.options].some(o=>o.value===cur))f.sl.value=cur}
 $('#go').disabled=!ids.length;if(lk)$('#cart').querySelector(lk)?.focus({preventScroll:true})}
function add(id,n){const p=DB.get().products.find(x=>x.id===id),c=(cart[id]||0)+n;if(c>p.s){toast('Solo quedan '+p.s+' piezas');return}if(c<=0)delete cart[id];else cart[id]=c;R();lines();if($('#pd').open)$('#pd').close();toast(n>0?p.n+' agregado':'Actualizado')}
function view(id){const p=DB.get().products.find(x=>x.id===id);$('#pd').innerHTML=`<div class="pic" style="height:120px;display:grid;place-items:center;border-radius:14px">${photo(p)}</div><h2>${esc(p.n)}</h2><p>${esc(p.d)}</p><p><small><b>Ingredientes:</b> ${esc(p.i)}<br><b>Alérgenos:</b> ${esc(p.a)}<br><b>Peso/tamaño:</b> ${esc(p.w)}<br><b>Anticipación:</b> ${p.l?p.l+' horas':'Sin anticipación (del día)'}</small></p><div class="row"><b>${$m(p.p)}</b><span><button class="btn ghost" data-close>Cerrar</button> ${catalogOnly?'':`<button class="btn" data-a="${p.id}" ${p.s<1?'disabled':''}>Agregar</button>`}</span></div>`;$('#pd').showModal()}
document.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;const D=b.dataset;if(D.c){cat=D.c;R()}if(D.a)add(D.a,1);if(D.v)view(D.v);if(D.l)add(D.l,+D.d)});
$('#q').oninput=e=>{q=e.target.value.toLowerCase();R()};
if(catalogOnly){R();return}
$('#cb').onclick=()=>{lines();$('#cart').showModal()};$('#trk').onclick=openTrack;$('#ritual-track').onclick=openTrack;$('#f').onchange=()=>{lines();$('#transfer-help').hidden=$('#f').py.value!=='transfer'};
$('#f').onsubmit=async e=>{e.preventDefault();if(submitting)return;submitting=true;requestId??=newKey();const f=e.target;try{$('#go').disabled=true;if(f.tel.value.replace(/\D/g,'').length<10)throw Error('Escribe un teléfono de 10 dígitos.');
 const transfer=f.py.value==='transfer';
 const id=await place({requestId,cart:{...cart},type:f.ty.value,name:f.nom.value.trim(),phone:f.tel.value,addr:f.adr.value,slot:f.sl.selectedOptions[0]?.textContent,scheduledAt:+f.sl.value,note:f.nt.value,pay:f.py.value});cart={};requestId=null;f.reset();$('#transfer-help').hidden=true;$('#cart').close();R();lines();mem.set('horno-last-folio',id);$('#okm').innerHTML=`Tu folio es <b>${esc(id)}</b>. Úsalo en “Seguir pedido”.${transfer?' Solicita los datos bancarios por WhatsApp. Tu pago queda pendiente hasta que el personal verifique el abono.':''}<br><a class="btn ghost sm" href="https://wa.me/52${esc(DB.get().site.wa)}?text=${encodeURIComponent(transfer?'Hola, quiero pagar por transferencia. Mi folio es '+id:'Hola, mi folio es '+id)}" target="_blank" rel="noopener">${transfer?'Solicitar datos por WhatsApp':'Avisar por WhatsApp'}</a>`;$('#ok').showModal()}catch(x){toast(x.message)}finally{submitting=false;$('#go').disabled=!Object.keys(cart).length}};
const mem={get:k=>{try{return localStorage.getItem(k)||''}catch{return ''}},set:(k,v)=>{try{localStorage.setItem(k,v)}catch{}}};
function timeline(o){if(o.status==='cancel')return `<b>${esc(o.id)}</b> · <span class="tag cancel">${ST.cancel}</span>`;
 const steps=o.type==='delivery'?['new','prep','ready','route','done']:['new','prep','ready','done'],at=steps.indexOf(o.status);
 return `<b>${esc(o.id)}</b> · ${o.type==='delivery'?'A domicilio':'Recoger en tienda'} · ${esc(o.slot)} · ${$m(o.total)}<ol class="timeline" aria-label="Avance del pedido">${steps.map((k,i)=>`<li class="${i<at?'done':i===at?'current':''}" ${i===at?'aria-current="step"':''}>${ST[k]}</li>`).join('')}</ol>`}
async function track(){try{const o=await request('track',{id:$('#fo').value,phone:$('#track-phone').value});mem.set('horno-last-folio',o.id);$('#tr').innerHTML=timeline(o)}catch(e){$('#tr').textContent=e.message}}
function openTrack(){if(!$('#fo').value)$('#fo').value=mem.get('horno-last-folio');$('#tk').showModal()}
$('#tf').onsubmit=e=>{e.preventDefault();track()};
// Mientras el diálogo está abierto se consulta cada 30 s (el servidor limita los intentos por folio).
setInterval(()=>{if($('#tk').open&&!document.hidden&&$('#fo').value&&$('#track-phone').value)track()},30000);
DB.on(()=>{R();lines()});R();lines();

});
