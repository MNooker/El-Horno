// Contratos del cliente con red simulada; no conecta al servicio activo.
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync('store.js', 'utf8');
const initial = {rev:1,role:null,orders:[],products:[],site:{}};
const response = (data, status=200) => ({ok:status<400,status,json:async()=>data});
async function client(){
 const classes=new Set(),events=[],timers=new Map(),nodes=new Map();let tick=0;
 const body={classList:{contains:x=>classes.has(x),toggle(x,on){on?classes.add(x):classes.delete(x)},add:x=>classes.add(x),remove:x=>classes.delete(x)},append(el){nodes.set('#'+el.id,el)},dataset:{}};
 const context=vm.createContext({
  fetch:async()=>response(initial),AbortController,Date,console,
  setTimeout(fn){const id=++tick;timers.set(id,fn);return id},clearTimeout(id){timers.delete(id)},
  location:{pathname:'/index.html',reload(){}},
  CustomEvent:class{constructor(type,options){this.type=type;this.detail=options.detail}},
  window:{addEventListener(){},dispatchEvent(e){events.push(e)}},addEventListener(){},
  document:{body,querySelector:s=>nodes.get(s)||null,querySelectorAll:()=>[],addEventListener(){},createElement:()=>({setAttribute(){}})}
 });
 vm.runInContext(source+'\nglobalThis.api={DB,request,ApiError,cartSubtotal,shopSlots};',context);
 await context.api.DB.ready;
 return {context,...context.api,classes,events,timers,nodes};
}
test('separa red, timeout, sesión, servidor y validación',async()=>{
 const c=await client();
 for(const [status,kind] of [[401,'auth'],[503,'server'],[400,'validation']]){
  c.context.fetch=async()=>response({error:'Dato inválido'},status);
  await assert.rejects(c.request('action',{}),e=>e.kind===kind&&e.status===status);
 }
 c.context.fetch=async()=>{throw new TypeError('fetch failed')};
 await assert.rejects(c.request('state'),e=>e.kind==='network');
 assert(c.classes.has('offline'));
 c.context.fetch=(_,options)=>new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(new Error('abort'))));
 const pending=c.request('state');[...c.timers.values()].at(-1)();
 await assert.rejects(pending,e=>e.kind==='timeout');
});
test('un timeout durante lectura del cuerpo conserva su clasificación',async()=>{
 const c=await client();
 c.context.fetch=async(_,options)=>({ok:true,status:200,json:()=>new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(new Error('abort'))))});
 const pending=c.request('state');await new Promise(setImmediate);[...c.timers.values()].at(-1)();
 await assert.rejects(pending,e=>e.kind==='timeout');
});
test('respuesta malformada no equivale a éxito',async()=>{
 const c=await client();c.context.fetch=async()=>({ok:true,status:200,json:async()=>{throw new SyntaxError('bad json')}});
 await assert.rejects(c.request('action',{}),e=>e.kind==='response');
});
test('POST confirmado sigue siendo éxito si falla GET posterior, sin repetir POST',async()=>{
 const c=await client();let posts=0;
 c.context.fetch=async(path)=>{if(path==='/api/action'){posts++;return response({id:'EH-9',total:0.3})}throw new TypeError('offline')};
 const result=await c.DB.action('place',{order:{requestId:'test'}});
 assert.equal(result.id,'EH-9');assert.equal(posts,1);assert(c.classes.has('offline'));
 assert.match(c.nodes.get('#toast').textContent,/confirmada/);
});
test('un refresco fallido no oculta el error original de la escritura',async()=>{
 const c=await client();c.context.fetch=async(path)=>{if(path==='/api/action')return response({error:'No hay suficientes piezas'},400);throw new TypeError('offline')};
 await assert.rejects(c.DB.action('place',{}),e=>e.kind==='validation'&&e.message==='No hay suficientes piezas');
});
test('refrescos concurrentes comparten GET y notifican recuperación',async()=>{
 const c=await client();let release,gets=0;c.classes.add('offline');
 c.context.fetch=()=>{gets++;return new Promise(resolve=>{release=resolve})};
 const a=c.DB.refresh(),b=c.DB.refresh();assert.equal(gets,1);
 release(response({...initial,rev:2}));await Promise.all([a,b]);
 assert(!c.classes.has('offline'));assert.equal(c.DB.get().rev,2);
 assert(c.events.some(e=>e.detail.online));
});
test('refresco iniciado antes del POST no sustituye la consulta posterior',async()=>{
 const c=await client();let release,gets=0;
 c.context.fetch=async(path)=>{
  if(path==='/api/action')return response({id:'EH-10'});
  gets++;if(gets===1)return new Promise(resolve=>{release=resolve});
  return response({...initial,rev:3,orders:[{id:'EH-10'}]});
 };
 const before=c.DB.refresh();const action=c.DB.action('place',{});
 await Promise.resolve();release(response({...initial,rev:2}));await Promise.all([before,action]);
 assert.equal(gets,2);assert.equal(c.DB.get().orders[0].id,'EH-10');
});

test('estimación de caja acepta efectivo decimal exacto',async()=>{
 const c=await client();
 assert.equal(c.cartSubtotal({p0:3},[{id:'p0',p:0.1}]),0.3);
 assert.equal(c.cartSubtotal({p0:3,p1:2},[{id:'p0',p:0.29},{id:'p1',p:1.01}]),2.89);
});

test('los horarios de entrega son los de Chihuahua, sin importar la zona del navegador',async()=>{
 const c=await client(),zone='America/Chihuahua';
 const now=Date.UTC(2026,11,9,20,0),min=now+45*6e4;   // 14:00 del 9 de diciembre en Chihuahua
 const wall=ms=>Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:zone,hourCycle:'h23',day:'numeric',hour:'numeric',minute:'numeric'}).formatToParts(ms).map(p=>[p.type,+p.value]));
 const was=process.env.TZ;
 try{
  const expected=c.shopSlots(now,min,7,20).map(s=>s.value);   // la zona del navegador no debe cambiar nada
  for(const tz of ['America/Chihuahua','UTC','Asia/Tokyo','Pacific/Auckland','America/Los_Angeles']){
   process.env.TZ=tz;
   const out=c.shopSlots(now,min,7,20);
   assert.deepEqual(out.map(s=>s.value),expected,tz);
   assert.ok(out.length>=16&&out.every(s=>s.value>min),tz);
   for(const s of out){
    const w=wall(s.value);
    assert.ok(w.hour>=7&&w.hour<20&&[0,30].includes(w.minute),`${tz}: ${s.label} cae a las ${w.hour}:${w.minute} en Chihuahua`);
    assert.ok(s.label.endsWith(`${String(w.hour).padStart(2,'0')}:${String(w.minute).padStart(2,'0')}`),`${tz}: etiqueta ${s.label}`);
   }
  }
  assert.equal(expected[0],Date.UTC(2026,11,9,21,0));          // 14:00 + 45 min de anticipación: el primero es 15:00 de hoy
  assert.equal(c.shopSlots(now,min,7,20)[0].label,'Hoy 15:00');
  assert.ok(c.shopSlots(now,min,7,20).some(s=>s.label==='Mañana 07:00'));
 }finally{if(was===undefined)delete process.env.TZ;else process.env.TZ=was}
});
