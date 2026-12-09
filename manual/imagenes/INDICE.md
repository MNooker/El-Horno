# Imágenes del manual

Generadas con `python scripts/manual_shots.py` (datos de ejemplo, base temporal).


## 1. Tienda: el cliente hace un pedido

- `01-tienda-inicio.png` — Inicio de la tienda
- `02-tienda-catalogo.png` — Catálogo: categorías, buscador y botón «Agregar» en cada producto
- `03-tienda-detalle-producto.png` — Detalle de un producto (clic en la foto o en «Ver detalle»)
- `04-tienda-bolsa.png` — La bolsa: cantidades, subtotal y total
- `05-tienda-datos-entrega.png` — Datos del cliente, dirección, fecha y hora de entrega y forma de pago
- `06-tienda-pedido-confirmado.png` — Confirmación con el folio del pedido
- `07-tienda-seguimiento.png` — Seguimiento del pedido con folio y teléfono: estado actual en la línea de tiempo
- `08-tienda-inicio-movil.png` — La tienda en el teléfono

## 2. Acceso del personal

- `09-personal-inicio.png` — Acceso del personal: se elige el perfil y se abre su módulo
- `10-admin-clave.png` — Administración pide su clave al entrar

## 3. Administración: pedidos

- `11-admin-pedidos.png` — Pedidos activos: preparar, marcar listo, asignar repartidor o anular
- `12-admin-pedido-preparando.png` — El pedido pasa a «En preparación»
- `13-admin-pedido-listo.png` — El pedido a domicilio queda «Listo» y espera repartidor (Asignar repartidor o lo toma Reparto)
- `14-admin-anular-motivo.png` — Anular un pedido exige escribir el motivo

## 4. Reparto: la entrega (teléfono)

- `15-reparto-inicio.png` — Reparto: disponibilidad, ganancias del día y, abajo, las ofertas (entregas listas en tienda)
- `16-reparto-entrega-aceptada.png` — Entrega aceptada: dirección, contenido y efectivo por cobrar; primero se recoge el pedido en la tienda
- `17-reparto-pedido-recogido.png` — Pedido recogido: ruta en Maps, llamar al cliente y confirmar la entrega
- `18-reparto-confirmar-cobro.png` — Al entregar se confirma el cobro del pedido
- `19-reparto-entrega-terminada.png` — Entrega terminada: queda en las ganancias y la siguiente oferta aparece abajo
- `20-reparto-ganancias.png` — Ganancias del repartidor
- `21-reparto-actividad.png` — Actividad: entregas hechas
- `22-reparto-cuenta.png` — Cuenta del repartidor

## 5. Caja: una venta de mostrador

- `23-caja-inicio.png` — Caja: productos a la izquierda y ticket a la derecha
- `24-caja-ticket.png` — El ticket suma los productos; los botones − y + cambian cantidades
- `25-caja-cobro-efectivo.png` — Cobro en efectivo: «Exacto» o un billete; el cambio se calcula solo
- `26-caja-recibo.png` — Recibo de la venta, listo para imprimir

## 6. Administración: inventario, personal, sitio y ventas

- `27-admin-inventario.png` — Inventario: existencias y precios por producto (⚠ marca las bajas)
- `28-admin-personal.png` — Personal: alta de empleados, puestos, accesos y pagos
- `29-admin-sitio.png` — Sitio web: textos, horario, envío y contacto público
- `30-admin-ventas.png` — Ventas: resumen y descarga en CSV

## 7. Administración: asistencia

- `31-admin-asistencia-dia.png` — Asistencia del día: turno, horas trabajadas, descansos y señales por persona
- `32-admin-asistencia-detalle.png` — Detalle de una persona: cada movimiento, quién lo capturó y el botón para corregir
- `33-admin-asistencia-corregir.png` — Corregir un movimiento: hora nueva y motivo obligatorio; queda registrado quién y por qué

## 8. Administración: prenómina

- `34-prenomina-inicio.png` — Prenómina: se elige a la persona y el periodo
- `35-prenomina-sin-tarifa.png` — Sin tarifa vigente no se puede aprobar: el aviso pide registrar la tarifa por hora
- `36-prenomina-desglose.png` — Desglose con tarifa y permiso con goce: cada renglón explica su importe
- `37-prenomina-aprobada.png` — Prenómina aprobada: queda guardada y la asistencia de esos días ya no se puede cambiar
- `38-prenomina-entregas-sin-empleado.png` — Entregas hechas con un perfil integrado (Repartidor N): Administración elige cuáles se pagan a esta persona
- `39-prenomina-entregas-elegidas.png` — La entrega elegida entra al desglose; las demás siguen pendientes

## 9. Administración: corte de caja

- `40-corte-inicio.png` — Corte de caja: ventas por forma de pago desde el último corte
- `41-corte-campos-obligatorios.png` — Si falta el fondo o el efectivo contado, cada campo explica qué escribir
- `42-corte-diferencia.png` — Esperado contra contado: una diferencia obliga a escribir el motivo
- `43-corte-confirmar.png` — Antes de cerrar se confirma el resultado; un cierre no se puede modificar
- `44-corte-cerrado.png` — Corte cerrado: aparece en el historial con su diferencia
- `45-corte-conciliacion.png` — Conciliación: se marcan las ventas con tarjeta y transferencia ya verificadas en el banco
- `46-corte-conciliado.png` — Corte conciliado: todo lo cobrado con tarjeta y transferencia quedó verificado

## 10. Administración en el teléfono

- `47-admin-movil-asistencia.png` — Asistencia del día en el teléfono
- `48-admin-movil-prenomina.png` — Prenómina en el teléfono
- `49-admin-movil-corte.png` — Corte de caja en el teléfono

## 11. Checador: la persona registra su jornada (teléfono)

- `50-checador-inicio.png` — Checador: estado de la jornada y botón «Registrar entrada»
- `51-checador-en-jornada.png` — Entrada registrada: la jornada está abierta; se puede iniciar un descanso o registrar la salida
- `52-checador-en-descanso.png` — Descanso iniciado: el botón principal pasa a «Terminar descanso»
- `53-checador-confirmar-salida.png` — La salida pide confirmación para evitar toques por error
- `54-checador-salida.png` — Salida registrada: la lista del día muestra cada movimiento con su hora
