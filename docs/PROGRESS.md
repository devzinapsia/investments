# Progreso — investments

**Última actualización:** 25/12/2026

**Hecho:** análisis funcional (FRD), diseño de la etapa 1, política de seguridad y, de la etapa 1:
- **Paso 1** (aprobado): estructura, permisos, maestros y herencia de parámetros.
- **Paso 2** (aprobado): operaciones, pools, lotes y libro, con pruebas de costo.
- **Paso 3** (aprobado): productos, facturas, notas de crédito, asientos, conciliación y analítica.
- **Paso 4** (aprobado): vista de posición, consulta a una fecha y pantallas.
- **Paso 5** (aprobado): carga inicial por Excel. Falta la prueba en staging.

**Siguiente:** prueba de la etapa 1 en staging (cliente zinapsia, rama `staging`) y diseño de la etapa 2. Presentar el plan y esperar el OK.

**Pendientes**
- Validar con el contador el tratamiento de los cargos (`DECISIONS.md`, paso 2) y su comprobante (D-01).
- Etapa 2: selector de moneda de la posición (pesos, dólar oficial, MEP, CCL), pedido como prioridad.

**Cómo retomar:** leer `CLAUDE.md`, `docs/etapa-1-diseno.md` (sección 10) y `docs/DECISIONS.md`.

**Bases locales de prueba:** `inv_e1_base` (solo `account`) e `inv_e1_ar` (`l10n_ar` y contabilidad Enterprise). Datos inventados, descartables.

**Prueba de concurrencia:** graba datos y no se pueden borrar, por eso no corre con las demás. Solo en una base descartable: `--test-tags investment_concurrency`.
