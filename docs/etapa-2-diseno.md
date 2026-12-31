# Etapa 2: precios y valuación

Estado: **aprobado para desarrollo** (25/12/2026), pasos 1 a 7. El contador todavía no validó los asientos. Reglas funcionales en `docs/FRD_Inversiones_Odoo19_v1.md`; reglas de desarrollo en `CLAUDE.md`. Todo va en `investment_portfolio`, que sigue dependiendo solo de `account`.

## 1. Alcance

**Incluye:** precios manuales y por Excel; dólar MEP y CCL; valor de mercado y ganancia en la posición; selector de moneda; asiento de resultado por tenencia; FCI; dividendos y splits; asistente para cambiar método o alcance del costo (D-07).

**Queda afuera:**
- Precios automáticos y valuación programada: etapa 4, con los conectores. Sin precios automáticos, una tarea programada solo generaría avisos.
- Usar MEP o CCL en el balance: depende de D-02. En esta etapa la contabilidad usa solo el dólar oficial, así que UAT-11 queda pendiente.
- Plazos fijos y bonos (etapa 3), costo fiscal e inflación (etapa 5).

## 2. Modelos

### `investment.price`
| Campo | Nota |
|---|---|
| `listing_id` | Especie. Da la moneda y el instrumento |
| `date`, `price` | Mayor que cero. Se expresa según `price_base` del instrumento |
| `source` | Manual o Excel. Los conectores agregan opciones |
| `company_id` | La del instrumento. Vacía si el instrumento es compartido |

Único por especie, fecha y fuente. Si hay varias fuentes el mismo día, gana la manual. Un precio usado en una valuación confirmada no se cambia ni se borra hasta revertirla.

Todo instrumento necesita al menos una especie: se crea sola con el ticker y la moneda principal. La migración la crea en los que no tienen.

### `investment.fx.rate`
Compañía, fecha, tipo (MEP o CCL), cotización y fuente (manual, Excel o calculada). Único por compañía, fecha, tipo y fuente. Nunca escribe en `res.currency.rate`. El oficial se lee de Odoo.

Cálculo opcional con un bono de referencia: `MEP = especie en pesos / especie D`, `CCL = especie en pesos / especie C`, con precios de la misma fecha. Se guardan los dos precios usados.

### `investment.valuation` y `investment.valuation.line`
Corrida por compañía y fecha. Estados: borrador, confirmada, revertida. Cada línea corresponde a un pool y guarda copia de cantidad, precio, fecha y fuente del precio, tipo de cambio, valor anterior, valor nuevo, resultado por precio y resultado por cambio.

### Cambios en los modelos actuales
| Modelo | Cambio |
|---|---|
| `investment.ledger` | Ajuste por tenencia en pesos y en moneda original. El movimiento viene de una operación o de una valuación |
| `investment.cost.pool` | Ajuste acumulado. Valor contable = costo + ajuste |
| `investment.lot` | Ajuste acumulado del lote |
| `investment.operation` | Tipos `dividend` y `split`; importe exacto también en suscripciones |
| `investment.instrument` | Especie de valuación, opcional |
| `investment.accounting.profile` | Cuentas opcionales de dividendos |
| Parámetros | Antigüedad máxima del precio, en días (inicial 5). Confirmación de la valuación: manual o automática (inicial manual) |

## 3. Reglas de precio

1. Se usa el último precio con fecha igual o anterior a la consultada, dentro de la antigüedad máxima. Siempre se muestra su fecha y su fuente.
2. Si no hay precio válido, el valor queda **vacío** y la línea se marca. Nunca cero.
3. Especie: la elegida en el instrumento; si no hay, la que cotiza en pesos; si no, la de la moneda principal. No se cambia de especie en silencio.
4. Un precio anterior a un split no sirve para valuar después del split.
5. Lo mismo vale para MEP y CCL: si faltan, no se reemplazan por el oficial.

## 4. Pantallas

- **Precios** (menú nuevo): lista editable por fecha, "Importar precios" y "Dólar MEP y CCL".
- **Posición:** se agregan valor contable, valor de mercado, ganancia, % de rendimiento, y fecha y fuente del precio. El % de cartera pasa a calcularse sobre valor de mercado. Si falta algún precio, los totales afectados quedan vacíos y un aviso dice qué instrumentos faltan.
- **Selector de moneda:** pesos, dólar oficial, MEP o CCL, en la posición actual y en la de una fecha.
- **Valuaciones** (menú nuevo): Calcular, Confirmar y Revertir. Muestra las líneas sin precio antes de confirmar.
- **Operaciones:** Suscripciones y rescates, Dividendos, Splits.

Los importadores reutilizan el lector de Excel de la carga inicial, que pasa a un mixin: plantilla, revisión por fila y todo o nada.

## 5. Contabilidad

### Valuación
Solo para perfiles a valor razonable. Un asiento por corrida, en el diario de resultados, con fecha de la valuación y líneas por instrumento:

| Cuenta | Debe | Haber |
|---|---|---|
| Inversiones | Variación | |
| Resultado por tenencia (ganancia) | | Resultado por precio |
| Diferencia de cambio (ganancia) | | Resultado por cambio |

Con pérdida se invierte y usa las cuentas de pérdida. Las cuentas vacías usan intereses ganados o perdidos, como hoy.

Fórmulas, con `B` valor contable en pesos, `Bm` valor contable en moneda original, `Vm` valor nuevo en esa moneda y `TC1` oficial de la fecha:

- Precio: `(Vm - Bm) * TC1`
- Cambio: `Bm * TC1 - B`

Si el costo mezcla monedas, o el precio está en otra moneda que el costo, no se separa y todo va a tenencia. Es la misma regla de las ventas.

La valuación registra solo la variación contra el valor contable. Mientras es borrador no toca el libro ni crea asientos. Las inversiones a costo o costo amortizado muestran valor de mercado, sin asiento.

### Venta después de valuar
Resultado = importe bruto menos **valor contable** de lo vendido. Como dato de gestión se muestra además la ganancia contra el costo original.

- PPP: el ajuste sale del pool en proporción a la cantidad.
- FIFO: el ajuste se lleva **por lote**. Repartirlo por cantidad daría resultados falsos cuando los lotes tienen costos distintos (caso 3).

### Orden y reversión
- Se rechazan operaciones con fecha igual o anterior a la última valuación confirmada de la tenencia.
- Solo se revierte la última valuación, y si no hay operaciones posteriores en sus tenencias. El asiento de reversión lleva la fecha de la valuación y respeta los bloqueos.
- Todas las tenencias a valor razonable entran en la corrida. Si a una le falta precio, no se puede confirmar, salvo que se la excluya con un motivo que queda registrado.

### FCI
Suscripción y rescate usan los mismos documentos que compra y venta. Tipo inicial "Fondo común de inversión", con valor de cuotaparte cada 1.000. Se carga el importe exacto y las cuotapartes; el valor de cuotaparte se controla contra ambos.

### Dividendos en efectivo
Nota de crédito de proveedor de la entidad, contra dividendos ganados, para que concilie con el cobro. Los gastos van en la factura de cargos; las retenciones, desde el 31/12/2026, en su propio documento (D-12). Controla la tenencia a la fecha de corte. El tratamiento contable lo valida el contador.

### Splits, dividendos en acciones y cambios de ratio
Una operación por instrumento que ajusta la cantidad de todas las cuentas y lotes de la compañía. Costo y valor contable no cambian. Sin asiento. Las fracciones que paga la entidad se cargan como venta.

## 6. Permisos

| Acción | Lectura | Operador | Contador | Administrador |
|---|---|---|---|---|
| Ver precios, dólares y valuaciones | Sí | Sí | Sí | Sí |
| Cargar precios y dólares | | Sí | Sí | Sí |
| Dividendos | | Sí | Sí | Sí |
| Splits | | | Sí | Sí |
| Valuar, confirmar y revertir | | | Sí | Sí |
| Cambiar método o alcance del costo | | | | Sí |

## 7. Orden de desarrollo

1. Precios: modelo, especies, carga manual y por Excel.
2. Dólares: MEP y CCL, manual, Excel y cálculo con bono de referencia.
3. Posición a valor de mercado y selector de moneda.
4. Valuación contable y venta sobre valor contable.
5. FCI.
6. Dividendos y splits.
7. Asistente para cambiar método o alcance del costo.

Los pasos 1 a 3 no generan asientos. Antes del 4 conviene la opinión del contador.

## 8. Pruebas de aceptación

Tests `test_e2_01_...`.

| # | Caso | Resultado esperado |
|---|---|---|
| 1 | 100 a 1.000; precio 1.100 | Mercado 110.000; ganancia 10.000; 10 %; sin asiento |
| 2 | Sigue: valuación confirmada y venta de 40 a 1.150 (UAT-01) | Tenencia 10.000; resultado 2.000; valor contable 66.000 |
| 3 | FIFO: 100 a 1.000 y 50 a 1.300, valuadas a 1.400; venta de 100 a 1.400 | Tenencia 45.000; resultado de venta 0; queda 70.000 |
| 4 | 10 a USD 100 (TC 1.000), valuadas a USD 110 (TC 1.200) (UAT-03) | Precio 120.000; cambio 200.000 |
| 5 | Caso 1 valuado a 1.100 y después a 1.080 | Segundo asiento: pérdida de 2.000 |
| 6 | Sin precio, o precio de 6 días con máximo de 5 | Valor vacío; la valuación no se confirma |
| 7 | FCI: 50.000 cuotapartes a 2.500 cada 1.000 (UAT-05) | 125.000 |
| 8 | Split 2 por 1 sobre 100 a 1.000 | 200 unidades; costo 100.000; sin asiento |
| 9 | Precio de 1.000 anterior al split del caso 8 | No se usa para valuar después |
| 10 | Dividendo de 50 por acción sobre 100 | Nota de crédito de 5.000 |
| 11 | Cargar MEP y CCL (UAT-12) | Una factura en USD no cambia |
| 12 | Compra de 100.000 con MEP 1.000; hoy vale 150.000 con MEP 1.200 | En MEP: costo 100, valor 125, ganancia 25 |
| 13 | Operación con fecha anterior a la valuación; revertir con una venta posterior | Rechazadas |
| 14 | Revertir la última valuación | Libro, pools, lotes y mayor vuelven al estado previo |

Después de cada caso: cuenta de Inversiones = costo más ajustes de los pools = libro.

## 9. Decisiones

**Aprobadas por Zinapsia (25/12/2026)**
1. Costo en dólares: al tipo de cambio **de cada compra** (caso 12), no al actual. Muestra lo ganado en dólares. Necesita MEP o CCL de esas fechas; si faltan, el costo queda vacío y se avisa.
2. Ajuste por lote en FIFO.
3. Contabilidad solo con dólar oficial hasta resolver D-02.
4. Valuación manual en esta etapa; la programada va con los conectores.
5. Precios compartidos entre compañías si el instrumento es compartido.
6. No confirmar una valuación con precios faltantes, salvo exclusión con motivo.

**A validar con el contador antes del paso 4**
- Asiento de valuación y separación entre precio y cambio.
- Resultado de venta sobre valor contable.
- Dividendos con nota de crédito, y sus retenciones.
- D-01 y D-02.
