// Checador móvil: el servidor decide el estado y la hora; esta pantalla solo muestra lo confirmado.
DB.ready.then(() => {
  hub('checador');
  const root = $('#clock-view'), announce = $('#clock-announce');
  const KIND = {in: 'Entrada', break_start: 'Inicio de descanso', break_end: 'Fin de descanso', out: 'Salida'};
  const DONE = {in: 'Entrada registrada', break_start: 'Descanso iniciado', break_end: 'Descanso terminado', out: 'Salida registrada'};
  const BUTTON = {in: 'Registrar entrada', break_start: 'Iniciar descanso', break_end: 'Terminar descanso', out: 'Registrar salida'};
  const STATE = {off: ['Fuera de turno', 'Aún no has entrado.'], working: ['En jornada', 'Trabajando.'], break: ['En descanso', 'En descanso.']};
  const NETWORK = ['network', 'timeout', 'server', 'response'];  // no sabemos si el servidor guardó la operación
  let status = null, loading = true, busy = false, unsure = false, fatal = '', note = {tone: '', text: ''}, retry = null, seq = 0;  // seq: un refresco lento no pisa un estado más nuevo

  const hm = local => local.slice(11, 16);
  const longDate = local => new Date(+local.slice(0, 4), +local.slice(5, 7) - 1, +local.slice(8, 10))
    .toLocaleDateString('es-MX', {weekday: 'long', day: 'numeric', month: 'long'});
  const offline = () => document.body.classList.contains('offline');
  const locked = () => loading || busy || unsure || offline();

  function actions() {
    const next = status.next;
    if (!next.length) return '<p class="clock-hint">Tu acceso está dado de baja. Habla con Administración.</p>';
    const [primary, ...others] = next, off = locked() ? ' disabled' : '';
    const hint = status.state === 'break' ? '<p class="clock-hint">Termina el descanso para poder registrar tu salida.</p>' : '';
    return `<div class="clock-actions"><button type="button" class="clock-primary" id="clock-primary" data-kind="${primary}"${off}>${busy ? 'Guardando…' : BUTTON[primary]}</button>${
      others.map(kind => `<button type="button" class="clock-secondary" data-kind="${kind}"${off}>${BUTTON[kind]}</button>`).join('')}</div>${hint}`;
  }

  function recent() {
    if (!status.events.length) return '<p class="clock-empty">Aún no hay movimientos. Tu primera entrada aparecerá aquí.</p>';
    return `<ol class="clock-list">${status.events.slice(0, 12).map(e => `<li><span>${KIND[e.kind]}${e.corrected ? ' <em class="clock-badge">Corregida</em>' : ''}</span>
      <span><b>${hm(e.local)}</b><small>${esc(longDate(e.local))}</small></span></li>`).join('')}</ol>`;
  }

  function paint() {
    if (fatal) return void (root.innerHTML = `<section class="clock-card"><h1>No puedes checar con este perfil</h1><p>${esc(fatal)}</p></section>`);
    if (!status) {
      root.innerHTML = loading ? '<p class="clock-loading" role="status">Consultando al servidor…</p>'
        : `<section class="clock-card"><h1>No se pudo cargar tu asistencia</h1><p role="alert">${esc(note.text)}</p><button type="button" class="clock-primary" data-reload>Reintentar</button></section>`;
      return;
    }
    const [label, headline] = STATE[status.state], last = status.last;
    root.innerHTML = `<header class="clock-head"><span class="kick">CHECADOR · ${esc(status.employee.name).toUpperCase()}</span><h1>${headline}</h1></header>
      <section class="clock-card" aria-labelledby="clock-state">
        <span class="clock-state" data-state="${status.state}" id="clock-state"><i aria-hidden="true"></i>${label}</span>
        <div class="clock-last"><small>Último movimiento confirmado por el servidor</small>${last
          ? `<b class="clock-time">${hm(last.local)}</b><span>${KIND[last.kind]} · ${esc(longDate(last.local))}</span>`
          : '<span class="clock-none">Todavía no has registrado movimientos.</span>'}</div>
        ${actions()}
        <p class="clock-note ${offline() && !unsure ? 'bad' : note.tone}" role="${note.tone === 'bad' || offline() ? 'alert' : 'status'}">${
          offline() && !unsure ? 'Sin conexión: espera a reconectar para registrar. Lo que ves es lo último confirmado.' : esc(note.text) + (loading ? ' Actualizando…' : '')}</p>
      </section>
      <section class="clock-history" aria-labelledby="clock-history-title"><h2 id="clock-history-title">Mis movimientos</h2>${recent()}</section>`;
  }
  const render = () => rerender(root, paint);

  async function load(quiet = false) {
    const mine = ++seq; loading = true; if (!quiet) render();
    try {
      const fresh = await request('attendance');
      if (mine !== seq) return;  // llegó otro refresco o una acción después: esta respuesta ya es vieja
      status = fresh; fatal = '';
      if (!quiet) note = {tone: '', text: ''};
    } catch (error) {
      if (mine !== seq) return;
      if (error.kind === 'auth') return location.replace('personal.html?modulo=checador.html');
      if (error.kind === 'validation' && !status) fatal = error.message;
      else note = {tone: 'bad', text: error.message};
    } finally { if (mine === seq) { loading = false; render(); } }
  }

  // Tras una respuesta perdida no se habilita otra acción hasta leer el estado confirmado.
  async function reconcile(before) {
    clearTimeout(retry);
    try {
      status = await request('attendance'); unsure = false;
      const saved = status.last && status.last.id !== (before?.id ?? null);
      note = saved ? {tone: 'ok', text: `Sí se guardó: ${DONE[status.last.kind]} a las ${hm(status.last.local)}.`}
        : {tone: '', text: 'El servidor confirma que no se guardó. Puedes intentarlo de nuevo.'};
      announce.textContent = note.text;
    } catch (error) {
      if (error.kind === 'auth') return location.replace('personal.html?modulo=checador.html');
      note = {tone: 'wait', text: 'Sin respuesta del servidor. No se habilitan acciones hasta confirmar tu estado. Reintentando…'};
      retry = setTimeout(() => reconcile(before), 3000);
    }
    render();
    if (!unsure) $('#clock-primary')?.focus();
  }

  async function punch(kind) {
    if (locked()) return;
    // La salida cierra la jornada y el empleado no puede deshacerla: se confirma antes.
    if (kind === 'out' && await ask({title: '¿Registrar tu salida?', text: 'Se cerrará tu jornada. Si te equivocas, Administración tendrá que corregirla.', confirm: 'Sí, registrar salida'}) === null) return;
    if (locked()) return;
    const before = status.last, requestId = newId();
    seq++; busy = true; note = {tone: 'wait', text: 'Guardando…'}; render();
    try {
      status = await request('attendance', {action: 'punch', kind, requestId});
      note = {tone: 'ok', text: `${DONE[kind]} a las ${hm(status.movement.local)}.`};
      announce.textContent = note.text;
    } catch (error) {
      if (error.kind === 'auth') return location.replace('personal.html?modulo=checador.html');
      if (NETWORK.includes(error.kind)) {
        unsure = true; busy = false;
        note = {tone: 'wait', text: 'No supimos si se guardó. Consultando al servidor…'}; render();
        return reconcile(before);
      }
      note = {tone: 'bad', text: error.message};
      try { status = await request('attendance'); } catch { /* se conserva lo último confirmado */ }
    }
    busy = false; render();
    $('#clock-primary')?.focus();
  }

  root.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.hasAttribute('data-reload')) return load();
    if (button.dataset.kind) punch(button.dataset.kind);
  });
  window.addEventListener('horno:connection', event => { render(); if (event.detail.online && !busy) unsure ? reconcile(status?.last) : load(true); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !busy && !unsure) load(true); });
  load();
});
