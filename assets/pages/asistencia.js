// Asistencia diaria para Administración: vista del día, registros por revisar, captura y corrección.
const Attendance = (() => {
  const KIND = {in: 'Entrada', break_start: 'Inicio de descanso', break_end: 'Fin de descanso', out: 'Salida'};
  const STATE = {off: 'Fuera de turno', working: 'En jornada', break: 'En descanso'};
  const ROLE = {admin: 'Administración', caja: 'Caja', repartidor: 'Reparto', produccion: 'Producción'};
  const FLAG = {open: 'Jornada abierta', no_shift: 'Sin turno', corrected: 'Corregida'};
  const NETWORK = ['network', 'timeout', 'server', 'response'];
  let root, data = null, day = '', busy = false, captureId = null, timer = null, shown = false;

  const hm = local => local.slice(11, 16);
  const dm = local => `${local.slice(8, 10)}/${local.slice(5, 7)}`;
  const stamp = local => `${dm(local)} ${hm(local)}`;
  const minutes = seconds => seconds == null ? '—' : `${Math.floor(seconds / 3600)} h ${String(Math.floor(seconds % 3600 / 60)).padStart(2, '0')} min`;
  const flags = list => list.map(flag => `<span class="att-flag" data-flag="${flag}">${FLAG[flag]}</span>`).join(' ');
  const status = () => root.querySelector('[data-attendance-status]');
  const say = (text, focus = false) => { status().textContent = text; if (focus) status().focus(); };

  function eventItem(e) {
    const history = (e.corrections || []).map(c => `<small>Corregida: ${stamp(c.from)} → ${stamp(c.to)} · «${esc(c.reason)}» · ${esc(c.by)}, ${stamp(c.at)}</small>`).join('');
    return `<li><span><b>${KIND[e.kind]}</b> ${stamp(e.local)}${e.corrected ? ` <small>(original ${stamp(e.originalLocal)})</small>` : ''}</span>
      <small>Capturó: ${esc(e.capturedBy)}${e.manual ? ' · hora escrita por Administración' : ' · hora del servidor'}</small>${history}
      <button type="button" class="btn ghost sm" data-correct="${e.id}" data-local="${e.local.slice(0, 16)}" data-label="${KIND[e.kind]} ${stamp(e.local)}">Corregir hora</button></li>`;
  }

  function row(r) {
    const plan = r.shift ? `${r.shift.starts.slice(11)}–${r.shift.ends.slice(11)}${r.shift.starts.slice(0, 10) !== r.shift.ends.slice(0, 10) ? ' (+1 día)' : ''}` : '—';
    const exit = r.exit ? hm(r.exit) + (r.exit.slice(0, 10) !== r.entry.slice(0, 10) ? ` · ${dm(r.exit)}` : '') : (r.entry ? 'Pendiente' : '—');
    const breaks = r.breaks.map(b => `${hm(b.start)}–${b.end ? hm(b.end) : 'en curso'}`).join('<br>') || '—';
    return `<tr><th scope="row">${esc(r.employee.name)}<br><small class="muted">${ROLE[r.employee.role]}</small></th><td data-label="Programado">${plan}</td>
      <td data-label="Entrada">${r.entry ? hm(r.entry) : 'Sin entrada'}</td><td data-label="Salida">${exit}</td><td data-label="Descansos">${breaks}${r.breaks.length ? `<br><small>${minutes(r.breakSeconds)}</small>` : ''}</td>
      <td data-label="Trabajado">${r.open ? 'Pendiente' : minutes(r.workedSeconds)}</td><td data-label="Revisión">${flags(r.flags) || '—'}</td>
      <td data-label="Movimientos">${r.events.length ? `<details><summary>${r.events.length} movimiento${r.events.length === 1 ? '' : 's'}</summary><ul class="att-events">${r.events.map(eventItem).join('')}</ul></details>` : '—'}</td></tr>`;
  }

  function paint() {
    const options = data.employees.map(p => `<option value="${p.id}">${esc(p.name)} · ${ROLE[p.role]} · ${STATE[p.state]}</option>`).join('');
    root.querySelector('[data-attendance-content]').innerHTML = `<div class="att">
      <form class="att-bar" data-attendance-day><label>Día<input type="date" name="date" value="${data.date}" required></label>
        <button class="btn ghost" type="submit" data-attendance-go>Ver día</button><button class="btn ghost" type="button" data-attendance-reload>Actualizar</button></form>
      <section aria-labelledby="att-review-title"><h2 id="att-review-title">Por revisar</h2>${data.review.length
        ? `<ul class="att-review">${data.review.map(r => `<li><b>${esc(r.employee.name)}</b><span>${r.entry ? 'entrada ' + stamp(r.entry) : 'turno ' + r.shift.starts.replace('T', ' ')}</span>${flags(r.flags)}</li>`).join('')}</ul>`
        : '<p class="muted">No hay jornadas abiertas, sin turno ni corregidas.</p>'}</section>
      <section aria-labelledby="att-day-title"><h2 id="att-day-title">Asistencia del ${data.date.split('-').reverse().join('/')}</h2>${data.rows.length
        ? `<div class="tw" tabindex="0" role="region" aria-label="Asistencia del día"><table><thead><tr>${['Empleado', 'Programado', 'Entrada', 'Salida', 'Descansos', 'Trabajado', 'Revisión', 'Movimientos'].map(h => `<th scope="col">${h}</th>`).join('')}</tr></thead><tbody>${data.rows.map(row).join('')}</tbody></table></div>`
        : '<p class="muted">Sin turnos ni jornadas en este día.</p>'}</section>
      <section aria-labelledby="att-capture-title"><h2 id="att-capture-title">Registrar movimiento</h2>${data.employees.length
        ? `<form class="att-capture" data-attendance-capture><label>Empleado<select name="employee" required>${options}</select></label>
          <label>Movimiento<select name="kind" required></select></label>
          <label>Hora (opcional)<input type="datetime-local" name="at"></label>
          <button class="btn" type="submit" data-attendance-register>Registrar</button>
          <p class="muted">Sin hora se usa la del servidor. Escribe la hora solo para capturar una asistencia pasada o una salida olvidada (hora de Chihuahua).</p></form>`
        : '<p class="muted">Da de alta a un empleado para registrar su asistencia.</p>'}</section></div>`;
    fillKinds();
  }

  const render = () => rerender(root.querySelector('[data-attendance-content]'), paint);  // conserva el foco al repintar

  function fillKinds() {
    const form = root.querySelector('[data-attendance-capture]');
    if (!form) return;
    const person = data.employees.find(p => p.id === Number(form.elements.employee.value));
    form.elements.kind.innerHTML = (person?.next || []).map(kind => `<option value="${kind}">${KIND[kind]}</option>`).join('');
  }

  async function run(work, message) {
    if (busy) return;
    const held = root.contains(document.activeElement) ? focusKey(document.activeElement) : null;  // antes de deshabilitar: un botón deshabilitado pierde el foco
    busy = true; say('Procesando…');
    root.querySelectorAll('button').forEach(b => { b.disabled = true; });
    try { await work(); await load(message); if (held) root.querySelector(held)?.focus({preventScroll: true}); }
    catch (error) {
      if (!NETWORK.includes(error.kind)) captureId = null;  // en fallos de red se conserva el mismo requestId
      say(error.message + (NETWORK.includes(error.kind) ? ' Revisa el día antes de reintentar.' : ''), true);
    } finally { busy = false; root.querySelectorAll('button').forEach(b => { b.disabled = false; }); }
  }

  async function load(message = '') {
    if (!data) say('Cargando asistencia…');
    data = await request('attendance/day' + (day ? '?date=' + day : ''));
    day = data.date; render(); say(message);
  }

  function correction(button) {
    const dialog = document.createElement('dialog');
    dialog.className = 'ask'; dialog.setAttribute('aria-labelledby', 'att-fix-title');
    dialog.innerHTML = `<form method="dialog"><h2 id="att-fix-title">Corregir hora</h2><p>${esc(button.dataset.label)}. Se conserva la hora original y quedan el motivo, quién y cuándo.</p>
      <label>Hora correcta<input type="datetime-local" name="at" required value="${button.dataset.local}"></label>
      <label>Motivo<textarea name="reason" required minlength="3" maxlength="200" rows="2"></textarea></label>
      <div class="row"><button type="button" class="btn ghost" data-no>Volver</button><button class="btn" value="yes">Guardar corrección</button></div></form>`;
    document.body.append(dialog);
    const form = dialog.querySelector('form'); let values = null;
    form.addEventListener('submit', () => { values = {at: form.elements.at.value, reason: form.elements.reason.value.trim()}; });
    dialog.querySelector('[data-no]').onclick = () => dialog.close();
    dialog.addEventListener('close', () => {
      dialog.remove();
      if (dialog.returnValue === 'yes' && values) run(() => request('attendance', {action: 'correct', event: Number(button.dataset.correct), ...values}), 'Corrección guardada.');
      else button.focus();
    });
    dialog.showModal();
  }

  function init(container) {
    root = container;
    root.addEventListener('submit', event => {
      event.preventDefault();
      const form = event.target;
      if (form.matches('[data-attendance-day]')) { day = form.elements.date.value; return run(() => Promise.resolve(), ''); }
      if (!form.matches('[data-attendance-capture]')) return;
      const values = Object.fromEntries(new FormData(form));
      captureId ??= newId();
      const body = {action: 'punch', kind: values.kind, employee: Number(values.employee), requestId: captureId};
      if (values.at) body.at = values.at;
      run(async () => { await request('attendance', body); captureId = null; }, 'Movimiento registrado.');
    });
    root.addEventListener('change', event => { if (event.target.closest('[data-attendance-capture]')) { captureId = null; if (event.target.name === 'employee') fillKinds(); } });
    root.addEventListener('click', event => {
      const button = event.target.closest('button');
      if (!button || busy) return;
      if (button.hasAttribute('data-attendance-reload')) run(() => Promise.resolve(), '');
      if (button.dataset.correct) correction(button);
    });
  }

  function show(visible) {
    root.hidden = !visible;
    if (visible === shown) return;  // el panel principal repinta seguido; el temporizador no se reinicia
    shown = visible; clearInterval(timer);
    if (!visible) return;
    if (!data && !busy) run(() => Promise.resolve(), '');
    timer = setInterval(() => { if (!busy && !document.hidden && !root.querySelector('dialog[open]') && document.activeElement?.closest?.('form') == null && !root.querySelector('details[open]'))
      load().catch(error => say(`No se pudo actualizar la asistencia: ${error.message} Se muestra lo último confirmado; usa Actualizar para reintentar.`)); }, 30000);
  }

  return {init, show};
})();
