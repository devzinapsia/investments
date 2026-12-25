# Progreso — investments

**Última actualización:** 25/12/2026

**Hecho:** análisis funcional (FRD), diseño de la etapa 1, política de seguridad y, de la etapa 1:
- **Paso 1** (aprobado): estructura, permisos, maestros y herencia de parámetros.
- **Paso 2** (falta aprobación): operaciones, pools, lotes y libro, con pruebas de costo.

**Siguiente:** etapa 1, paso 3: productos, facturas, notas de crédito, asiento de resultado y conciliación. Presentar el plan y esperar el OK.

**Pendientes para el paso 3**
- Campos de producto en perfil, tipo e instrumento; producto e impuestos en los cargos.
- Aviso de cuenta puente y modelo de conciliación faltantes.
- E1-01 y E1-02 con facturas e IVA, E1-10 con el mayor, y E1-14 a E1-18.
- Volver a validar que el diario del activo no use documentos fiscales al crear cada factura.
- Permiso del Operador para registrar pagos.
- Validar con el contador el tratamiento de los cargos (`DECISIONS.md`, paso 2).
- Las operaciones confirmadas con el paso 2 no tienen documentos: no usarlo con datos reales antes del paso 3.

**Cómo retomar:** leer `CLAUDE.md`, `docs/etapa-1-diseno.md` (sección 10) y `docs/DECISIONS.md`.

**Bases locales de prueba:** `inv_e1_base` (solo `account`) e `inv_e1_ar` (`l10n_ar` y contabilidad Enterprise). Datos inventados, descartables.

**Prueba de concurrencia:** graba datos y no se pueden borrar, por eso no corre con las demás. Solo en una base descartable: `--test-tags investment_concurrency`.
