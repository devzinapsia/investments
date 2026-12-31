# Etapa 3: dólar por instrumento, plazos fijos y bonos

Estado: **aprobado para desarrollo** (26/12/2026), partes A y B. El contador todavía no validó los asientos. Reglas funcionales en `docs/FRD_Inversiones_Odoo19_v1.md`; reglas de desarrollo en `CLAUDE.md`.

## 1. Alcance

| Parte | Módulo | Diseño |
|---|---|---|
| A. Dólar por instrumento y operaciones que esperan el cierre | `investment_portfolio` | En este documento |
| B. Plazos fijos, tradicionales y UVA | `investment_term_deposit` (nuevo) | En este documento |
| C. Bonos | `investment_bond` (nuevo) | Solo lineamientos. Diseño propio al terminar B |

**Queda afuera:** precios y cotizaciones automáticos (etapa 4), costo fiscal, retenciones calculadas e inflación (etapa 5).

## 2. Parte A: dólar por instrumento

### Definición de Zinapsia (26/12/2026)
Cada instrumento define si usa dólar MEP o CCL, por ejemplo un CEDEAR. Al vender, muchas veces hay que esperar el cierre de la rueda para conocer la cotización.

### Parámetro "Dólar"
Oficial, MEP o CCL. **Solo para CEDEARs, acciones del exterior (CCL inicial) y, más adelante, bonos:** cada tipo de instrumento indica si admite MEP y CCL. Acciones argentinas, fondos y plazos fijos usan siempre el oficial y no muestran el parámetro. Se define en el instrumento o en su tipo, sin valor global. Inicial: **oficial**, así que nada cambia hasta que alguien lo configure.

| Dónde se usa | Efecto |
|---|---|
| Operación en dólares | Propone la cotización de ese dólar en la fecha de concertación, en lugar de la oficial |
| Valuación con precio en dólares | Pasa a pesos con ese dólar |
| Operación en pesos | No cambia la contabilidad. Muestra la cotización de la fecha, el importe y el resultado en dólares, como dato de gestión. Se calculan al abrir la operación, así se completan solos al cargar la cotización |
| Posición | Botón nuevo "Dólar de cada instrumento", además de los cuatro actuales |

- Con precio en pesos se sigue valuando en pesos, sin convertir (FRD 5).
- Si falta la cotización, no se reemplaza por la oficial.
- La primera operación en dólares fija el dólar del instrumento. Cambiarlo exige el asistente de administrador, con fecha y motivo (FRD 4).
- **Brecha inicial** (UAT-11): si la compra se registró con un dólar y la valuación usa otro, la diferencia va a la cuenta "Diferencia por tipo de dólar", nueva y opcional en el perfil. No se mezcla con el resultado por precio.

### Esperar el cierre
Estado nuevo **Esperando cierre**, entre Borrador y Confirmada, para compras, ventas, suscripciones y rescates.

1. Se carga la operación y se hace clic en **Esperar cierre**. Se puede dejar sin precio, sin cotización o sin los dos.
2. En una venta, la cantidad queda **reservada**: no se puede vender ni transferir dos veces.
3. No crea movimientos, facturas ni asientos. La posición no cambia y avisa que hay operaciones esperando.
4. Al cargar la cotización o el precio de cierre, la operación los toma y muestra el resultado. Solo valen los de la fecha de concertación; lo que se escribe a mano tiene prioridad. Alguien la revisa y la confirma: no se confirma sola.
5. Mientras espera, no se valúa esa tenencia a esa fecha ni se confirman operaciones posteriores, porque cambiarían el costo.

Solo hace falta esperar si el dato afecta la contabilidad. **Una venta en pesos se confirma en el momento** y su resultado en dólares se completa al cargarse la cotización.

## 3. Parte B: plazos fijos

### Idea central
Un plazo fijo se apoya en lo que ya existe, para que aparezca en la posición, concilie con el banco y entre en el cierre como los demás:

| Momento | Se registra como |
|---|---|
| Constitución | Compra a la entidad |
| Fin de mes | Línea de la misma valuación, con el interés devengado en lugar de un precio |
| Vencimiento | Venta por capital más intereses |

Cada plazo fijo tiene su propio instrumento, creado por el módulo y oculto en el listado de instrumentos. Así nunca se promedia el costo de dos plazos fijos.

### `investment.term.deposit`
| Campo | Nota |
|---|---|
| Cuenta en entidad, certificado | El certificado no se repite en la cuenta |
| Tipo | Tradicional o UVA |
| Capital, moneda | Cualquier moneda que tenga diario en la cuenta: pesos, dólares, euros u otra |
| Diario bancario | El de esa moneda en la cuenta en entidad. Se completa solo |
| Fecha de constitución, plazo en días, vencimiento | Plazo y vencimiento se calculan entre sí |
| TNA, base de días | Base inicial 365 |
| Interés al vencimiento | Calculado. Editable para coincidir al centavo con el certificado |
| Al vencer | Cobrar, renovar capital, o renovar capital e intereses |
| Renovado desde / en | Enlaza la cadena de renovaciones |
| Estado | Borrador, vigente, vencido, cobrado, renovado, cancelado |

Lleva chatter. Filtros: vigentes, vencen esta semana, vencidos sin cobrar, tipo. Agrupar por entidad, moneda, mes de vencimiento y estado.

### Moneda y diario bancario (definición de Zinapsia, 26/12/2026)
Un plazo fijo puede estar en moneda extranjera, y se paga y se cobra por el **diario de banco de esa moneda**. Una misma empresa puede tener, por ejemplo, pesos, dólares y euros.

- El diario sale de la cuenta en entidad, que ya tiene una línea por moneda. Si falta el de la moneda elegida, no se puede constituir y el aviso dice cuál falta. El módulo no crea diarios.
- Factura, nota de crédito, pago y cobro van en la moneda del plazo fijo. "Registrar pago" propone ese diario y rechaza uno de otra moneda.
- El interés se calcula en la moneda original y se pasa a pesos en cada valuación. La diferencia de cambio del capital va aparte.
- **Los plazos fijos usan siempre la cotización oficial de Odoo**, en dólares, euros o cualquier otra moneda. El parámetro "Dólar" no se les aplica ni se muestra en ellos.
- En los demás instrumentos, MEP y CCL son solo para dólares. Euros y otras monedas usan la oficial.
- **UVA es solo en moneda local.**
- La renovación es en la misma moneda. Pasar a otra es cobrar, cambiar en Contabilidad y constituir uno nuevo.
- En la posición cada uno muestra su importe original, y el total va en la moneda elegida. Nunca se suman monedas distintas.

### Cálculo
- **Tradicional:** `capital * TNA * días / 365`. Interés simple.
- **UVA:** capital ajustado = `capital * UVA de la fecha / UVA de constitución`, y sobre ese capital se calcula el interés. Ajuste e interés se muestran por separado.
- Tabla nueva `investment.index` en la base, para UVA (y CER en bonos): fecha y valor, manual o por Excel. Si falta el valor del día, no se devenga.

### Asientos (a validar con el contador)

Constitución, con factura sin documento fiscal:

| Cuenta | Debe | Haber |
|---|---|---|
| Inversiones, plazos fijos | Capital | |
| Cuenta a pagar de inversiones | | Capital |

Devengamiento, dentro de la valuación:

| Cuenta | Debe | Haber |
|---|---|---|
| Inversiones, plazos fijos | Variación | |
| Intereses ganados | | Interés |
| Ajuste UVA (si está vacía, intereses ganados) | | Ajuste |

En moneda extranjera, la variación por tipo de cambio va a diferencia de cambio, como en la etapa 2.

Vencimiento: nota de crédito por capital más intereses, y asiento con el interés que faltaba devengar contra intereses ganados. Las retenciones van en su propio documento (D-12).

- **Renovación:** cierra el anterior y constituye el nuevo. Los dos documentos se compensan entre sí y solo queda abierto lo que entra o sale del banco.
- **Precancelación** (UVA): fecha y tasa de precancelación. El devengado de más se revierte en las cuentas donde se registró.

### Inversiones previas (agregado y aprobado el 26/12/2026)
Una empresa puede empezar a usar el módulo con inversiones vigentes. Todas entran a una **fecha de corte**, con su valor contable a ese día, para que lo ganado antes no aparezca como resultado del período actual.

| Inversión | Hoy | Se agrega |
|---|---|---|
| Acciones, CEDEARs y fondos | "Importar saldos iniciales": cantidad, costo y fecha de compra | Columna opcional "Valor contable a la fecha de corte". Vacía, entra al costo como ahora |
| Plazos fijos | No se pueden cargar | Botón "Registrar como carga inicial" e importación por Excel |

**Plazo fijo previo**
- Se cargan los datos del certificado, con su fecha de constitución original, y la fecha de corte.
- El módulo propone capital, ajuste UVA e interés devengado al corte. Se pueden corregir para coincidir con la contabilidad.
- UVA: el índice de constitución se puede escribir a mano, porque puede ser anterior a los cargados.
- Moneda extranjera: propone la cotización oficial del corte, editable. La diferencia de cambio corre desde esa fecha.
- No genera factura ni pago: el dinero ya salió. El vencimiento, el cobro y la renovación siguen como en cualquier otro.
- Opción "Sin asiento", para cuando el saldo ya está en el asiento de apertura.
- Solo Contador.

Asiento a la fecha de corte:

| Cuenta | Debe | Haber |
|---|---|---|
| Inversiones | Valor contable al corte | |
| Contrapartida de saldos iniciales | | Valor contable al corte |

### Pantallas
- **Operaciones > Plazos fijos:** lista, calendario de vencimientos y formulario, con el chatter abajo.
- Botones: Constituir, Cobrar, Renovar, Precancelar, Cancelar.
- **Posición:** entran con capital, valor contable e interés devengado. Se agrega el vencimiento como columna, filtro y agrupación.
- Actividad de aviso al responsable antes del vencimiento, con días configurables.

### Permisos
Constituir: Operador. Cobrar, renovar, precancelar y cancelar: Contador. Parámetros: Administrador.

## 4. Parte C: bonos (lineamientos)
Diseño propio en `etapa-3-bonos-diseno.md`.

Cotización cada 100 nominales, cronograma de rentas y amortizaciones, valor residual, valor razonable o costo amortizado con tasa efectiva, y ajuste por CER. Reutiliza el dólar por instrumento (AL30, AL30D y AL30C) y la tabla de índices.

## 5. Orden de desarrollo

1. Parámetro "Dólar", brecha inicial y asistente para cambiarlo.
2. Esperar el cierre y resultado en dólares.
3. Índices: UVA y CER, manual y por Excel.
4. Plazo fijo tradicional: constitución, devengamiento, cobro y posición.
5. Plazo fijo UVA, renovación y precancelación, e inversiones previas:
   1. Inversiones previas: plazos fijos tradicionales y valor contable en la importación existente.
   2. Plazo fijo UVA, también como saldo inicial.
   3. Precancelación.
   4. Renovación.
6. Actualizar el instructivo.
7. Diseño de bonos, para aprobar.

## 6. Pruebas de aceptación

| # | Caso | Resultado esperado |
|---|---|---|
| 1 | Compra de USD 1.000 con oficial 1.000, valuada con MEP 1.200, mismo precio (UAT-11) | 200.000 en "Diferencia por tipo de dólar"; 0 por precio |
| 2 | Instrumento en CCL sin cotización CCL | No se valúa ni usa la oficial |
| 3 | 100 unidades; venta de 80 esperando el cierre; otra venta de 30 | La segunda se rechaza |
| 4 | Se carga el cierre y se confirma la venta del caso 3 | Mismo asiento que una venta directa |
| 5 | Venta en pesos de 120.000 con CCL 1.200 cargado después | Se confirma sin esperar; muestra USD 100 |
| 6 | Plazo fijo de 1.000.000 a 30 días, TNA 36,5 % (UAT-04) | 10.000 a los 10 días; 30.000 al vencimiento |
| 7 | Sigue: se valuó a los 10 días y se cobra | Nota de crédito de 1.030.000; asiento de 20.000; Inversiones en cero |
| 8 | UVA: 1.000.000, índice de 1.000 a 1.050, TNA 1 %, 73 días | Ajuste 50.000; interés 2.100 |
| 9 | Renovación de capital del caso 6 | Nuevo plazo fijo de 1.000.000; quedan 30.000 a cobrar |
| 10 | Dos plazos fijos iguales en la misma cuenta | Dos líneas; no se promedian |
| 11 | USD 10.000 a 30 días, TNA 3,65 %, tipo de cambio 1.000; a los 10 días, 1.100 | Interés USD 10 = 11.000; diferencia de cambio 1.000.000 |
| 12 | Sigue: vence con tipo de cambio 1.150 | Cobro de USD 10.030; interés 23.000; diferencia de cambio 500.500; Inversiones en cero |
| 13 | Pesos, dólares y euros en la misma cuenta | Cada uno se paga y cobra por el diario de su moneda |
| 14 | Plazo fijo en euros sin diario en euros en la cuenta | No se constituye; el aviso indica la moneda |
| 15 | Acción argentina, fondo o plazo fijo en dólares con MEP cargado | Usa el dólar oficial; no se puede elegir MEP ni CCL |
| 16 | Plazo fijo del caso 6 cargado a los 10 días como saldo inicial; se valúa a los 20 y se cobra | Entra por 1.010.000; valuación de 10.000; cobro de 1.030.000 con interés de 10.000; Inversiones en cero |
| 17 | Plazo fijo del caso 11 cargado a los 10 días, tipo de cambio 1.100; vence con 1.150 | Entra por 11.011.000; interés 23.000; diferencia de cambio 500.500 |
| 18 | Acción con costo 100.000 y valor contable 150.000 al corte; fin de mes a 160.000 | Resultado del mes 10.000; ganancia total en la posición 60.000 |
| 19 | UVA del caso 8 cargado a los 30 días con índice 1.020 | Entra por 1.020.838,36; quedan 30.000 de ajuste y 1.261,64 de interés |
| 20 | Casos 16 y 18 con "Sin asiento" | Misma posición y mismos resultados, sin asiento de apertura |
| 21 | Un Operador intenta cargar un saldo inicial | Se rechaza |
| 22 | UVA del caso 8 con 20.838,36 devengados; se precancela a los 40 días al 5 % | Cobro de 1.005.479,45; en resultados queda solo el interés de 5.479,45; Inversiones en cero |
| 23 | Caso 6 con retención de 1.500; se renuevan capital e intereses | Nuevo plazo fijo de 1.028.500; no queda nada abierto |
| 24 | Se deshace el caso 23 | Se cancela el nuevo; el anterior queda cobrado y su cobro se puede anular |

Después de cada caso: cuenta de Inversiones = valor contable de la posición = libro.

## 7. Decisiones

**Aprobadas por Zinapsia (26/12/2026)**
1. Qué se espera al cierre: precio, cotización o los dos. Cualquiera de los dos.
2. La operación que espera reserva la cantidad pero no cambia la posición.
3. Al completarse los datos, una persona confirma.
4. El interés se devenga con la valuación de fin de mes, en un solo paso.
5. Primero plazos fijos y después bonos.

**A validar con el contador**
- Usar MEP o CCL en los asientos (D-02). Se desarrolla como parámetro apagado: sin su OK, queda en oficial.
- Asientos de plazos fijos, ajuste UVA y retenciones (D-10).
- Inversiones previas: entrar por el valor contable al corte, y la contrapartida (D-10).
