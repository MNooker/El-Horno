// Prenómina para Administración: tarifa por hora, permisos y desglose aprobado por periodo.
const Prepayroll = (() => {
  const NETWORK = ['network', 'timeout', 'server', 'response'];
  let root, people = [], today = '', view = null, busy = false, approveId = null, shown = false;  // today: fecha de hoy en Chihuahua, la da el servidor

  const status = () => root.querySelector('[data-prepayroll-status]');
  const say = (text, focus = false) => { status().textContent = text; if (focus) status().focus(); };
  const cash = cents => $m(cents / 100);
  const time = seconds => `${Math.floor(seconds / 3600)} h ${String(Math.floor(seconds % 3600 / 60)).padStart(2, '0')} min`;
  const date = day => day.split('-').reverse().join('/');
  const period = () => { const form = root.querySelector('[data-prepayroll-period]'); return form ? {employee: Number(form.elements.employee.value), starts: form.elements.starts.value, ends: form.elements.ends.value} : null; };

  function concept(line) {
    if (line.kind === 'worked') return `Trabajado ${time(line.seconds)} × ${cash(line.rateCents)}/h`;
    if (line.kind === 'leave_paid') return `Permiso con goce · turno de ${time(line.seconds)} × ${cash(line.rateCents)}/h · ${esc(line.reason)}`;
    if (line.kind === 'leave_unpaid') return `Permiso sin goce · ${esc(line.reason)}`;
    return `Entrega ${esc(line.order)} · comisión fijada al aceptarla${line.driver ? ` · hecha con el perfil ${esc(line.driver)}, pagada por decisión de Administración` : ''}`;
  }

  function paint(keep) {
    const values = keep || {employee: people[0]?.id, starts: today.slice(0, 8) + '01', ends: today};
    root.querySelector('[data-prepayroll-content]').innerHTML = `<div class="att">
      <form class="att-bar" data-prepayroll-period><label>Empleado<select name="employee" required>${people.map(p => `<option value="${p.id}" ${p.id === values.employee ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select></label>
        <label>Desde<input type="date" name="starts" value="${values.starts}" required></label><label>Hasta<input type="date" name="ends" value="${values.ends}" required></label>
        <button class="btn" type="submit" data-prepayroll-calculate>Calcular</button></form>
      ${view ? result() : '<p class="muted">Elige empleado y periodo (hasta 31 días) para ver cómo se obtiene cada importe.</p>'}
      <section aria-labelledby="pre-rate-title"><h2 id="pre-rate-title">Tarifa por hora</h2>
        <form class="att-capture" data-prepayroll-rate><label>Tarifa ($ por hora)<input name="hourly" inputmode="decimal" required pattern="[0-9]+(\\.[0-9]{1,2})?"></label>
          <label>Vigente desde<input type="date" name="from" value="${today}" required></label><button class="btn" type="submit" data-prepayroll-save-rate>Guardar tarifa</button>
          <p class="muted">${view?.rates.length ? view.rates.map(r => `${cash(r.hourlyCents)}/h desde ${date(r.from)}`).join(' · ') : 'Sin tarifa registrada para este empleado'}. Una tarifa nueva no cambia periodos ya aprobados.</p></form></section>
      <section aria-labelledby="pre-leave-title"><h2 id="pre-leave-title">Permiso</h2>
        <form class="att-capture" data-prepayroll-leave><label>Día<input type="date" name="day" required></label>
          <label>Pago<select name="paid"><option value="true">Con goce (paga las horas del turno)</option><option value="false">Sin goce</option></select></label>
          <label>Motivo<input name="reason" required minlength="3" maxlength="200"></label><button class="btn" type="submit" data-prepayroll-save-leave>Registrar permiso</button>
          <p class="muted">${view?.absences.length ? view.absences.map(a => `${date(a.day)} ${a.paid ? 'con' : 'sin'} goce`).join(' · ') : 'Sin permisos en el periodo'}. Un permiso no se borra.</p></form></section></div>`;
  }

  // Las entregas elegidas viajan con el periodo mientras la pantalla siga mostrando ese mismo periodo.
  const carry = p => view && p && p.employee === view.employee.id && p.starts === view.starts && p.ends === view.ends ? {...p, include: view.included} : p;
  const query = k => `prepayroll?employee=${k.employee}&starts=${k.starts}&ends=${k.ends}${k.include?.length ? '&include=' + encodeURIComponent(k.include.join(',')) : ''}`;

  const render = keep => rerender(root.querySelector('[data-prepayroll-content]'), () => paint(keep));  // conserva el foco al repintar

  function result() {
    const lines = view.lines.map(l => `<tr><th scope="row">${date(l.day)}</th><td data-label="Concepto">${concept(l)}</td><td data-label="Importe">${cash(l.amountCents)}</td></tr>`).join('');
    const blockers = view.blockers.length ? `<ul class="att-review" role="alert">${view.blockers.map(b => `<li><b>Pendiente</b><span>${esc(b)}</span></li>`).join('')}</ul>` : '';
    const u = view.approved ? null : view.unlinked;  // perfiles integrados: sin empleado, ninguna prenómina las paga
    const note = !u ? '' : u.count
      ? `${u.count} entrega${u.count === 1 ? '' : 's'} por ${cash(u.cents)} de ${esc(u.drivers.join(', '))} no ${u.count === 1 ? 'está ligada' : 'están ligadas'} a ningún empleado y, si no las eliges abajo, no ${u.count === 1 ? 'entra' : 'entran'} en ninguna prenómina.`
      : 'Elegiste pagar en esta prenómina todas las entregas sin empleado del periodo.';
    const unlinked = u ? `<ul class="att-review" role="status"><li><b>Aviso</b><span>${note}</span></li></ul>
      <form class="att-capture" data-prepayroll-include><fieldset class="att-pick"><legend>Entregas sin empleado: marca las que se pagan a ${esc(view.employee.name)} en esta prenómina</legend>${u.orders.map(o =>
        `<label><input type="checkbox" name="order" value="${esc(o.id)}" ${o.included ? 'checked' : ''}> ${esc(o.id)} · ${date(o.day)} · ${esc(o.driver)} · ${cash(o.cents)}</label>`).join('')}</fieldset>
        <button class="btn ghost" type="submit" data-prepayroll-apply-include>Aplicar selección</button>
        <p class="muted">Se paga solo lo que marques y una entrega pagada aquí ya no se ofrece en otra prenómina. Lo aprobado no se puede deshacer.</p></form>` : '';
    const approval = view.approved
      ? `<p class="muted">Aprobada por ${esc(view.approvedBy)} el ${esc(view.approvedAt.replace('T', ' '))}. Este desglose se conserva aunque cambien tarifas o entregas.</p>`
      : `<button class="btn" type="button" data-prepayroll-approve ${view.blockers.length || !view.lines.length ? 'disabled' : ''}>Aprobar prenómina de ${cash(view.totalCents)}</button>`;
    return `<section aria-labelledby="pre-result-title"><h2 id="pre-result-title">${esc(view.employee.name)} · ${date(view.starts)} al ${date(view.ends)}${view.approved ? ' · aprobada' : ''}</h2>${blockers}${unlinked}
      ${view.lines.length ? `<div class="tw" tabindex="0" role="region" aria-label="Desglose"><table><thead><tr><th scope="col">Fecha</th><th scope="col">Concepto</th><th scope="col">Importe</th></tr></thead><tbody>${lines}</tbody>
        <tfoot><tr><th scope="row" colspan="2">Total</th><td data-label="Total"><b>${cash(view.totalCents)}</b></td></tr></tfoot></table></div>` : '<p class="muted">No hay nada que pagar en este periodo.</p>'}${approval}</section>`;
  }

  async function run(work, message, target) {
    if (busy) return;
    const held = root.contains(document.activeElement) ? focusKey(document.activeElement) : null;  // antes de deshabilitar: un botón deshabilitado pierde el foco
    busy = true; say('Procesando…');
    root.querySelectorAll('button').forEach(b => { b.disabled = true; });
    const keep = target || carry(period());
    try { await work(); view = keep ? await request(query(keep)) : view; render(keep); say(message); if (held) root.querySelector(held)?.focus({preventScroll: true}); }
    catch (error) {
      if (!NETWORK.includes(error.kind)) approveId = null;  // en fallos de red se conserva el mismo requestId
      render(keep); say(error.message + (NETWORK.includes(error.kind) ? ' Vuelve a calcular el periodo antes de reintentar.' : ''), true);
    } finally { busy = false; root.querySelectorAll('button').forEach(b => { b.disabled = false; }); root.querySelector('[data-prepayroll-approve]')?.toggleAttribute('disabled', !!(view?.blockers.length || !view?.lines.length)); }
  }

  function init(container) {
    root = container;
    root.addEventListener('submit', event => {
      event.preventDefault();
      const form = event.target, now = period();
      if (form.matches('[data-prepayroll-include]')) {  // se recalcula lo que la pantalla muestra, con las entregas marcadas
        const picked = [...form.querySelectorAll('input[name=order]:checked')].map(i => i.value);
        approveId = null;
        return run(() => Promise.resolve(), 'Selección aplicada.', {employee: view.employee.id, starts: view.starts, ends: view.ends, include: picked});
      }
      if (form.matches('[data-prepayroll-period]')) { approveId = null; return run(() => Promise.resolve(), 'Periodo calculado.'); }
      if (form.matches('[data-prepayroll-rate]')) return run(() => request('prepayroll', {action: 'rate', employee: now.employee, hourly: Number(form.elements.hourly.value), from: form.elements.from.value}), 'Tarifa guardada.');
      if (form.matches('[data-prepayroll-leave]')) return run(() => request('prepayroll', {action: 'absence', employee: now.employee, day: form.elements.day.value, paid: form.elements.paid.value === 'true', reason: form.elements.reason.value.trim()}), 'Permiso registrado.');
    });
    root.addEventListener('click', event => {
      if (!event.target.closest('[data-prepayroll-approve]') || busy) return;
      // Se aprueba lo que la pantalla muestra (view), no lo que el formulario diga ahora.
      const seen = {employee: view.employee.id, starts: view.starts, ends: view.ends, include: view.included};
      approveId ??= newId();
      run(() => request('prepayroll', {action: 'approve', ...seen, digest: view.digest, requestId: approveId}), 'Prenómina aprobada.', seen);
    });
  }

  async function show(visible) {
    root.hidden = !visible;
    if (visible === shown) return;
    shown = visible;
    if (!visible || people.length) return;
    try { const records = await request('staff'); people = records.employees.filter(p => p.active); today = records.today; render(); say(''); }
    catch (error) { say(error.message, true); }
  }

  return {init, show};
})();
