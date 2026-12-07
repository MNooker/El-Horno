# Cambios

## Dominio y correo de contacto
- Los ejemplos de `deploy/` (Caddy y nginx) y el README usan `tienda.elhornopanaderia.com.mx`. El dominio `elhornopanaderia.com.mx` ya sirve el sitio de Squarespace, por eso El Horno va en el subdominio `tienda.`; falta crear su registro DNS y arrancar el proxy (no se probó contra el dominio real).
- «Acceso del personal» (`/acceso/`) abre con `tienda.elhornopanaderia.com.mx` ya escrito y los cuatro enlaces listos; una IP escrita a mano sigue funcionando y se recuerda en la sesión.
- Contacto público: `contact.json` agrega `email` (opcional). Administración lo edita junto con WhatsApp, dirección y mapa; el servidor lo valida (sin `?`, `&` ni espacios, para que el enlace `mailto:` no lleve otros campos) y la tienda lo muestra solo si es válido. Un correo vacío lo quita.

## Deuda técnica menor
- `core` concentra lo que se repetía en varios dominios: `MAX_ID` (mayor id entero seguro de JSON/JavaScript, antes `2**53 - 1` en nueve lugares), `TZ_NAME` (una sola fuente para `TZ` y `LOCAL_TZ`) y `request_id()`, que valida el identificador de idempotencia.
- Contrato: asistencia, corte de caja y prenómina exigen ahora la misma forma de `requestId` (8–80 letras, números, `_` o `-`). Antes caja y prenómina solo pedían 8 caracteres; los clientes ya envían 32 caracteres hexadecimales, así que no cambia nada para ellos. El mensaje es único: «Falta el identificador de la operación.»
- `cash_view` ya no hace una consulta por corte para calcular los pendientes del historial: lee las verificaciones de los 20 cortes de una vez. No cambia el esquema ni usa extensiones de SQLite.
- `/api/cash` agrega `timeZone` a la respuesta de consulta (campo nuevo, los existentes no cambian) y `corte.js` lo usa para mostrar las horas en vez de repetir la zona en el cliente.
- Las pruebas comparten `testkit.py` (zona horaria, actor administrador y `ms()`) en lugar de tres copias. Pruebas nuevas: regla única del identificador, pendientes del historial por corte con verificación parcial y `timeZone`.

## server.py dividido por dominio
- `server.py` conserva solo el HTTP (rutas, páginas estáticas, CSP y arranque); la lógica pasó a módulos del mismo directorio: `core` (configuración, errores, conexión, validación), `database` (esquema y estado), `sessions`, `staff`, `attendance`, `prepayroll`, `cash` y `orders`. Sin cambios de comportamiento, rutas ni esquema; se sigue iniciando con `python server.py`.
- Los módulos no forman ciclos (`core` ← `database` ← dominios ← `server`). El reloj (`core.now_ms`, `attendance.utcnow`) y la ruta de la base (`core.DB`) se leen en cada llamada para que las pruebas los sustituyan.
- El `Handler` despacha por tablas de rutas (`GET_ROUTES` y `POST_ROUTES`): cada endpoint es un método pequeño y la autenticación y los errores 401/403/400 de las lecturas y escrituras con sesión viven en `read_as_actor` y `write_as_actor`. Las operaciones de asistencia se despachan con `attendance_action`. Mismas rutas, mismos códigos de respuesta.
- Las pruebas apuntan a los módulos nuevos; `check.py` compila todos los `.py` del directorio.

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
