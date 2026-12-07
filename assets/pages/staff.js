const Staff = (() => {
  const roles = {admin: 'Administración', caja: 'Caja', repartidor: 'Reparto', produccion: 'Producción'};
  const moneyMXN = cents => $m(cents / 100);
  const timeLabel = value => esc(value.replace('T', ' '));
  let root, loaded = false, busy = false;

  function render({employees, shifts, payroll}) {
    const names = new Map(employees.map(employee => [employee.id, employee.name]));
    const options = list => list.map(employee =>
      `<option value="${employee.id}">${esc(employee.name)} · ${esc(employee.username || roles[employee.role])}${employee.active ? '' : ' (baja)'}</option>`
    ).join('');
    const active = employees.filter(employee => employee.active);
    const table = (label, headings, rows) => rows.length
      ? `<div class="tw" tabindex="0" role="region" aria-label="${label}"><table><thead><tr>${headings.map(heading => `<th scope="col">${heading}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`
      : `<p class="muted">Sin registros de ${label.toLowerCase()}.</p>`;
    root.querySelector('[data-staff-content]').innerHTML = `
      <section aria-labelledby="employees-title">
        <h2 id="employees-title">Empleados y accesos</h2>
        <form class="stack" data-operation="hire">
          <label>Nombre completo<input name="name" required maxlength="100"></label>
          <label>Puesto y acceso<select name="role"><option value="produccion">Producción (sin acceso al sistema)</option>
            <option value="caja">Caja</option><option value="repartidor">Reparto</option><option value="admin">Administración</option>
          </select></label>
          <fieldset name="credentials" hidden disabled class="stack">
            <legend>Cuenta individual</legend>
            <label>Usuario<input name="username" autocomplete="off" required minlength="3" maxlength="32"></label>
            <label>Clave<input name="password" type="password" autocomplete="new-password" required minlength="12" maxlength="128"></label>
          </fieldset>
          <button class="btn" type="submit">Dar de alta</button>
        </form>
        ${table('Empleados', ['Nombre', 'Puesto', 'Usuario', 'Estado', 'Acción'], employees.map(employee => `
          <tr><td>${esc(employee.name)}</td><td>${roles[employee.role]}</td><td>${esc(employee.username || '—')}</td>
            <td>${employee.active ? 'Activo' : 'Baja'}</td><td>${employee.active
              ? `<button type="button" class="btn ghost sm" data-deactivate="${employee.id}" aria-label="Dar de baja a ${esc(employee.name)}">Dar de baja</button>` : '—'}</td></tr>`))}
      </section>
      <section aria-labelledby="shifts-title">
        <h2 id="shifts-title">Turnos</h2>
        ${active.length ? `<form class="stack" data-operation="shift">
          <label>Empleado<select name="employee" required>${options(active)}</select></label>
          <label>Entrada<input name="starts" type="datetime-local" required></label>
          <label>Salida<input name="ends" type="datetime-local" required></label>
          <button class="btn" type="submit">Asignar turno</button>
        </form>` : '<p>Da de alta a un empleado para asignarle turnos.</p>'}
        ${table('Turnos', ['Empleado', 'Entrada', 'Salida'], shifts.map(shift =>
          `<tr><td>${esc(names.get(shift.employee_id))}</td><td>${timeLabel(shift.starts)}</td><td>${timeLabel(shift.ends)}</td></tr>`))}
      </section>
      <section aria-labelledby="payroll-title">
        <h2 id="payroll-title">Nómina</h2>
        <p class="muted">Registro interno. Captura el sueldo bruto y las deducciones del periodo. Confirma el pago después de realizarlo.</p>
        ${employees.length ? `<form class="stack" data-operation="payroll">
          <label>Empleado<select name="employee" required>${options(employees)}</select></label>
          <label>Inicio del periodo<input name="starts" type="date" required></label>
          <label>Fin del periodo<input name="ends" type="date" required></label>
          <label>Sueldo bruto (MXN)<input name="gross" type="number" min="0.01" max="100000" step="0.01" required></label>
          <label>Deducciones (MXN)<input name="deductions" type="number" min="0" max="100000" step="0.01" required value="0"></label>
          <button class="btn" type="submit">Registrar nómina</button>
        </form>` : '<p>Da de alta a un empleado para registrar su nómina.</p>'}
        ${table('Nómina', ['Empleado', 'Periodo', 'Bruto', 'Deducciones', 'Neto', 'Estado'], payroll.map(entry => `
          <tr><td>${esc(names.get(entry.employee_id))}</td><td>${esc(entry.starts)} a ${esc(entry.ends)}</td>
            <td>${moneyMXN(entry.gross_cents)}</td><td>${moneyMXN(entry.deductions_cents)}</td>
            <td>${moneyMXN(entry.gross_cents - entry.deductions_cents)}</td><td>${entry.paid_at
              ? `Pagada · ${timeLabel(entry.paid_at)}`
              : `<button type="button" class="btn ghost sm" data-pay="${entry.id}" aria-label="Confirmar pago de ${esc(names.get(entry.employee_id))} del ${esc(entry.starts)}">Confirmar pago</button>`}</td></tr>`))}
      </section>`;
  }

  async function load(operation, message, button) {
    if (busy) return;
    busy = true;
    const status = root.querySelector('[data-staff-status]');
    status.textContent = operation ? 'Guardando…' : 'Cargando personal…';
    if (button) button.disabled = true;
    try {
      render(await request('staff', operation));
      loaded = true;
      status.textContent = message;
      if (operation) status.focus();
    } catch (error) {
      status.textContent = error.message;
      status.focus();
    } finally {
      if (button) button.disabled = false;
      busy = false;
    }
  }

  function init(container) {
    root = container;
    root.addEventListener('change', event => {
      if (event.target.name !== 'role') return;
      const credentials = event.target.form.elements.credentials;
      credentials.hidden = credentials.disabled = event.target.value === 'produccion';
    });
    root.addEventListener('submit', event => {
      event.preventDefault();
      const form = event.target;
      const data = Object.fromEntries(new FormData(form));
      for (const field of ['employee', 'gross', 'deductions']) {
        if (field in data) data[field] = Number(data[field]);
      }
      const action = form.dataset.operation;
      load({action, ...data}, {hire: 'Empleado registrado.', shift: 'Turno asignado.', payroll: 'Nómina registrada.'}[action], event.submitter);
    });
    root.addEventListener('click', async event => {
      const button = event.target.closest('button');
      if (!button || busy) return;
      if (button.hasAttribute('data-staff-reload')) return load(null, '', button);
      if (button.dataset.deactivate && await ask({title: 'Dar de baja al empleado', text: 'Se desactivará su acceso y se conservará su historial.', confirm: 'Dar de baja'}) !== null) {
        await load({action: 'deactivate', employee: Number(button.dataset.deactivate)}, 'Empleado dado de baja.', button);
      }
      if (button.dataset.pay && await ask({title: 'Confirmar pago de nómina', text: 'Confirma que ya realizaste el pago de este periodo.', confirm: 'Registrar como pagada'}) !== null) {
        await load({action: 'pay', id: Number(button.dataset.pay)}, 'Pago registrado.', button);
      }
    });
  }

  function show(visible) {
    root.hidden = !visible;
    if (visible && !loaded && !busy) load(null, '');
  }

  return {init, show};
})();
