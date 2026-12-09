// Corte de caja para Administración: efectivo esperado contra contado, cierre y conciliación de tarjeta y transferencias.
const CashCut = (() => {
  const NETWORK = ['network', 'timeout', 'server', 'response'];
  const METHOD = {cash: 'Efectivo', card: 'Tarjeta', transfer: 'Transferencia'};
  const CHANNEL = {pos: 'Mostrador', pickup: 'Recoger', delivery: 'Domicilio'};
  let root, view = null, closing = null, busy = false, shown = false, closeId = null, closeKey = '';
  let keep = {float: '', counted: '', note: ''};

  const status = () => root.querySelector('[data-cash-status]');
  const say = (text, focus = false) => { status().textContent = text; if (focus) status().focus(); };
  const money = cents => $m(cents / 100);
  // Importes del formulario en centavos enteros: nada de float en la cuenta; el servidor vuelve a calcular todo.
  const toCents = text => { const m = /^(\d{1,6})(?:\.(\d{1,2}))?$/.exec(text.trim()); return m ? Number(m[1]) * 100 + Number((m[2] || '').padEnd(2, '0')) : null; };
  const diffText = cents => cents === 0 ? 'Cuadra' : cents > 0 ? `Sobran ${money(cents)}` : `Faltan ${money(-cents)}`;
  // Un aviso de espera solo aparece si la operación tarda más de 100 ms: sin parpadeos.
  const later = text => { const timer = setTimeout(() => say(text), 100); return () => clearTimeout(timer); };
  const field = (name, text, hint, numeric) => `<div class="cash-field"><label>${text}${hint ? ` <span class="cash-hint">${hint}</span>` : ''}<input name="${name}" ${numeric ? 'inputmode="decimal" ' : 'maxlength="200" '}autocomplete="off" value="${esc(keep[name])}" aria-describedby="cash-err-${name} cash-readout"></label><p class="field-error" id="cash-err-${name}" data-cash-error="${name}"></p></div>`;
  const stamp = iso => esc(`${iso.slice(8, 10)}/${iso.slice(5, 7)} ${iso.slice(11, 16)}`);
  const since = ms => ms ? new Date(ms).toLocaleString('es-MX', {timeZone: view.timeZone, day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false}) : '';

  function open() {
    const methods = Object.entries(view.byMethod).map(([key, m]) => `<tr><th scope="row">${METHOD[key]}</th><td data-label="Ventas">${m.count}</td><td data-label="Importe">${money(m.cents)}</td></tr>`).join('');
    return `<section aria-labelledby="cash-open-title"><h2 id="cash-open-title">Corte abierto</h2>
      <p class="muted">${view.windowStart ? `Ventas cobradas ${view.closings.length ? 'desde el último corte' : 'desde las 00:00 de hoy; aún no hay un corte anterior'} (${since(view.windowStart)}).` : 'Ventas cobradas hoy.'}
        <button class="btn ghost sm" type="button" data-cash-refresh>Actualizar ventas</button></p>
      <div class="tw" tabindex="0" role="region" aria-label="Ventas del corte por método de pago"><table><thead><tr><th scope="col">Método</th><th scope="col">Ventas</th><th scope="col">Importe</th></tr></thead><tbody>${methods}</tbody></table></div>
      ${view.courierCashCents ? `<p class="muted">De ese efectivo, ${money(view.courierCashCents)} lo cobraron repartidores a domicilio: no está en el cajón y no cuenta en el esperado.</p>` : ''}
      <form class="att-capture" data-cash-form data-own-errors novalidate>
        ${field('float', 'Fondo inicial en caja ($)', '(obligatorio)', true)}
        ${field('counted', 'Efectivo contado ($)', '(obligatorio)', true)}
        ${field('note', 'Motivo de la diferencia', '(obligatorio si hay diferencia)', false)}
        <p class="cash-readout" id="cash-readout" aria-live="polite" data-cash-readout></p>
        <button class="btn" type="submit" data-cash-close>Cerrar corte</button></form></section>`;
  }

  function history() {
    const rows = view.closings.map(c => `<tr><th scope="row">Corte ${c.id}</th><td data-label="Cerrado">${stamp(c.closedAt)} · ${esc(c.closedBy)}</td>
      <td data-label="Esperado">${money(c.expectedCents)}</td><td data-label="Contado">${money(c.countedCents)}</td>
      <td data-label="Diferencia"><span class="cash-diff" data-diff="${c.differenceCents === 0 ? 'ok' : 'off'}">${diffText(c.differenceCents)}</span></td>
      <td data-label="Tarjeta y transferencia">${c.pendingCount ? `${c.pendingCount} por verificar (${money(c.pendingCents)})` : 'Sin pendientes'}</td>
      <td><button class="btn ghost sm" type="button" data-cash-open="${c.id}" aria-label="Ver y conciliar el corte ${c.id}">Ver y conciliar</button></td></tr>`).join('');
    return `<section aria-labelledby="cash-history-title"><h2 id="cash-history-title">Cortes cerrados</h2>
      ${rows ? `<div class="tw" tabindex="0" role="region" aria-label="Cortes cerrados"><table><thead><tr><th scope="col">Corte</th><th scope="col">Cerrado</th><th scope="col">Esperado</th><th scope="col">Contado</th><th scope="col">Diferencia</th><th scope="col">Tarjeta y transferencia</th><th scope="col"><span class="sr-only">Acciones</span></th></tr></thead><tbody>${rows}</tbody></table></div>`
        : '<p class="muted">Aún no hay cortes cerrados. Cierra el primero con el formulario de arriba.</p>'}</section>`;
  }

  function reconciliation() {
    const r = closing, none = r.byMethod.card.soldCents + r.byMethod.transfer.soldCents === 0;
    const totals = ['card', 'transfer'].map(k => `<tr><th scope="row">${METHOD[k]}</th><td data-label="Vendido">${money(r.byMethod[k].soldCents)}</td><td data-label="Verificado">${money(r.byMethod[k].verifiedCents)}</td><td data-label="Pendiente">${money(r.byMethod[k].pendingCents)}</td></tr>`).join('');
    const checks = r.pending.map(x => `<label><input type="checkbox" name="order" value="${esc(x.id)}"> <span><b>${esc(x.id)}</b> · ${METHOD[x.pay]} · ${CHANNEL[x.type]} · ${money(x.totalCents)}</span></label>`).join('');
    return `<section aria-labelledby="cash-rec-title" data-cash-rec><h2 id="cash-rec-title" tabindex="-1">Conciliación del corte ${r.closing}</h2>
      ${none ? '<p class="muted">Este corte no tuvo ventas con tarjeta ni transferencia.</p>' : `<div class="tw" tabindex="0" role="region" aria-label="Totales por método"><table><thead><tr><th scope="col">Método</th><th scope="col">Vendido</th><th scope="col">Verificado</th><th scope="col">Pendiente</th></tr></thead><tbody>${totals}</tbody></table></div>`}
      ${r.pending.length ? `<form data-cash-verify-form><fieldset class="cash-checks"><legend>Ventas por verificar contra el estado de cuenta o los comprobantes de tarjeta</legend>${checks}</fieldset>
        <div class="heading-actions"><button class="btn ghost" type="button" data-cash-all>Seleccionar todas</button><button class="btn" type="submit" data-cash-verify disabled>Marcar como verificadas</button></div></form>`
        : (none ? '' : '<p role="status"><b>Conciliado.</b> Todas las ventas con tarjeta y transferencia de este corte están verificadas.</p>')}
      ${r.verified.length ? `<details><summary>Verificadas (${r.verified.length})</summary><p class="muted">${r.verified.map(esc).join(' · ')}</p></details>` : ''}
      <button class="btn ghost sm" type="button" data-cash-hide>Cerrar conciliación</button></section>`;
  }

  function render() {
    root.querySelector('[data-cash-content]').innerHTML = view
      ? `<div class="att cash">${open()}${closing ? reconciliation() : ''}${history()}</div>`
      : '<button class="btn" type="button" data-cash-refresh>Volver a cargar</button>';
    paint();
  }

  const difference = form => {
    const float = toCents(form.elements.float.value), counted = toCents(form.elements.counted.value);
    return float === null || counted === null ? null : counted - (float + view.cashSalesCents);
  };

  // Errores por campo: aparecen al salir del campo o al enviar, y se limpian al volver a él.
  function problem(form, name) {
    const value = form.elements[name].value;
    if (name === 'note') { const diff = difference(form); return diff !== null && diff !== 0 && value.trim().length < 3 ? 'Escribe el motivo de la diferencia.' : ''; }
    if (!value.trim()) return name === 'float' ? 'Escribe el fondo inicial; si no había, escribe 0.' : 'Escribe el efectivo contado.';
    return toCents(value) === null ? 'Escribe un importe con hasta 2 decimales, por ejemplo 150.50.' : '';
  }
  function flag(form, name, message) {
    form.querySelector(`[data-cash-error="${name}"]`).textContent = message;
    form.elements[name].setAttribute('aria-invalid', String(!!message));
  }

  // Lectura en vivo (solo informa): el esperado y la diferencia se calculan en centavos enteros para mostrarlos.
  function paint() {
    const form = root.querySelector('[data-cash-form]');
    if (!form) return;
    keep = {float: form.elements.float.value, counted: form.elements.counted.value, note: form.elements.note.value};
    const float = toCents(keep.float), counted = toCents(keep.counted), diff = difference(form);
    let text = 'Escribe el fondo inicial para ver el esperado en caja.';
    if (float !== null) {
      const expected = float + view.cashSalesCents;
      text = `Esperado en caja: ${money(expected)} (fondo ${money(float)} + ventas en efectivo ${money(view.cashSalesCents)}).`;
      if (counted !== null) text += ` ${diffText(counted - expected)}.`;
    }
    form.elements.note.setAttribute('aria-required', String(diff !== null && diff !== 0));
    form.querySelector('[data-cash-readout]').textContent = text;
    form.querySelector('[data-cash-close]').disabled = busy;
  }

  // «Marcar como verificadas» solo se habilita con al menos una venta elegida.
  function syncVerify() {
    const form = root.querySelector('[data-cash-verify-form]');
    if (form) form.querySelector('[data-cash-verify]').disabled = busy || !form.querySelector('input[name=order]:checked');
  }

  async function load(message = '') {
    const done = later('Cargando corte…');
    try { view = await request('cash'); render(); say(message); }
    catch (error) { render(); say(error.message, true); }
    finally { done(); }
  }

  async function act(work) {
    if (busy) return false;
    busy = true; say('');  // no dejar el aviso de la acción anterior
    const done = later('Procesando…');
    root.querySelectorAll('button').forEach(b => { b.disabled = true; });
    try { await work(); if (status().textContent === 'Procesando…') say(''); return true; }
    catch (error) {
      if (!NETWORK.includes(error.kind)) closeId = null;  // en fallos de red se conserva el mismo requestId
      say(error.message, true);
      return false;
    } finally { done(); busy = false; root.querySelectorAll('button').forEach(b => { b.disabled = false; }); paint(); syncVerify(); }
  }

  async function closeCut(form) {
    const float = toCents(form.elements.float.value), counted = toCents(form.elements.counted.value), note = form.elements.note.value.trim();
    if (float === null || counted === null || busy) return;
    const expected = float + view.cashSalesCents;
    const sure = await ask({title: 'Cerrar el corte', text: `Esperado ${money(expected)}, contado ${money(counted)}: ${diffText(counted - expected)}. Un corte cerrado no se puede modificar.`, confirm: 'Cerrar corte'});
    if (sure === null) return;
    const key = [float, counted, note].join('|');
    if (key !== closeKey) { closeId = null; closeKey = key; }
    closeId ??= newId();
    let closed = null;
    const ok = await act(async () => { closed = await request('cash', {action: 'close', float: float / 100, counted: counted / 100, note, windowEnd: view.windowEnd, requestId: closeId}); });
    if (!ok) { if (closeId === null) { const why = status().textContent; await load(why); say(why, true); } return; }
    closeId = null; closeKey = ''; keep = {float: '', counted: '', note: ''};
    const result = closed.replayed ? `Ese corte ya estaba cerrado (corte ${closed.id}); se conservó el original.` : `Corte ${closed.id} cerrado: ${diffText(closed.differenceCents)}.`;
    try { view = await request('cash'); render(); say(result, true); }  // un fallo del refresco no revierte el cierre
    catch { say(result + ' No se pudo actualizar la pantalla: pulsa «Actualizar ventas».', true); }
  }

  async function openClosing(id) {
    await act(async () => { closing = await request(`cash?closing=${id}`); render(); });
    root.querySelector('#cash-rec-title')?.focus();
  }

  async function verify(form) {
    const orders = [...form.querySelectorAll('input[name=order]:checked')].map(x => x.value);
    if (!orders.length) return;
    let verified = null;
    const ok = await act(async () => { verified = await request('cash', {action: 'verify', closing: closing.closing, orders}); });
    if (!ok) return;
    closing = verified;
    try { view = await request('cash'); } catch { /* la verificación ya quedó guardada; la lista se actualiza al recargar */ }
    render();
    say(verified.complete ? `Corte ${verified.closing} conciliado.` : `${orders.length} venta(s) verificada(s). Quedan ${verified.pending.length} por verificar.`, true);
  }

  function init(container) {
    root = container;
    root.addEventListener('input', event => {
      const form = event.target.closest('[data-cash-form]');
      if (form) { flag(form, event.target.name, ''); paint(); }
    });
    root.addEventListener('focusin', event => { const form = event.target.closest('[data-cash-form]'); if (form && event.target.name) flag(form, event.target.name, ''); });
    root.addEventListener('focusout', event => { const form = event.target.closest('[data-cash-form]'); if (form && event.target.name) flag(form, event.target.name, problem(form, event.target.name)); });
    root.addEventListener('change', event => { if (event.target.closest('[data-cash-verify-form]')) syncVerify(); });
    root.addEventListener('submit', event => {
      event.preventDefault();
      if (event.target.matches('[data-cash-form]')) {
        const form = event.target, found = ['float', 'counted', 'note'].map(name => [name, problem(form, name)]).filter(([, message]) => message);
        if (found.length) form.elements[found[0][0]].focus();  // primero el foco (que limpia el error del campo) y luego los mensajes
        found.forEach(([name, message]) => flag(form, name, message));
        if (!found.length) closeCut(form);
      }
      else if (event.target.matches('[data-cash-verify-form]')) verify(event.target);
    });
    root.addEventListener('click', event => {
      const button = event.target.closest('button');
      if (!button || busy) return;
      if (button.matches('[data-cash-refresh]')) act(async () => { view = await request('cash'); render(); say('Ventas actualizadas.'); });
      else if (button.dataset.cashOpen) openClosing(button.dataset.cashOpen);
      else if (button.matches('[data-cash-hide]')) { closing = null; render(); say(''); }
      else if (button.matches('[data-cash-all]')) {
        const form = button.closest('form');
        form.querySelectorAll('input[name=order]').forEach(box => { box.checked = true; });
        syncVerify();
      }
    });
  }

  async function show(visible) {
    root.hidden = !visible;
    if (visible === shown) return;
    shown = visible;
    if (visible) { closing = null; await load(); }
  }

  return {init, show};
})();
