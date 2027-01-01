# Progreso — investments

**Última actualización:** 31/12/2026

**Hecho:** análisis funcional (FRD), diseño de la etapa 1, política de seguridad y, de la etapa 1:
- **Paso 1** (aprobado): estructura, permisos, maestros y herencia de parámetros.
- **Paso 2** (aprobado): operaciones, pools, lotes y libro, con pruebas de costo.
- **Paso 3** (aprobado): productos, facturas, notas de crédito, asientos, conciliación y analítica.
- **Paso 4** (aprobado): vista de posición, consulta a una fecha y pantallas.
- **Paso 5** (aprobado): carga inicial por Excel. Falta la prueba en staging.

**Etapa 2** (`19.0.1.10.0`), pasos 1 a 7 desarrollados: precios; MEP y CCL; posición a valor de mercado y en cuatro monedas; valuación contable y venta sobre valor contable; FCI; dividendos y splits; cambio de método o alcance del costo.

**Etapa 3** (`docs/etapa-3-diseno.md`, aprobado): paso 1, dólar por instrumento, desarrollado (`19.0.1.11.0`). Paso 2, esperar el cierre y resultado en dólares, desarrollado (`19.0.1.12.0`). Paso 3, índices UVA y CER, desarrollado (`19.0.1.13.0`). Paso 4, plazo fijo tradicional, desarrollado: módulo nuevo `investment_term_deposit` (`19.0.1.0.0`) y puntos de extensión en la base (`19.0.1.14.0`). La misma versión de la base separa acciones argentinas y del exterior, y muestra en cada tipo los valores que hereda.

**Catálogo de mercado** (`19.0.1.15.0`): desarrollado. 73 acciones, 420 CEDEARs y 4.348 fondos de 61 sociedades gerentes, en `data/investment.market.catalog.csv`. La lista inicial es del 23/12/2026; los nuevos se buscan con un botón.

**Paso 5** (aprobado, en curso): parte 1, inversiones previas, desarrollada (base `19.0.1.16.0`, plazos fijos `19.0.1.1.0`): valor contable en la carga inicial, y plazos fijos vigentes de a uno o por Excel.

Parte 2, plazo fijo UVA, desarrollada (base `19.0.1.17.0`, plazos fijos `19.0.1.2.0`): ajuste e interés por separado, también en la carga inicial y el Excel.

Parte 3, precancelación de UVA, desarrollada (plazos fijos `19.0.1.3.0`).

Parte 4, renovación, desarrollada (plazos fijos `19.0.1.4.0`). Con esto termina el paso 5.

Paso 6, instructivo, terminado: hojas nuevas de dólar y de espera del cierre, índices y repaso general (22 hojas).

**Siguiente:** paso 7, diseño de bonos, escrito en `docs/etapa-3-bonos-diseno.md`. Aprobado el 30/12/2026. Paso 1 de bonos, cambios en la base, desarrollado (base `19.0.1.18.0`, plazos fijos `19.0.1.5.0`, se actualizan juntos). Paso 2, bono y cronograma, desarrollado: módulo nuevo `investment_bond` (`19.0.1.0.0`) y base `19.0.1.19.0`. Paso 3, cobros, desarrollado (base `19.0.1.20.0`, bonos `19.0.1.1.0`). Sigue el paso 4 (costo amortizado). La prueba en staging (cliente zinapsia, rama `staging`) la hace el usuario más adelante, con todo junto.

**Criterios contables** (base `19.0.1.21.0`, plazos fijos `19.0.1.6.0`, se actualizan juntos): diario de cargos y contrapartida de carga inicial en Ajustes, diario de cargos por cuenta en entidad, y retenciones en su propio documento.

**Instructivo:** `docs/knowledge_inversiones_financieras.zip`, para importar en Knowledge con `knowledge_transfer`. Guía visual, guía del implementador, guía del usuario y guía por instrumento y criterios de funcionamiento (35 hojas). Los textos están en `docs/knowledge/articles/` y las imágenes, de una empresa ficticia, en `docs/knowledge/images/`; se arma con `python3 docs/knowledge/build_knowledge_zip.py`. Actualizarlo con cada cambio funcional. La hoja contable detalla cuentas, diarios, productos y perfiles.

**Paso 6 de bonos, bonos previos** (base `19.0.1.22.0`, bonos `19.0.1.2.0`, se actualizan juntos), desarrollado: costo original o restante, pagos anteriores y en curso, y columna nueva en el Excel. Se hizo antes que el calendario y los pasos 4 y 5.

**Calendario** (módulo nuevo `investment_portfolio_calendar` `19.0.1.0.0`, base `19.0.1.23.0`, plazos fijos `19.0.1.7.0`, bonos `19.0.1.3.0`, se actualizan juntos), desarrollado: eventos privados con alarma para las personas elegidas en Ajustes. En una base que ya tiene Inversiones y Calendario, después de actualizar hay que instalarlo desde Aplicaciones.

**Paso 4 de bonos, costo amortizado** (base `19.0.1.24.0`, bonos `19.0.1.4.0`, se actualizan juntos), desarrollado: tasa efectiva, interés en la valuación y antes de cada operación, cobros, moneda extranjera y carga inicial. Sin desvalorización. Hoja nueva en el instructivo.

**Cantidades grandes** (base `19.0.1.25.0`, bonos `19.0.1.5.0`, se actualizan juntos), corregido: redondeo exacto desde 100 millones de unidades.

**Paso 5 de bonos, CER, parte A** (base `19.0.1.26.0`, bonos `19.0.1.6.0`, se actualizan juntos), desarrollado: feriados, datos del ajuste, coeficiente y cobros a valor razonable.

**Revisión del código** (base `19.0.1.26.1`, plazos fijos `19.0.1.7.1`, bonos `19.0.1.6.1`, se actualizan juntos): código repetido llevado a la base, archivos grandes divididos y más pruebas. Detalle en `docs/DECISIONS.md`.

**Paso 5 de bonos, CER, parte B** (base `19.0.1.27.0`, bonos `19.0.1.7.0`, se actualizan juntos), desarrollado: costo amortizado con tasa real, ajuste e interés por separado, carga inicial, posición e instructivo.

**Fuentes públicas y catálogo editable** (base `19.0.1.28.0`, bonos `19.0.1.8.1`, se actualizan juntos), desarrollado: UVA y CER del BCRA con tarea diaria, feriados, búsqueda de instrumentos nuevos y edición del catálogo. Detalle en `docs/DECISIONS.md`.

**Paso 7 de bonos, catálogo** (base `19.0.1.29.0`, bonos `19.0.1.9.0`, se actualizan juntos), desarrollado: bonos y letras nacionales de la Secretaría de Finanzas. Detalle en `docs/DECISIONS.md`.

**Siguiente:** etapa 4, conectores con brokers (falta decidir con cuáles empezar).

**Pendientes**
- Los criterios contables están decididos (`docs/DECISIONS.md`, 31/12/2026). El contador de cada cliente revisa las cuentas antes de producción.

**Cómo retomar:** leer `CLAUDE.md`, `docs/etapa-3-diseno.md`, `docs/etapa-3-bonos-diseno.md` y `docs/DECISIONS.md`.

**Bases locales de prueba:** `inv_e1_base` (solo `account`) e `inv_e1_ar` (`l10n_ar` y contabilidad Enterprise). Datos inventados, descartables.

**Prueba de concurrencia:** graba datos y no se pueden borrar, por eso no corre con las demás. Solo en una base descartable: `--test-tags investment_concurrency`.
