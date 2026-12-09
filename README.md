# El Horno

[Ver demo pública](https://mnooker.github.io/El-Horno/) · [Repositorio](https://github.com/MNooker/El-Horno)

GitHub Pages muestra Inicio, Tienda, Menú y Contacto, y prepara solicitudes de
pedido por WhatsApp. Para actualizar la publicación, ejecuta
`python scripts/build_pages.py`, revisa `docs/` y sube los cambios a `main`.
Las operaciones del personal se realizan en el servidor Python.

Las [tarjetas QR](https://mnooker.github.io/El-Horno/assets/impresos/El-Horno-Tarjetas-QR.pdf) se descargan también desde Administración.
Son diez tarjetas recortables en una hoja carta. Para regenerarlas, ejecuta
`python scripts/build_client_cards.py` con ReportLab instalado y vuelve a construir Pages.

### Cambiar el contacto público

En **Administración → Sitio web → Contacto de la tienda pública** puedes editar
el WhatsApp, el texto de la dirección y el enlace de Google Maps. Para habilitar
**Publicar contacto**, configura `HORNO_PAGES_CONTACT_TOKEN` en el entorno del
servidor con un token de GitHub de permisos detallados, limitado a El-Horno y
con acceso de lectura y escritura a **Contents**. El token se usa solo en el
servidor. El panel modifica `docs/contact.json` en `main` y Pages publica el cambio.
Sin esa conexión, **Descargar configuración** genera el archivo para subirlo
a GitHub desde una cuenta autorizada.

Web de pedidos, punto de venta, administración y reparto con servidor Python y base SQLite en esta PC. No necesita instalar paquetes de Python ni servicios de base de datos adicionales.

Actualización del 17 de noviembre: reglas y seis skills de desarrollo, dinero decimal,
recuperación de ticket tras fallos de conexión y bloqueo de acciones de reparto sin red.
Detalle y próximos pasos en [Avances](docs/AVANCES-2026-11-17.md).
FastAPI y Expo están documentados como destino de migración, todavía no implementados.

## Abrir

- En esta PC: http://localhost:8000/
- Usa [Acceso del personal](https://mnooker.github.io/El-Horno/acceso/) para abrir los módulos con la IP o el dominio del servidor.
- Desde otro dispositivo en la misma red Wi-Fi: `http://<IP-de-tu-equipo>:8000/` (arranca con `HORNO_HOST=0.0.0.0` si hace falta).
- Personal: agrega `/personal.html` a la dirección del servidor. Elige el perfil y
  el sistema abre su módulo. Administración puede navegar entre los tres.
- Los accesos directos a `/pos.html`, `/admin.html` y `/repartidor.html` siguen
  funcionando y piden sesión si es necesario.

La IP de la PC puede cambiar al reconectarse al router. La PC debe estar encendida y conectada a la misma red. Si un dispositivo no conecta, revisar primero aislamiento Wi-Fi y firewall; no se configuró acceso por Internet ni se abrieron puertos en el router.

## Accesos

Las claves generadas de los perfiles `admin`, `caja` y `repartidor1`…`repartidor5` (una por repartidor) están en `data/accesos.json`, accesible únicamente desde el sistema de archivos de la PC. Ese archivo y la base de datos están bloqueados por el servidor web. Elegir el perfil correspondiente en el formulario de acceso. Administración puede abrir todos los módulos.

Las sesiones duran 12 horas y se invalidan cuando se reinicia el servidor. Hay 5 repartidores; cada uno ve y mueve solo sus entregas. Si existía una clave única `repartidor`, pasa a `repartidor1` al arrancar.

## Servidor

Ya está instalado y habilitado como servicio **de usuario**, por lo que arranca al iniciar tu sesión de Linux:

```sh
systemctl --user status el-horno.service
systemctl --user restart el-horno.service
systemctl --user stop el-horno.service
journalctl --user -u el-horno.service -n 50
```

El servicio se define en `~/.config/systemd/user/el-horno.service`.

Para iniciarlo manualmente, detener primero el servicio para liberar el puerto, entrar a esta carpeta y ejecutar:

```sh
python server.py --port 8000
```

El código del servidor está en `server.py` (HTTP) y un módulo por dominio: `core`, `database`, `sessions`, `staff`, `attendance`, `prepayroll`, `cash` y `orders`; se inicia siempre con `python server.py`.

`python serve.py` conserva el acceso al mismo servidor. Se escucha en todas las interfaces de red para permitir dispositivos de la LAN. Esta configuración HTTP es para una red local de confianza. La publicación por Internet requiere HTTPS y una configuración de despliegue adicional.

## Actualizaciones automáticas

Desde cualquier carpeta del equipo Linux, usa la cuenta que ejecuta El Horno:

```sh
actualizador=$(mktemp -d) &&
git clone --depth 1 https://github.com/MNooker/El-Horno.git "$actualizador" &&
bash "$actualizador/scripts/enable_updates.sh"
```

El instalador consulta la carpeta de trabajo de `el-horno.service`, verifica el
repositorio activo y ejecuta la primera actualización antes de activar el temporizador.
La copia temporal sirve solo para arrancar el instalador. Si la instalación fue
copiada por un `instalar.sh` y tiene una portada o rutas propias, revisa ese
instalador antes de sustituir archivos. Si la base activa está fuera de
`data/`, configura su `HORNO_DATA_DIR` tanto en la primera ejecución como en la
unidad actualizadora.

Cada cinco minutos el temporizador comprueba `main`. Si encuentra una versión
nueva, valida el código en un directorio temporal, respalda SQLite y actualiza
el checkout antes de reiniciar el servidor. Los cambios locales o una rama
divergente detienen la actualización. Los reinicios pueden cerrar las sesiones
del personal. Cuando la actualización termina, basta refrescar el navegador.

Comprueba el temporizador con `systemctl --user list-timers el-horno-update.timer`
y sus resultados con `journalctl --user -u el-horno-update.service -n 50`.

## Flujos

1. El cliente elige productos, cantidad, recoger o domicilio, nombre, teléfono y horario.
2. El servidor valida precios, existencia y anticipación; crea el folio y descuenta las piezas en una transacción SQLite.
3. Administración pasa el pedido de recibido a preparación y listo. Solo administración puede cancelarlo antes de la ruta y devolver las piezas una sola vez.
4. Para recoger, administración confirma cobro y entrega. Para domicilio, el repartidor acepta, recoge y confirma cobro y entrega. Puede abrir navegación o llamar al cliente.
5. El cliente consulta el estado con folio y teléfono. Las pantallas del personal consultan cambios cada dos segundos.
6. Caja registra ventas en efectivo con cambio, o cobros hechos manualmente con una terminal; ofrece ticket imprimible.
7. Administración gestiona existencias, precios, productos nuevos, textos del sitio y tarifas; muestra ventas completadas, favoritos, gráfico semanal y exportación CSV.

El servidor impide existencias negativas, cobros en efectivo insuficientes, cambios de estado repetidos y duplicados al reintentar un mismo pedido. La venta de una última pieza desde dos clientes se resuelve dentro de una transacción.

## Personal, turnos y nómina

En **Administración → Personal**, da de alta empleados de producción o crea
cuentas individuales con acceso a Caja, Reparto o Administración. El personal
con cuenta entra por `/personal.html` y elige **Cuenta individual**. Dar de baja
a un empleado desactiva el acceso y conserva sus registros.

Asigna turnos con fecha y hora de entrada y salida. En Nómina, registra el
periodo, el sueldo bruto y las deducciones en MXN. El panel muestra el neto y
permite registrar un pago después de realizarlo. Es un registro interno sin
cálculo fiscal, timbrado de CFDI ni envío de pagos.

SQLite añade las tablas de personal al iniciar. Antes de actualizar una
instalación activa, ejecuta `python backup.py` y conserva la copia junto con
los accesos. Los turnos y la nómina quedan incluidos en las copias siguientes.

## Base y respaldo

- Base: `data/elhorno.sqlite3`.
- Tablas: `settings`, `products`, `orders`, `meta`.
- Los pedidos conservan una copia del nombre y precio de los artículos vendidos.
- Los archivos SQLite auxiliares `-wal` y `-shm` son normales mientras el servidor está abierto.
- La base se inicializa solo si está vacía y conserva los datos al reiniciar.
- Los datos anteriores de localStorage permanecen en el navegador; no se borran ni se importan automáticamente.

Para hacer un respaldo consistente incluso mientras el servidor está activo:

```sh
python backup.py
```

La copia queda en `data/backups/`. Guardar también `data/accesos.json` de forma privada. No sustituir una base activa con una copia mientras el servidor esté funcionando.

## Base de datos en Turso (opcional)

Con `TURSO_DATABASE_URL` y `TURSO_AUTH_TOKEN` la app guarda en Turso (libSQL en la nube) en lugar de `data/elhorno.sqlite3`; sin ellas todo sigue igual. Cada acción viaja por internet: si se cae la conexión, tienda y caja responden "No se pudo guardar" hasta que vuelva. `data/accesos.json` se queda en la PC.

Migración sin perder datos, en la PC del servidor:

```sh
curl -sSfL https://get.tur.so/install.sh | bash   # CLI de Turso
turso auth login                                   # con la cuenta del negocio
systemctl --user stop el-horno el-horno-update.timer
python backup.py                                   # imprime la ruta de la copia: úsala como COPIA
python -c "import sqlite3,sys; sqlite3.connect(sys.argv[1]).execute('PRAGMA journal_mode=WAL')" COPIA
turso db create el-horno --from-file COPIA
mkdir -p ~/.config/el-horno
(umask 077; { echo "TURSO_DATABASE_URL=$(turso db show el-horno --url)"; echo "TURSO_AUTH_TOKEN=$(turso db tokens create el-horno)"; } > ~/.config/el-horno/turso.env)
python -m venv ~/.local/share/el-horno/venv && ~/.local/share/el-horno/venv/bin/pip install libsql
(set -a; . ~/.config/el-horno/turso.env; ~/.local/share/el-horno/venv/bin/python backup.py)   # exporta desde Turso: DESDE_TURSO
python -c "import sqlite3,sys; [print(f, sqlite3.connect(f).execute('SELECT count(*) FROM orders').fetchone()[0]) for f in sys.argv[1:]]" COPIA DESDE_TURSO
mkdir -p ~/.config/systemd/user/el-horno.service.d && cp deploy/el-horno-turso.conf ~/.config/systemd/user/el-horno.service.d/turso.conf
systemctl --user daemon-reload && systemctl --user start el-horno el-horno-update.timer
```

Los dos conteos de pedidos deben ser iguales antes de arrancar. `data/elhorno.sqlite3` queda intacta como copia previa. Para volver a SQLite local: borra `turso.conf`, `daemon-reload` y reinicia; lo guardado en Turso se trae con el respaldo exportado, que reemplaza la base con el servicio detenido.

Con `turso.env` cargado, `python backup.py` exporta Turso a `data/backups/`; el actualizador lo hace solo antes de cada actualización. Las pruebas nunca usan esas credenciales: `test_turso.py` solo corre contra un servidor local (`turso dev --port 8090` y `TURSO_TEST_URL=http://127.0.0.1:8090`).

## Material de ejemplo y límites

Se conservaron 16 productos y tres pedidos de ejemplo iniciales, marcados como tales y excluidos de ventas y ganancias. Los precios, dirección, teléfono, horarios, reseñas y textos legales iniciales son de demostración; personalizarlos antes de atender clientes. Las imágenes y el logo se extrajeron del HTML proporcionado y se usan como ilustraciones.

En los pedidos web, el cliente puede pagar en efectivo o por transferencia bancaria. Para transferir, solicita los datos bancarios por WhatsApp con el folio del pedido. El personal verifica el abono y confirma el pago al entregar. Tarjeta en caja es únicamente el registro de un cobro realizado fuera del sistema. La navegación abre Google Maps; no hay seguimiento GPS de la ubicación del repartidor.

## Verificación

```sh
python check.py
```

31 pruebas del servidor sobre datos temporales y 8 del cliente con red simulada, más sintaxis JS y JSON-LD. La verificación requiere Python y Node; no instala paquetes. Incluye pedidos, entrega, cancelaciones, permisos, dinero decimal, concurrencia, persistencia, privacidad y recuperación ante fallos de red. El detalle de la revisión actual está en el informe de avances. Las pruebas de navegador usan una base separada y no añaden ventas a la base principal.

## Revisión responsive y app de reparto

Reparto tiene interfaz propia con navegación inferior, disponibilidad, ofertas, entrega activa, confirmación explícita de cobro, ganancias, historial y cuenta. No representa seguimiento GPS: la navegación se abre en Maps. Caja ofrece ticket desplegable desde una barra inferior en móvil. Se midieron las cuatro rutas a 320, 390, 768 y 1440 px sin desbordamiento horizontal, y se probaron entrega y cobro móvil sobre la base de pruebas.

## Dirección visual: El ritual del pan

Rediseño editorial con Plus Jakarta Sans y Cormorant Garamond locales, tarjetas con superficies anidadas y acentos terracota/cacao. La landing organiza selección, oficio, formas de pedir, visita, preguntas y cierre; se retiraron reseñas ficticias. Las operaciones mantienen la interfaz de caja, panel de administración y app de reparto. Detalles y licencias: ASSETS.md.

GSAP y ScrollTrigger presentan la landing; Lenis es el único motor de scroll suave y no se activa con puntero táctil o movimiento reducido. Diálogos nativos con transiciones cortas y respuesta inmediata al teclado. Sin Three.js.

Validación de esta revisión: las cuatro rutas a 320, 390, 768 y 1440 px sin desbordamiento; detalle, bolsa y venta móvil de $38 con $100 recibidos y $62 de cambio; 27 pruebas del servidor. El navegador de pruebas dejó de responder durante la comprobación final de movimiento reducido y sin JavaScript; esa comprobación visual no se dio por completada. Los datos principales no se usaron para las operaciones de prueba.


## Calidad y QA (opcional)

- `python check.py`: pruebas del servidor, del cliente (Node) y sintaxis, siempre sobre una base temporal.
- `python scripts/qa_visual.py` y `python scripts/qa_flows.py`: capturas, axe y flujos de punta a punta con Playwright (no es dependencia del proyecto).
- Scripts de página en `assets/pages/`; capa final de estilos en `ux.css`.
- `HORNO_SECURE=1` activa cookies `Secure` y HSTS detrás de HTTPS.
- Límites: 3 pedidos activos por teléfono, 60 piezas por pedido web, caducidad de pedidos sin atender a los 30 min.
- Respaldos: `python backup.py` (conserva 14, ver `HORNO_BACKUP_KEEP`).

## HTTPS y proxy inverso

Ejemplos listos en `deploy/` (`Caddyfile`, `nginx.conf`, `el-horno.service`). Detrás de un proxy, arranca con
`HORNO_HOST=127.0.0.1 HORNO_SECURE=1 HORNO_TRUSTED_PROXY=1`: así solo el proxy local es alcanzable, las cookies son `Secure`
y los límites de intentos usan la IP real del cliente (`X-Forwarded-For`, solo si la petición viene de 127.0.0.1).
Los ejemplos usan `tienda.elhornopanaderia.com.mx`: el dominio `elhornopanaderia.com.mx` ya tiene su sitio actual, así que El Horno va en el subdominio `tienda.`, con un registro DNS `A` hacia la IP pública del equipo (o `CNAME` si usas un túnel). No se probó contra el dominio real.
