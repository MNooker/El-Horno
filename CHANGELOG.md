# Cambios

## Revisión de seguridad, separación y UX
- Servidor tipado con vistas por rol (admin/caja/repartidor/público), bitácora de auditoría, límites por teléfono, caducidad de pedidos y CSP estricta.
- Scripts de página movidos a `assets/pages/`; cliente con sondeo condicional, foco preservado y diálogos accesibles.
- `ux.css`: tipografía mínima 12 px, contraste reforzado, mosaicos de respaldo por categoría.
- QA con Playwright (`scripts/qa_visual.py`, `scripts/qa_flows.py`); respaldo con integridad y rotación.
- 5 repartidores con clave y sesión propias (aislados entre sí); migración de la clave única anterior.
- Ejemplos de proxy (`deploy/`), `HORNO_TRUSTED_PROXY`, `HORNO_HOST`, `HORNO_PORT`.
