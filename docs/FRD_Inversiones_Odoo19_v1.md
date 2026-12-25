# FRD: Inversiones financieras para Odoo 19 (v1)

Fuente funcional del repositorio `investments`. Las reglas de desarrollo, git y seguridad están en `CLAUDE.md` y `docs/SECURITY.md`. Las decisiones abiertas, en `docs/DECISIONS.md`.

## 1. Producto

Módulos de Odoo 19 **Enterprise** para que empresas argentinas registren sus inversiones financieras. Cada operación genera su asiento y cada cierre reconoce el resultado por tenencia.

- Producto comercial para **varios clientes**, desplegado en Odoo.sh. Nada específico de un cliente en el código: cuentas, diarios, métodos y credenciales son configuración.
- Activos de la v1: plazos fijos, FCI, bonos, CEDEARs y acciones, en pesos o moneda extranjera.
- Las inversiones pueden estar en bancos, ALyCs u otras entidades (Balanz, IOL, PPI, etc.).
- Fuera de alcance: enviar órdenes al mercado y recomendar inversiones.

## 2. Reglas que no se rompen

1. **Vista única.** Todas las inversiones, plazos fijos incluidos, se ven juntas y también filtradas o agrupadas por entidad. No depende de cómo se contabilizan.
2. **Mayor = posiciones.** El saldo contable de las cuentas de inversión coincide con el valor contable de las posiciones.
3. **Los asientos publicados no se editan ni se borran.** Se revierten. Se respetan las fechas de bloqueo.
4. **Sin precio no hay valuación.** Nunca usar cero ni un precio viejo en silencio: bloquear o avisar según la tolerancia configurada.
5. **Los conectores solo leen.** Prohibido implementar endpoints de compra, venta, suscripción, rescate o transferencia.
6. **No sumar monedas distintas.** Los totales van en moneda de la compañía; el importe original se muestra aparte.
7. **Los cambios de parámetros no reescriben la historia** (ver 4).

## 3. Módulos

| Módulo | Contenido | Depende de |
|---|---|---|
| `investment_portfolio` (base) | Acciones, CEDEARs, FCI, parámetros, lotes, valuación, asientos, índices (UVA, CER), vista única | `account` |
| `investment_term_deposit` | Plazos fijos tradicionales y UVA | base |
| `investment_bond` | Bonos, cronogramas, costo amortizado. A futuro, ONs y letras | base |
| `l10n_ar_investment` | Costo fiscal, retenciones, ajuste por inflación | base, `l10n_ar` |
| `investment_price_iol` / `_ppi` / `_byma` / `_cafci` | Un proveedor de precios cada uno | base |

- Se separa por **comportamiento**, no por instrumento. Módulo nuevo solo si hay lógica nueva; un ETF es un tipo configurable.
- Los clientes usan Enterprise, pero la base depende solo de `account`. Si hace falta algo exclusivo de Enterprise, va en un módulo puente.
- La base no conoce a los demás módulos: expone puntos de extensión. Los módulos de activos no dependen entre sí.
- La base funciona completa sola. Probar la base sola, cada módulo por separado y todos juntos.

### Modelos principales

- `investment.instrument.type`: tipo de activo y valores por defecto.
- `investment.instrument`: ticker, ISIN, moneda, base de precio y parámetros. `investment.instrument.listing` guarda las especies (AL30, AL30D, AL30C) y el código en cada proveedor.
- `investment.account`: cuenta comitente o bancaria. `partner_id` es la **entidad** (proveedor); incluye número y un diario bancario por moneda.
- `investment.accounting.profile`: productos, cuentas de resultados, diarios y método de medición, por compañía.
- `investment.operation`: borrador, confirmada, liquidada, cancelada. Lleva fecha de concertación y de liquidación.
- `investment.lot`: cantidad remanente, costo contable, costo fiscal, fecha y tipo de cambio de origen.
- `investment.cost.pool`: cantidad y costo remanente según el alcance del costo.
- `investment.ledger`: libro de movimientos, solo altas. Todos los módulos de activos escriben acá.
- `investment.term.deposit`: plazo fijo (en su módulo).
- `investment.price`: único por especie, fecha y fuente.
- `investment.fx.rate`: dólar MEP y CCL por compañía, fecha y fuente. Separado de `res.currency.rate` (ver 5).
- `investment.valuation` y sus líneas: corrida de valuación y detalle por posición.
- `investment.position.report`: vista SQL de solo lectura sobre `investment.ledger`.

## 4. Parámetros

Se resuelven en este orden: **instrumento, tipo de instrumento, ajustes de la compañía**. Un valor vacío significa "heredar". En la ficha se muestra el valor efectivo y de dónde viene. En el instrumento son `company_dependent`.

| Parámetro | Opciones | Global inicial |
|---|---|---|
| Método de costo | PPP / FIFO | PPP |
| Alcance del costo | Por cuenta / Unificado por compañía | Por cuenta |
| Dólar contable | Oficial / MEP / CCL | Oficial |
| Frecuencia de valuación | Diaria / Mensual | Mensual |
| Ajusta por inflación | Sí / No | No |
| Método de medición | Valor razonable / Costo amortizado / Costo | Según tipo |
| Publicación de operaciones (solo global) | Automática / Borrador | Automática |
| Publicación de la valuación | Borrador / Automática | Borrador |
| Antigüedad máxima del precio | Días | 5 |

- El método y el alcance del costo se fijan por compañía e instrumento con la primera operación. Cambiar cualquiera de los dos, o el dólar contable, exige un asistente con fecha efectiva, motivo y rol administrador.
- La frecuencia rige desde el cambio en adelante. Al cierre de mes se valúan todos, diarios incluidos.
- "Ajusta por inflación" indica si el instrumento entra en el cálculo. **Que la empresa aplique o no el ajuste es un interruptor de compañía.** La fórmula se implementa en la etapa 5, con definición escrita del contador.

## 5. Contabilidad

Referencia: RT 54 (FACPCE), párr. 212 a 224. Los perfiles deben admitir también NIIF. Un contador valida los asientos antes de cada versión.

### Medición sugerida

- Acciones con mercado activo: valor razonable.
- Bonos: valor razonable si hay intención y factibilidad de venderlos, mercado activo y antecedentes; si no, costo amortizado.
- Plazos fijos: costo amortizado, salvo que cumplan esas mismas condiciones.
- CEDEARs: cotización. FCI: valor de cuotaparte. Definido por el responsable del producto.

Costos de transacción: a resultados si se mide a valor razonable; al costo si son atribuibles a la compra en los demás casos. El IVA se registra aparte.

### Documentos y asientos

Las operaciones usan **documentos estándar de Odoo**, para que cierren con la conciliación bancaria. Detalle en `docs/etapa-1-diseno.md`.

| Evento | Documento |
|---|---|
| Fondos de banco a comitente | Transferencia interna estándar, al conciliar los extractos |
| Compra, suscripción, constitución | Factura de proveedor a la entidad, con el producto del activo |
| Venta, rescate, vencimiento, amortización | Nota de crédito de proveedor, más asiento de resultado |
| Comisiones e IVA | Factura de proveedor fiscal, aparte |
| Pago o cobro | Conciliación del extracto, o pago estándar |
| Valuación, devengamiento | Asiento en diario Varios |

- El **producto** define la cuenta del activo. El **perfil** define las cuentas de intereses ganados e intereses perdidos, y las de otros resultados.
- Los documentos del activo van en un diario de compras **sin documentos fiscales**. Nunca emitir facturas de cliente por ventas de activos: podrían pedir CAE.
- El IVA solo entra por el documento de cargos.
- La transferencia interna usa la cuenta puente de la compañía, que debe quedar en cero. No programar un circuito propio.
- Asientos directos solo donde no hay movimiento de fondos ni comprobante: resultado de venta, valuación, devengamiento y carga inicial.

- La valuación registra solo la **variación** desde la última corrida publicada.
- Resultado por venta = importe bruto menos valor contable (costo más ajuste acumulado proporcional). Los cargos van a su cuenta de gastos. Mostrar además la ganancia total contra el costo original, como dato de gestión.
- Split y cambio de ratio: ajustan cantidades y costo unitario, sin resultado.
- Transferencia entre entidades: mueve los lotes con costo y fecha originales, sin resultado.
- PPP y FIFO se calculan según el **alcance del costo**:
  - *Por cuenta:* cada cuenta tiene sus lotes. La vista consolidada muestra el promedio ponderado.
  - *Unificado:* un solo conjunto de lotes por compañía e instrumento. Una venta puede consumir el costo de lotes comprados en otra entidad. Por entidad se muestra la cantidad real por el costo promedio remanente del conjunto.
- La **cantidad** disponible se controla siempre por cuenta, con cualquier alcance: no se vende en una entidad lo que está en otra.
- Una operación con fecha anterior a una valuación publicada se rechaza hasta revertir las valuaciones posteriores.

### Moneda extranjera

Separar los dos efectos (Q cantidad, P precio, TC tipo de cambio):

- Precio: `Q * (P1 - P0) * TC1`
- Cambio: `Q * P0 * (TC1 - TC0)`

`TC0` y `TC1` son siempre del mismo tipo de dólar. Excluir las cuentas de inversión de la revaluación de moneda estándar de Odoo para no duplicar.

#### Dólar oficial, MEP y CCL

- **Oficial:** se lee de `res.currency.rate`, sin duplicarlo. Es el que usan las facturas.
- **MEP y CCL:** viven en `investment.fx.rate`. Nunca se escriben en `res.currency.rate` ni se crean monedas "USD MEP" o "USD CCL".
- **Origen:** carga manual, Excel o cálculo con las especies de un mismo bono, fecha y plazo: `MEP = AL30 / AL30D`, `CCL = AL30 / AL30C`. El bono de referencia es configurable. Guardar los precios usados.
- **Uso contable:** un solo dólar por instrumento, según el parámetro. El asiento lleva `amount_currency` en USD y `balance` en pesos calculado con ese dólar.
- **Uso de gestión:** la vista de posición permite elegir cualquiera de los tres sin tocar la contabilidad.
- **Si hay especie en pesos, valuar con su cotización en pesos**, sin convertir. El dólar elegido afecta sobre todo a activos que solo cotizan en dólares.
- **Brecha inicial:** la compra se registra al mismo tipo de cambio con que sale el dinero. Si la valuación usa otro dólar, la diferencia aparece en la primera valuación y va a una cuenta separada, "Diferencia por tipo de dólar". No mezclarla con el resultado por precio.
- Si falta la cotización del dólar elegido, no se valúa. Nunca reemplazar MEP o CCL por el oficial.

### Impuestos

Guardar siempre el costo fiscal por lote, separado del contable. Las reglas fiscales van en `l10n_ar_investment` y las valida un asesor. No escribir alícuotas fijas en el código.

## 6. Vista consolidada

Menú **Inversiones > Posición**: lista, pivot, gráfico y kanban sobre `investment.position.report`.

- Agrupar y filtrar por entidad, cuenta, tipo, instrumento, moneda, compañía y vencimiento.
- Columnas: cantidad, costo, valor contable, valor de mercado, tenencia acumulada, % de rendimiento, % de cartera, fecha y fuente del precio.
- Selector de moneda de presentación: pesos, dólar oficial, MEP o CCL.
- Consulta a una fecha pasada mediante asistente.
- Un instrumento repartido en dos entidades se ve como un total al agrupar por instrumento, y separado al agrupar por entidad.
- El valor de mercado se muestra también para activos a costo amortizado, sin afectar la contabilidad.

## 7. Trampas del dominio

- Los bonos cotizan cada **100** nominales. El valor de cuotaparte de CAFCI viene cada **1.000**. Usar `price_base`, nunca constantes sueltas.
- Los bonos suelen cotizar con el interés corrido incluido. A valor razonable no devengarlo aparte.
- La amortización reduce el valor residual, no la cantidad nominal.
- AL30, AL30D y AL30C son un solo instrumento con tres especies.
- Hay feriados bursátiles: usar el último precio hábil dentro de la tolerancia y registrar su fecha.
- El plazo de liquidación es un dato de la operación, no una constante.

## 8. Fuentes de precios

Interfaz común: `_fetch_prices(listings, date)` devuelve especie, fecha, precio, moneda y base.

| Fuente | Notas (diciembre 2026) |
|---|---|
| Manual / Excel | Siempre disponible. Base para entidades sin API |
| IOL | Gratuita con cuenta comitente. OAuth 2.0 |
| PPI | Sandbox, históricos, posiciones y flujos de bonos. Confirmar costo |
| BYMA EOD | USD 50/mes para no miembros. Requiere contrato y persona jurídica |
| CAFCI | Usar la planilla diaria; se reportó que la API no responde desde abril de 2026. Guardar histórico propio |
| Balanz | No se encontró API pública documentada. Importar por Excel y consultar a la entidad |

- **Cada cliente usa sus propias credenciales y contratos.** No centralizar ni redistribuir cotizaciones entre clientes sin licencia.
- La fuente de precios es independiente de la entidad donde está la inversión.
- Credenciales por compañía, solo para administradores del sistema y siempre enmascaradas. Nunca en logs, chatter ni repositorio.
- Timeout, reintentos con espera y registro de errores. Un proveedor caído no frena a los demás.

## 9. Roles

- **Lectura:** consulta posiciones y reportes.
- **Operador:** carga y confirma operaciones.
- **Contador:** valúa, publica y revierte.
- **Administrador:** parámetros y perfiles.
- **Administrador del sistema de Odoo:** único que carga credenciales.

## 10. Pruebas de aceptación (UAT)

Casos obligatorios con resultado esperado:

- **UAT-01.** **Compra, tenencia y venta parcial.** 100 a 1.000; cierre a 1.100: tenencia 10.000. Venta de 40 a 1.150: resultado 2.000 y remanente contable 66.000.
- **UAT-02.** **PPP y FIFO, a costo.** 100 a 1.000 y 50 a 1.300; venta de 120 a 1.400. PPP: resultado 36.000, remanente 33.000. FIFO: resultado 42.000, remanente 39.000.
- **UAT-03.** **Moneda extranjera.** 10 a USD 100 con TC 1.000; cierre a USD 110 con TC 1.200. Precio 120.000, cambio 200.000, total 320.000.
- **UAT-04.** **Plazo fijo.** 1.000.000 a 30 días, TNA 36,5%. Devengado a 10 días: 10.000. Al vencimiento: 30.000.
- **UAT-05.** **Base de precio.** Bono de 10.000 nominales a 80: 8.000. FCI de 50.000 cuotapartes a 2.500 cada 1.000: 125.000.
- **UAT-06.** **Dos entidades.** El mismo instrumento en Balanz y en un banco: total único y separación correcta.
- **UAT-07.** **Parámetros.** Herencia, excepción por instrumento y cambio que no altera la historia.
- **UAT-08.** **Bloqueos.** Sin precio, período cerrado, operación retroactiva, venta mayor a la tenencia.
- **UAT-09.** **Multiempresa.** Sin acceso cruzado a posiciones ni credenciales.
- **UAT-10.** **Alcance del costo, PPP.** 100 a 1.000 en Balanz y 100 a 1.200 en un banco; venta de 50 en Balanz a 1.500. Por cuenta: resultado 25.000. Unificado: 20.000.
- **UAT-11.** **Brecha inicial.** Compra de USD 1.000 con oficial 1.000, valuada con MEP 1.200 y sin cambio de precio: 200.000 en "Diferencia por tipo de dólar" y 0 por precio.
- **UAT-12.** **Aislamiento.** Cargar MEP y CCL no modifica el tipo de cambio de una factura en USD.

En todos los casos contables, verificar además la regla 2 (mayor = posiciones).
