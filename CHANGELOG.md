# Cambios

## Corte de caja y conciliación
- Tablas nuevas `cash_closings` y `cash_verifications` (solo se agregan; pedidos, ventas y nómina no cambian). Son inmutables: no se actualizan ni se borran.
- `/api/cash`: el servidor calcula con Decimal el efectivo esperado (fondo + ventas en efectivo de mostrador y recoger desde el último corte). El efectivo cobrado por repartidores se informa aparte y no entra al cajón; no hay devoluciones que restar porque solo se cancela antes de cobrar.
- Cierre idempotente por `requestId`: una diferencia exige motivo y cada venta cuenta en un solo corte.
- El primer corte arranca a las 00:00 locales de hoy (no en el historial). El cierre exige el `windowEnd` que la persona vio y se rechaza si hubo ventas nuevas; un reloj atrasado bloquea el cierre, no la consulta del historial.
- Conciliación pedido por pedido de tarjeta y transferencias; lo no verificado queda pendiente. Caja y Administración cierran; solo Administración concilia y consulta cortes; reparto no tiene acceso.
- Nueva pestaña «Corte de caja» en Administración (escritorio y móvil) con cálculo en vivo en centavos enteros y confirmación antes de cerrar.

## Prenómina (incidencias y desglose aprobado)
- Tablas nuevas `pay_rates`, `absences`, `prepayrolls` y `prepayroll_deliveries` (solo se agregan; la nómina manual no cambia). Son inmutables: no se actualizan ni se borran.
- Prenómina por empleado y periodo (hasta 31 días), calculada en servidor con Decimal: horas trabajadas × tarifa vigente ese día, permisos con o sin goce elegidos por Administración y comisión por entrega (`driverPay` congelado al aceptar el pedido).
- Descansos no pagados; sin tolerancias, redondeo de tiempo ni horas extra. Cada renglón se redondea a centavos (mitad hacia arriba).
- Jornada abierta, falta de tarifa o permiso con asistencia el mismo día impiden aprobar. Aprobar conserva el desglose; una entrega no se cuenta dos veces (llave única en la base).
- Nueva pestaña «Prenómina» en Administración. La nómina manual sigue siendo el paso de pago.


## Asistencia diaria
- Tablas nuevas `attendance_events` y `attendance_corrections` (solo se agregan; empleados, turnos y nómina no cambian). Los movimientos son instantes UTC inmutables; las correcciones se guardan aparte con motivo, autor y fecha.
- `/api/attendance`: el servidor pone la hora, aplica las reglas de entrada/descanso/salida y es idempotente por `requestId`. Solo Administración escribe horas a mano o registra a Producción.
- `checador.html` (móvil) y pestaña «Asistencia» en Administración: horario, entrada/salida, descansos, tiempo trabajado y registros por revisar (abiertas, sin turno, corregidas).

## Revisión de seguridad, separación y UX
- Servidor tipado con vistas por rol (admin/caja/repartidor/público), bitácora de auditoría, límites por teléfono, caducidad de pedidos y CSP estricta.
- Scripts de página movidos a `assets/pages/`; cliente con sondeo condicional, foco preservado y diálogos accesibles.
- `ux.css`: tipografía mínima 12 px, contraste reforzado, mosaicos de respaldo por categoría.
- QA con Playwright (`scripts/qa_visual.py`, `scripts/qa_flows.py`); respaldo con integridad y rotación.
- 5 repartidores con clave y sesión propias (aislados entre sí); migración de la clave única anterior.
- Ejemplos de proxy (`deploy/`), `HORNO_TRUSTED_PROXY`, `HORNO_HOST`, `HORNO_PORT`.
