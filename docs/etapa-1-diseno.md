# Etapa 1: módulo base `investment_portfolio`

Estado: **aprobado para desarrollo** (25/12/2026). Reglas funcionales en `docs/FRD_Inversiones_Odoo19_v1.md`; reglas de desarrollo en `CLAUDE.md`.

## 1. Alcance

**Incluye:** maestros, parámetros, carga inicial, compra, venta y transferencia de acciones y CEDEARs, en pesos o dólares; cargos; facturas de proveedor; conciliación; vista única por entidad.

**Queda para la etapa 2:** precios, valuación, FCI, dividendos, splits, cambios de ratio, MEP y CCL. Hasta entonces la vista muestra cantidad y costo, no valor de mercado. No se publica a clientes sin la etapa 2.

## 2. Idea central

Cada operación confirmada escribe en un **libro de movimientos** que solo admite altas. De ahí salen las posiciones, a hoy o a cualquier fecha. Los módulos de plazos fijos y bonos escribirán en el mismo libro, y así aparecen en la vista única sin modificarla.

```
Operación -> Libro de movimientos -> Vista de posición
          -> Pool de costo y lotes -> Costo de venta
          -> Factura o nota de crédito de proveedor -> Conciliación
```

## 3. Modelos

### `investment.instrument.type`
`name`, `code` único, `behavior` (Selection: `quantity`; los otros módulos agregan opciones) y valores por defecto de los parámetros. Datos iniciales: Acción, CEDEAR.

### `investment.instrument`
| Campo | Tipo | Nota |
|---|---|---|
| `name`, `ticker`, `isin` | Char | |
| `type_id` | Many2one | Obligatorio |
| `currency_id` | Many2one | Moneda principal |
| `price_base` | Float | 1 en acciones y CEDEARs |
| `listing_ids` | One2many | Especies: código, moneda |
| `company_id` | Many2one | Vacío = compartido entre compañías |
| `cost_method`, `cost_scope`, `profile_id` | `company_dependent` | Vacío = heredar |
| `effective_*` y `*_source` | Calculados | Valor vigente y su origen |

### `investment.account` (cuenta en la entidad)
| Campo | Nota |
|---|---|
| `partner_id` | Entidad: banco, ALyC. Es el proveedor de las facturas |
| `number`, `company_id` | |
| `journal_line_ids` | Un diario **bancario** por moneda |
| `charges_mode` | `per_operation` o `external`, si la entidad factura los cargos aparte |

En una ALyC, el diario representa el saldo de la comitente. Si el activo se compra directo desde la cuenta del banco, se usa el diario del banco y no hace falta transferir fondos.

### Producto del activo
`product.product` de tipo servicio, sin impuestos. Su cuenta de gastos es la **cuenta de Inversiones** del activo. Se define por tipo de instrumento, con excepción opcional por instrumento. Validar que la cuenta sea de activo.

### `investment.accounting.profile`
Por compañía:

- Diario de compras para activos, **sin documentos fiscales**.
- Diario de compras fiscal, para cargos.
- La base no depende de `l10n_ar`: la condición "sin documentos fiscales" (`l10n_latam_use_documents = False`) se valida solo si ese campo existe. La prueba 17 corre con `l10n_ar` instalado.
- Diario Varios, para resultados.
- Cuenta a pagar de inversiones, conciliable y separada de los proveedores comerciales.
- Productos de cargos: comisiones y derechos.
- Método de medición y contrapartida de carga inicial.
- Cuentas de resultado:

| Resultado | Ganancia | Pérdida |
|---|---|---|
| Intereses | Intereses ganados (obligatoria) | Intereses perdidos (obligatoria) |
| Venta | Opcional | Opcional |
| Tenencia (etapa 2) | Opcional | Opcional |
| Diferencia de cambio | Opcional | Opcional |

Si una opcional queda vacía, se usa la de intereses ganados o perdidos. Se sugiere completarlas para exponer cada resultado por separado.

### `investment.operation`
| Campo | Nota |
|---|---|
| `name` | Secuencia por compañía |
| `operation_type` | `opening`, `buy`, `sell`, `transfer` |
| `state` | `draft`, `confirmed`, `settled`, `cancelled` |
| `account_id`, `dest_account_id` | Destino solo en transferencias |
| `instrument_id`, `listing_id` | |
| `trade_date`, `settlement_date` | |
| `quantity`, `price`, `currency_id` | |
| `rate` | Pesos por unidad de moneda. Propone el oficial, editable |
| `gross_amount`, `charges_amount`, `net_amount` | Calculados |
| `charge_ids` | Producto, importe e impuestos |
| `external_ref` | Boleto. Único por cuenta, evita duplicados |
| `asset_move_id` | Factura o nota de crédito del activo |
| `charge_move_id` | Factura de cargos |
| `result_move_id` | Asiento de resultado, solo ventas |
| `sale_result`, `fx_result` | Solo ventas |

`settled` es automático: ocurre cuando los documentos quedan sin saldo.

Hereda `mail.thread`. Admite adjuntar el boleto.

### `investment.cost.pool`
Compañía, instrumento y cuenta (vacía si el alcance es unificado). Guarda método, cantidad y costo remanente. Se crea con la primera operación, y ahí quedan fijos método y alcance.

### `investment.lot`
Pool, operación de origen, fecha, cantidad inicial y remanente, costo en pesos, costo en moneda original, tipo de cambio. `investment.lot.consumption` registra qué venta consumió qué lote.

### `investment.ledger`
Fecha, operación, cuenta, instrumento, pool, cantidad con signo y costo con signo. Sin edición ni borrado: cancelar agrega el movimiento inverso.

## 4. Cálculo del costo de venta

1. Bloquear el pool (`FOR UPDATE`) para evitar dos ventas simultáneas.
2. Validar la cantidad disponible **en la cuenta**, con cualquier alcance.
3. Consumir lotes del más antiguo al más nuevo. Se hace también con PPP, para conservar la trazabilidad.
4. Costo contable:
   - **FIFO:** suma del costo de los lotes consumidos.
   - **PPP:** costo del pool dividido su cantidad, por la cantidad vendida.
5. Si la venta deja el pool en cero, se toma todo el costo remanente. Así no quedan centavos.

**Orden cronológico:** se rechaza una operación anterior a la última confirmada del mismo pool. Para corregir, se cancelan las posteriores en orden inverso. Dentro de un mismo día vale el orden de confirmación.

**Venta en moneda extranjera** (`TC1` es el tipo de cambio de la venta):

- Resultado por venta: `(bruto en USD - costo en USD) * TC1`
- Diferencia de cambio: `costo en USD * TC1 - costo en pesos`

Solo se separan si todo el costo consumido está en la misma moneda que la venta. Si se compró en pesos y se vende en dólares, la diferencia completa va a resultado por venta.

## 5. Circuito contable

### 5.1 Pasar fondos del banco a la comitente

Proceso estándar de Odoo 19, **sin código propio**:

1. En el diario del banco, conciliar la salida con el modelo "Transferencias internas". Va a la cuenta puente de la compañía (`transfer_account_id`).
2. En el diario de la comitente, conciliar el ingreso contra el apunte abierto de esa cuenta.
3. Si la entidad no da extracto importable, cargar el ingreso a mano como transacción del diario.

La cuenta puente queda en cero. Un saldo indica que falta registrar un lado. Si el activo se compra directo desde el banco, no hay transferencia.

La instalación verifica que existan la cuenta puente y el modelo de conciliación, y avisa si faltan.

### 5.2 Compra

**Documento 1, activo:** factura de proveedor (`in_invoice`) a la entidad, con el producto del activo, cantidad, precio y sin impuestos.

| Cuenta | Debe | Haber |
|---|---|---|
| Inversiones (del producto) | Bruto | |
| A pagar inversiones | | Bruto |

**Documento 2, cargos:** factura de proveedor en el diario fiscal, con comisiones, derechos e IVA. Es la que llega al Libro IVA.

| Cuenta | Debe | Haber |
|---|---|---|
| Gastos | Comisiones y derechos | |
| IVA crédito | IVA | |
| A pagar inversiones | | Total |

- Si el perfil no mide a valor razonable, los cargos usan la cuenta de Inversiones en lugar de Gastos.
- Sin tipo o número de comprobante, la factura de cargos queda en borrador y la operación lo avisa.
- Con `charges_mode = external` no se genera. La factura se carga cuando llega.

### 5.3 Venta

**Documento 1, activo:** nota de crédito de proveedor (`in_refund`) por el importe **bruto**, con el mismo producto.

| Cuenta | Debe | Haber |
|---|---|---|
| A pagar inversiones | Bruto | |
| Inversiones (del producto) | | Bruto |

**Documento 2, resultado:** asiento en Varios, por la diferencia entre bruto y costo.

| Cuenta | Debe | Haber |
|---|---|---|
| Inversiones | Bruto menos costo | |
| Resultado por venta y diferencia de cambio | | Ganancia |

Si hay pérdida, se invierte. Entre ambos, Inversiones baja exactamente por el costo.

**Documento 3, cargos:** igual que en la compra.

Ejemplo: venta de 46.000 con costo 40.000. La nota de crédito baja Inversiones en 46.000, el asiento la sube en 6.000 contra resultado. Baja neta: 40.000.

### 5.4 Pago y conciliación

- **La entidad tiene extracto en Odoo:** el movimiento se concilia contra las facturas y notas de crédito abiertas. Un débito único puede cancelar activo y cargos juntos.
- **No tiene extracto:** botón "Registrar pago" estándar, desde el diario de la entidad.

### 5.5 Otros

- **Carga inicial:** asiento de Inversiones contra la contrapartida configurada, sin factura. Opción "sin asiento" si el saldo ya está en la apertura.
- **Transferencia de títulos:** sin asiento, salvo que cambie la cuenta de Inversiones.
- **Dólares:** los documentos van en USD, con el tipo de cambio de la operación en `invoice_currency_rate`. Odoo lo expresa como USD por peso, o sea `1 / rate`.
- **Cancelación:** se revierten todos los documentos de la operación. Si alguno está conciliado, primero hay que romper la conciliación.
- **Publicación:** según Ajustes, automática o en borrador. El libro y los lotes se actualizan al confirmar en ambos casos. Los documentos en borrador no se pueden borrar ni cambiar de importe por fuera de la operación.

## 6. Pantallas

**Menú Inversiones**

- **Posición:** pantalla inicial. Lista agrupada por entidad, con filtros por entidad, tipo, instrumento y moneda. También pivot y gráfico.
- **Operaciones:** Compras, Ventas, Transferencias de títulos, Todas.
- **Maestros:** Instrumentos, Cuentas en entidades.
- **Configuración:** Ajustes, Tipos, Perfiles contables.

**Formulario de operación**

- Barra de estado y botones Confirmar, Registrar pago y Cancelar.
- Arriba: entidad, instrumento, fechas. Centro: cantidad, precio, moneda y tipo de cambio. Abajo: cargos y totales.
- En ventas, antes de confirmar: disponible en esa cuenta, costo y resultado estimado.
- Botones inteligentes: facturas, asiento de resultado y lotes.
- Avisos: comprobante de cargos pendiente, documentos en borrador.

**Vista de posición:** entidad, cuenta, tipo, instrumento, moneda, cantidad, costo unitario, costo total y % de cartera. No totaliza cantidades de instrumentos distintos. Con alcance unificado, el costo por entidad es cantidad por costo promedio del pool.

**Ajustes:** método de costo, alcance del costo, perfil contable por defecto y publicación de operaciones (automática o borrador).

## 7. Permisos

| Acción | Lectura | Operador | Contador | Administrador |
|---|---|---|---|---|
| Ver posición | Sí | Sí | Sí | Sí |
| Cargar y confirmar | | Sí | Sí | Sí |
| Cancelar | | | Sí | Sí |
| Carga inicial | | | Sí | Sí |
| Perfiles y parámetros | | | | Sí |

Confirmar crea y publica los documentos con `sudo()` acotado a esa creación, después de validar permisos y compañía sobre la operación.

## 8. Puntos de extensión

Los módulos de activos extienden estos métodos, sin tocar la base:

- `_validate_operation()`: controles propios.
- `_prepare_ledger_vals()`: movimientos del libro.
- `_prepare_asset_move_vals()`: factura o nota de crédito.
- `_prepare_result_move_vals()`: asiento de resultado.
- `_get_consumed_cost()`: costo de baja.

## 9. Pruebas de aceptación

Los tests llevan el número del caso: `test_e1_01_...`.

| # | Caso | Resultado esperado |
|---|---|---|
| 1 | Compra 100 a 1.000, comisión 500, IVA 105 | Factura activo 100.000; cargos 605; total a pagar 100.605 |
| 2 | Sigue: venta 40 a 1.150, comisión 230, IVA 48,30 | Nota de crédito 46.000; cargos 278,30; neto a cobrar 45.721,70; resultado 6.000; Inversiones queda en 60.000 |
| 3 | 100 a 1.000 y 50 a 1.300; venta 120 a 1.400 | PPP 36.000; FIFO 42.000 |
| 4 | 100 a 1.000 en Balanz y 100 a 1.200 en banco; venta 50 en Balanz a 1.500 | Por cuenta 25.000; unificado 20.000 |
| 5 | Unificado, 100 en cada entidad; venta de 150 en una | Rechazada |
| 6 | 10 a USD 100 (TC 1.000); venta a USD 110 (TC 1.200) | Venta 120.000; cambio 200.000 |
| 7 | Compra 100 a $1.000; venta total por USD 100 (TC 1.050) | Venta 5.000; cambio 0 |
| 8 | Compra 3 por $100 en total; tres ventas de 1 | Costo dado de baja: 100,00 exacto |
| 9 | Transferencia de 40 entre entidades | Sin resultado; total sin cambios |
| 10 | Cancelar la última venta | Lotes, pool y mayor vuelven al estado previo |
| 11 | Operación retroactiva, período bloqueado o boleto repetido | Rechazada |
| 12 | Usuario de otra compañía | Sin acceso |
| 13 | Cambiar PPP a FIFO en Ajustes con operaciones cargadas | Los pools existentes no cambian |
| 14 | Conciliar un débito de 100.605 en el diario de la entidad | Ambas facturas pagadas; operación liquidada |
| 15 | Conciliar salida de 150.000 en el banco e ingreso en la comitente con el modelo estándar | Baja banco, sube comitente; cuenta de transferencias en 0 |
| 16 | Publicación en borrador | Posición actualizada; documentos en borrador y bloqueados |
| 17 | Diario del activo sin documentos fiscales | El activo no aparece en el Libro IVA; los cargos sí |
| 18 | Venta con pérdida y cuentas opcionales vacías | Usa intereses perdidos |

Después de cada caso: saldo de Inversiones (con borradores incluidos) = suma del costo de los pools = suma del costo del libro.

## 10. Orden de desarrollo

1. Estructura, permisos, maestros y herencia de parámetros.
2. Operaciones, pools, lotes y libro, con pruebas de costo.
3. Productos, facturas, notas de crédito, asiento de resultado y conciliación.
4. Vista de posición y pantallas.
5. Carga inicial por Excel y prueba en staging.

## 11. Decisiones

**Aprobadas**
- Factura de proveedor a la entidad, con producto que define la cuenta contable.
- Cuentas de intereses ganados e intereses perdidos configurables.
- Operaciones retroactivas: se rechazan.
- Publicación automática o en borrador: parámetro en Ajustes.
- Fondos entre banco y entidad: transferencia interna estándar, sin módulo propio.
- Dos facturas por compra: una del activo, sin documento fiscal, y otra de cargos, fiscal.

**A confirmar con el contador** (no frena el desarrollo)
- Qué comprobante respalda los cargos en cada entidad y su tipo de documento. Hasta definirlo, la factura de cargos queda en borrador si falta ese dato.
