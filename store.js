// Cliente compartido de la API. El servidor conserva pedidos e inventario en SQLite.
const $=(s,r=document)=>r.querySelector(s),$$=(s,r=document)=>[...r.querySelectorAll(s)];
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const $m=n=>'$'+Number(n).toLocaleString('es-MX',{minimumFractionDigits:2,maximumFractionDigits:2});
// Estimación visual en centavos enteros; el servidor sigue siendo la autoridad.
const SHOP_TZ='America/Chihuahua';   // zona con la que el servidor valida los horarios (core.TZ_NAME)
const shopClock=new Intl.DateTimeFormat('en-US',{timeZone:SHOP_TZ,hourCycle:'h23',year:'numeric',month:'numeric',day:'numeric',hour:'numeric',minute:'numeric'});
function shopWall(ms){const w={};for(const p of shopClock.formatToParts(ms))w[p.type]=+p.value;return w}
// Instante en que el reloj de la tienda marca esa fecha y hora; no depende de la zona del navegador.
function shopInstant(y,mo,d,h,mi){const want=Date.UTC(y,mo-1,d,h,mi);let at=want;for(let i=0;i<2;i++){const w=shopWall(at);at+=want-Date.UTC(w.year,w.month-1,w.day,w.hour,w.minute)}return at}
function shopSlots(now,min,open,close){const t=shopWall(now),out=[];
 for(let day=0;day<4&&out.length<16;day++){const d=new Date(Date.UTC(t.year,t.month-1,t.day+day));
  for(let m=open*60;m<close*60;m+=30){const h=Math.floor(m/60),mi=m%60,value=shopInstant(d.getUTCFullYear(),d.getUTCMonth()+1,d.getUTCDate(),h,mi);
   if(value>min)out.push({value,label:`${['Hoy','Mañana','En 2 días','En 3 días'][day]} ${String(h).padStart(2,'0')}:${String(mi).padStart(2,'0')}`})}}return out}
function cartSubtotal(cart,products){return Object.entries(cart).reduce((cents,[id,qty])=>cents+Math.round(products.find(p=>p.id===id).p*100)*qty,0)/100}
const ST={new:'Recibido',prep:'En preparación',ready:'Listo',route:'En camino',done:'Entregado',cancel:'Cancelado'};
const CATS=['Bollería','Pan dulce','Pan de mesa','Pasteles','Bebidas','Paquetes'];
let state=null, listeners=[], refreshPending=null, lastSync=null;
class ApiError extends Error{
 constructor(kind,message,status=0){super(message);this.name='ApiError';this.kind=kind;this.status=status}
}
function connection(online){
 const changed=document.body.classList.contains('offline')===online;
 document.body.classList.toggle('offline',!online);
 const c=$('#connection');if(c)c.textContent=online?'Servidor conectado':'Sin conexión · Reintentando';
 if(changed)window.dispatchEvent(new CustomEvent('horno:connection',{detail:{online,lastSync}}));
}
async function request(path,body){
 const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),10000);
 try{
  const response=await fetch('/api/'+path,{method:body?'POST':'GET',headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):undefined,signal:controller.signal});
  if(response.status===401)throw new ApiError('auth','Tu sesión venció. Inicia sesión de nuevo.',401);
  if(response.status>=500)throw new ApiError('server','El servidor no pudo completar la operación. Revisa el estado antes de reintentar.',response.status);
  let data;try{data=await response.json()}catch(e){if(controller.signal.aborted)throw e;throw new ApiError('response','La respuesta del servidor no es válida. Revisa el estado antes de reintentar.',response.status)}
  if(!response.ok)throw new ApiError('validation',data.error||'No se pudo completar la operación.',response.status);
  return data;
 }catch(e){
  if(e instanceof ApiError)throw e;
  connection(false);
  if(controller.signal.aborted)throw new ApiError('timeout','El servidor tardó demasiado. Revisa el estado antes de reintentar.');
  throw new ApiError('network','No hay conexión con el servidor. Conserva esta pantalla y espera a reconectar.');
 }finally{clearTimeout(timer)}
}
const DB={
 get(){return state},
 lastSync(){return lastSync},
 async refresh(notify=false){
  if(!refreshPending)refreshPending=(async()=>{
   let next=await request('state'+(state?'?since='+state.rev:''));
   // El servidor responde mínimo si nada cambió; si cambió la sesión, se pide el estado completo.
   if(next.unchanged){if(next.role===state.role){lastSync=Date.now();connection(true);return false}next=await request('state')}
   if(state?.role&&!next.role&&location.pathname!=='/index.html'&&location.pathname!=='/')location.reload();
   const changed=!state||next.rev!==state.rev||next.role!==state.role;state=next;lastSync=Date.now();connection(true);return changed;
  })().finally(()=>{refreshPending=null});
  try{const changed=await refreshPending;if(notify&&changed)listeners.forEach(cb=>cb());return state}
  catch(e){connection(false);throw e}
 },
 on(cb){listeners.push(cb)},
 async action(action,values={}){
  values={...values};if(values.id){const o=state.orders.find(o=>o.id===values.id);if(o)values.expectedStatus=o.status}
  let result;try{result=await request('action',{action,...values})}catch(e){try{await DB.refresh(true)}catch{}throw e}
  // Un GET que falla no puede convertir un POST confirmado en una venta fallida.
  // Esperar un refresco previo y pedir uno nuevo evita leer datos anteriores al POST.
  if(refreshPending)try{await refreshPending}catch{}
  try{await DB.refresh()}catch{toast('Operación confirmada. Los datos se actualizarán al recuperar la conexión.')}
  listeners.forEach(cb=>cb());return result;
 }
};
// Identificador de solicitud: getRandomValues existe también sin HTTPS (randomUUID no).
const newId=()=>[...crypto.getRandomValues(new Uint8Array(16))].map(b=>b.toString(16).padStart(2,'0')).join('');
async function place(order){order.expectedPrices=Object.fromEntries(Object.keys(order.cart).map(id=>[id,state.products.find(p=>p.id===id).p]));return (await DB.action('place',{order})).id}
const brand=()=>`<a class="brand" href="index.html"><span class="brand-mark"><img src="assets/logo.jpeg" alt=""></span><span>EL HORNO<small>PANADERÍA ARTESANAL</small></span></a>`;
const photo = product => /^p(?:[0-9]|1[0-5])$/.test(product.id)
 ? `<img class="photo photo-product" src="assets/productos/${product.id}.webp" alt="" width="380" height="506" loading="lazy">`
 : `<span class="product-fallback" data-cat="${esc(product.c)}" data-emoji="${esc(product.e || '🍞')}" aria-hidden="true"></span>`;
// Un encabezado de trabajo compartido. La tienda conserva su propia navegación.
const STAFF_MODULES={
 'admin.html':{role:'admin',profile:'admin',label:'Administración'},
 'pos.html':{role:'caja',profile:'caja',label:'Caja'},
 'repartidor.html':{role:'repartidor',profile:'repartidor1',label:'Reparto'},
 'checador.html':{role:'*',profile:'individual',label:'Checador'},// cualquier cuenta individual
};
const staffCanOpen=(role,page)=>Boolean(role&&Object.hasOwn(STAFF_MODULES,page)&&(role==='admin'||STAFF_MODULES[page].role==='*'||STAFF_MODULES[page].role===role));
const staffHome=role=>Object.keys(STAFF_MODULES).find(page=>STAFF_MODULES[page].role===role);
async function signOut(){
 try{await request('logout',{});location.replace('personal.html')}
 catch(error){toast(error.message)}
}
function hub(active){
 document.body.dataset.page=active;
 if(active==='index'){
  document.body.insertAdjacentHTML('beforeend','<p class="sr-only" id="connection" role="status"></p>');
  return;
 }
 const role=state.role;
 const links=Object.entries(STAFF_MODULES).filter(([page])=>staffCanOpen(role,page))
  .map(([page,module])=>`<a href="${page}" ${page===active+'.html'?'aria-current="page"':''}>${module.label}</a>`).join('');
 document.body.insertAdjacentHTML('afterbegin',`<header class="staff-bar">
  <a class="staff-home" href="personal.html">El Horno</a>
  <nav aria-label="Módulos del personal">${links}</nav>
  <span id="connection" class="staff-connection" role="status">Servidor conectado</span>
  <button type="button" class="staff-logout">Cerrar sesión</button>
 </header>`);
 $('.staff-logout').onclick=signOut;
}
// La región viva existe vacía desde el inicio: los lectores de pantalla anuncian el cambio de texto.
function toastRegion(){let t=$('#toast');if(!t){t=document.createElement('div');t.id='toast';t.setAttribute('role','status');t.setAttribute('aria-live','polite');document.body.append(t)}return t}
function toast(m){const t=toastRegion();t.textContent=m;t.className='show';clearTimeout(t._t);t._t=setTimeout(()=>{t.className=''},4200)}
toastRegion();
// Validación en línea: al salir del campo (nunca mientras se escribe); se borra al enfocar o escribir.
// Los envíos siguen disponibles: si falta algo, se marcan los campos y el foco va al primero.
const fieldMsg=f=>{const v=f.validity;return v.valueMissing?'Completa este campo.':f.dataset.digits&&f.value&&f.value.replace(/\D/g,'').length!==+f.dataset.digits?`Escribe ${f.dataset.digits} dígitos.`:v.tooShort?`Usa al menos ${f.minLength} caracteres.`:v.valid?'':'Revisa este dato.'};
function fieldError(f){const box=f.closest('label')||f;let e=box.nextElementSibling;if(!e?.classList.contains('field-error')){e=document.createElement('small');e.className='field-error';e.id=(f.id||f.name||'campo')+'-error';box.after(e)}return e}
function markField(f,msg){const e=fieldError(f);e.textContent=msg;if(msg){f.setAttribute('aria-invalid','true');f.setAttribute('aria-describedby',e.id)}else{f.removeAttribute('aria-invalid');f.removeAttribute('aria-describedby')}}
const checkable=f=>f.willValidate&&!f.closest('[data-own-errors]')&&f.matches('input:not([type=radio]):not([type=checkbox]):not([type=hidden]),select,textarea');
document.addEventListener('focusout',e=>{if(checkable(e.target)&&e.target.form)markField(e.target,fieldMsg(e.target))});
for(const type of['focusin','input'])document.addEventListener(type,e=>{if(e.target.getAttribute?.('aria-invalid')==='true'&&!e.target.closest?.('[data-own-errors]'))markField(e.target,'')});
document.addEventListener('invalid',e=>{const f=e.target;if(!checkable(f))return;e.preventDefault();const form=f.form;if(form&&!form._focused){form._focused=true;f.focus();setTimeout(()=>{form._focused=false})}markField(f,fieldMsg(f)||'Revisa este dato.')},true);
// Repinta conservando el foco: se vuelve a enfocar el mismo control (por id o data-*).
function focusKey(el){if(el.id)return'#'+CSS.escape(el.id);const e=Object.entries(el.dataset);return e.length?e.map(([k,v])=>`[data-${k.replace(/[A-Z]/g,c=>'-'+c.toLowerCase())}="${CSS.escape(v)}"]`).join(''):el.name?`[name="${CSS.escape(el.name)}"]`:null}
function rerender(root,paint){const a=document.activeElement,key=a&&root.contains(a)&&a!==root?focusKey(a):null;paint();if(key)root.querySelector(key)?.focus({preventScroll:true})}
// Confirmación propia (sustituye confirm()). Devuelve el motivo escrito ('' si no se pidió) o null si se cancela.
function ask({title,text,confirm='Confirmar',reason=''}){return new Promise(resolve=>{
 const d=document.createElement('dialog');d.className='ask';d.setAttribute('aria-labelledby','ask-title');
 d.innerHTML=`<form method="dialog"><h2 id="ask-title">${esc(title)}</h2><p>${esc(text)}</p>${reason?`<label>${esc(reason)}<textarea name="reason" required maxlength="200" rows="2"></textarea></label>`:''}<div class="row"><button type="button" class="btn ghost" data-no>Volver</button><button class="btn" value="yes">${esc(confirm)}</button></div></form>`;
 document.body.append(d);let motive='';
 d.querySelector('form').addEventListener('submit',()=>{motive=d.querySelector('textarea')?.value.trim()??''});
 d.querySelector('[data-no]').onclick=()=>d.close();
 d.addEventListener('close',()=>{const yes=d.returnValue==='yes';d.remove();resolve(yes?motive:null)});d.showModal()})}
function staffLogin(requested){
 const dialog=document.createElement('dialog');
 dialog.className='login';
 dialog.setAttribute('aria-labelledby','staff-login-title');
 dialog.innerHTML=`<h2 id="staff-login-title">Acceso del personal</h2>
 <form><label>Perfil<select name="role" autocomplete="username"><option value="individual">Cuenta individual</option><option value="admin">Administración</option><option value="caja">Caja</option><option value="repartidor1">Repartidor 1</option><option value="repartidor2">Repartidor 2</option><option value="repartidor3">Repartidor 3</option><option value="repartidor4">Repartidor 4</option><option value="repartidor5">Repartidor 5</option></select></label>
 <label id="staff-username" hidden>Usuario<input name="username" disabled required autocomplete="username" maxlength="32"></label>
 <label>Clave de acceso<input name="password" type="password" required autocomplete="current-password"></label>
 <p class="login-error" role="alert"></p><button class="btn big">Iniciar sesión</button></form>
 <a class="back-link" href="index.html">Volver a la tienda</a>`;
 document.body.append(dialog);
 const profile=dialog.querySelector('select'),username=dialog.querySelector('[name="username"]');
 const showUsername=()=>{username.disabled=profile.value!=='individual';username.parentElement.hidden=username.disabled};
 profile.value=STAFF_MODULES[requested]?.profile||'individual';
 profile.onchange=showUsername;
 showUsername();
 dialog.addEventListener('cancel',event=>event.preventDefault());
 dialog.showModal();
 dialog.querySelector('form').onsubmit=async event=>{
  event.preventDefault();
  const form=event.target,button=form.querySelector('button'),error=dialog.querySelector('.login-error');
  button.disabled=true;
  error.textContent='';
  try{
   const result=await request('login',{role:form.role.value==='individual'?username.value:form.role.value,password:form.password.value});
   location.replace(staffCanOpen(result.role,requested)?requested:staffHome(result.role));
  }catch(err){error.textContent=err.message;button.disabled=false}
 };
}
DB.ready=(async()=>{
 try{
  await DB.refresh();
  const page=location.pathname.split('/').pop();
  if(page==='personal.html'){
   const requested=new URLSearchParams(location.search).get('modulo');
   if(state.role)location.replace(staffCanOpen(state.role,requested)?requested:staffHome(state.role));
   else staffLogin(requested);
   return;
  }
  if(STAFF_MODULES[page]&&!staffCanOpen(state.role,page)){
   location.replace('personal.html?modulo='+encodeURIComponent(page));
   return;
  }
 // Personal: cada 2 s. Público: cada 15 s. Con la pestaña oculta no se consulta.
 const poll=async()=>{try{if(!document.hidden)await DB.refresh(true)}catch{}finally{setTimeout(poll,state?.role?2000:15000)}};setTimeout(poll,2000);
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)DB.refresh(true).catch(()=>{})});
 window.addEventListener('online',()=>{DB.refresh(true).catch(()=>{})});
 window.addEventListener('offline',()=>connection(false));
 }catch(e){document.body.innerHTML='<main class="wrap"><h1>El servidor no está disponible.</h1><p>Abre esta página desde el servidor de El Horno e intenta de nuevo.</p><button class="btn" id="retry">Reintentar</button></main>';$('#retry').onclick=()=>location.reload();throw e}
})();
window.addEventListener('unhandledrejection',e=>{console.error(e.reason);toast(e.reason?.message||'No se pudo completar la operación.');e.preventDefault()});
document.addEventListener('click',e=>{const close=e.target.closest?.('[data-close]');if(close)close.closest('dialog')?.close();if(e.target.tagName==='DIALOG'&&!e.target.classList.contains('login')){const r=e.target.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)e.target.close()}});
// Keyboard focus is immediate; occasional pointer-opened dialogs may ease in.
addEventListener('keydown',()=>document.documentElement.classList.add('keyboard-use'),{capture:true});
addEventListener('pointerdown',()=>document.documentElement.classList.remove('keyboard-use'),{capture:true});
