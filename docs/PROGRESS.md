# Progreso — investments

**Última actualización:** 25/12/2026

**Hecho:** análisis funcional (FRD), diseño de la etapa 1, política de seguridad y **etapa 1, paso 1**: módulo `investment_portfolio` con estructura, permisos, maestros y herencia de parámetros, con sus pruebas. Aprobado.

**Siguiente:** etapa 1, paso 2: operaciones, pools, lotes y libro, con pruebas de costo. Antes, resolver D-07.

**Pendientes que dejó el paso 1**
- Paso 2: prueba E1-13. Los pools deben usar `_get_effective_parameter()` del instrumento.
- Paso 3: campos de producto, aviso de cuenta puente, resto de E1-17, permiso del Operador para registrar pagos y volver a validar que el diario del activo no use documentos fiscales al crear cada factura.

**Cómo retomar:** leer `CLAUDE.md`, `docs/etapa-1-diseno.md` (sección 10) y `docs/DECISIONS.md`.

**Bases locales de prueba:** `inv_e1_base` (solo `account`) e `inv_e1_ar` (`l10n_ar` y contabilidad Enterprise). Datos inventados, descartables.
