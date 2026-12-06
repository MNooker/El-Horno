# 🥐 El Horno

Sistema completo para una panadería: **tienda web**, **caja (punto de venta)**, **administración** y **app de reparto**, con un servidor Python y una base SQLite. Sin dependencias: solo la biblioteca estándar de Python.

[Demo pública](https://mnooker.github.io/El-Horno/) (datos de ejemplo, no guarda pedidos) · [Cambios](CHANGELOG.md) · [Activos y licencias](ASSETS.md)

## Qué incluye

| Módulo | Ruta | Para quién |
|---|---|---|
| Tienda | `/` | Clientes: piden para recoger o a domicilio y siguen su pedido con folio y teléfono |
| Caja | `/pos.html` | Mostrador: ventas en efectivo con cambio, cobros con terminal, ticket imprimible |
| Administración | `/admin.html` | Dueño: pedidos, existencias, precios, productos, textos del sitio, ventas y CSV |
| Reparto | `/repartidor.html` | Hasta 5 repartidores, cada uno con su clave y sus propias entregas |

**Separación real entre perfiles.** Cada rol recibe del servidor solo los datos que necesita: caja ve solo sus ventas, reparto ve ofertas sin nombre ni teléfono del cliente, y las acciones se validan en el servidor, no en el navegador.

## Inicio rápido

Requiere Python 3.11+ (probado con 3.13). Node solo para las pruebas del cliente.

```sh
python server.py            # http://localhost:8000
```

Al primer arranque se crea `data/accesos.json` con una clave por perfil (`admin`, `caja`, `repartidor1`…`repartidor5`). Ese archivo y la base de datos nunca se sirven por HTTP; guárdalos de forma privada.

Variables de entorno:

| Variable | Efecto | Por defecto |
|---|---|---|
| `HORNO_HOST` / `HORNO_PORT` | Dirección y puerto | `0.0.0.0` / `8000` |
| `HORNO_DATA_DIR` | Carpeta de datos (úsala para pruebas) | `./data` |
| `HORNO_SECURE=1` | Cookies `Secure` y HSTS (detrás de HTTPS) | desactivado |
| `HORNO_TRUSTED_PROXY=1` | Usa `X-Forwarded-For` si viene de 127.0.0.1 | desactivado |
| `HORNO_BACKUP_KEEP` | Respaldos que conserva `backup.py` | `14` |

Desde otro dispositivo de la red: `http://<IP-de-tu-equipo>:8000/`. Revisa firewall y aislamiento Wi-Fi si no conecta. Esa configuración HTTP es para una red local de confianza.

### Como servicio (systemd de usuario)

```sh
systemctl --user enable --now el-horno.service
systemctl --user status el-horno.service
journalctl --user -u el-horno.service -n 50
```

Hay una plantilla en `deploy/el-horno.service`.

## Cómo funciona un pedido

1. El cliente elige productos, entrega y horario. El servidor valida precios, existencias y anticipación, crea el folio y descuenta piezas en una sola transacción.
2. Administración lo pasa a *preparación* y *listo*. Solo administración cancela (con motivo) y devuelve las piezas una vez.
3. **Recoger:** administración confirma cobro y entrega. **Domicilio:** un repartidor acepta, recoge y confirma el cobro.
4. El cliente consulta el estado con folio y teléfono; el personal ve los cambios en segundos.

Garantías: sin existencias negativas, sin cambios de estado repetidos, sin duplicados al reintentar un pedido y dinero con `Decimal`. Dos clientes comprando la última pieza se resuelve dentro de una transacción.

## Seguridad

- CSP estricta (`script-src 'self'`), páginas del personal con `noindex` y lista blanca de archivos estáticos.
- Sesiones de 12 h, límites de intentos de acceso, 3 pedidos activos por teléfono y 60 piezas por pedido web; los pedidos sin atender caducan a los 30 min.
- Bitácora de auditoría dentro de cada pedido.
- Los pagos en línea son **simulados**: no hay pasarela; elegir pago online no marca el pedido como pagado.

### HTTPS y proxy inverso

En `deploy/` hay ejemplos de `Caddyfile` y `nginx.conf`. Detrás de un proxy:

```sh
HORNO_HOST=127.0.0.1 HORNO_SECURE=1 HORNO_TRUSTED_PROXY=1 python server.py
```

Cambia `tienda.example.com` por tu dominio. No se probó con un dominio real.

## Datos y respaldo

Base `data/elhorno.sqlite3` (tablas `settings`, `products`, `orders`, `meta`); se inicializa solo si está vacía. Los pedidos guardan copia del nombre y precio vendidos.

```sh
python backup.py     # copia consistente con el servidor en marcha
```

Deja la copia en `data/backups/` (verifica integridad, rota las últimas 14 y respalda `accesos.json`). No reemplaces una base activa mientras el servidor corre.

Los productos, precios, dirección, teléfono, horarios y textos legales iniciales son de **demostración**: personalízalos antes de atender clientes.

## Desarrollo y pruebas

```sh
python check.py      # 27 pruebas del servidor + 8 del cliente + sintaxis, sobre base temporal
```

QA opcional con Playwright (no es dependencia del proyecto): `scripts/qa_visual.py` (capturas, axe y desbordamiento a varios anchos) y `scripts/qa_flows.py` (compra, administración, caja y aislamiento de punta a punta).

```
server.py        servidor y reglas de negocio     store.js        cliente compartido
assets/pages/    script de cada página            ux.css          capa final de estilos
deploy/          proxy y servicio                 scripts/        QA y generador de la demo
docs/            demo estática (build_pages.py)   AGENTS.md       reglas para agentes
```

Reglas del repo (ver `AGENTS.md`): solo biblioteca estándar, dinero con `Decimal`, pruebas siempre con `HORNO_DATA_DIR` temporal y accesibilidad (teclado, foco, contraste, movimiento reducido).

## Diseño

Dirección editorial «El ritual del pan»: Plus Jakarta Sans y Cormorant Garamond locales, acentos terracota y cacao, GSAP/ScrollTrigger y Lenis (desactivado con puntero táctil o movimiento reducido). Texto mínimo de 12 px y contraste revisado con axe.

## Límites conocidos

Un solo servidor y una sola sucursal; no hay seguimiento GPS (la navegación abre Google Maps); los repartidores son 5 perfiles fijos, sin tabla de usuarios. FastAPI y Expo están documentados como destino de migración, no implementados.
