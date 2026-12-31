# Etapa 3, parte C: bonos

Estado: **aprobado por Zinapsia el 30/12/2026**. Pasos 1, 2, 3, 4 y 6 desarrollados. Los puntos marcados **[contador]** se validan con el contador (D-11).

## 1. Alcance

Módulo nuevo `investment_bond`, "Bonos". Depende solo de la base, no de plazos fijos. `auto_install = False`.

**Incluye**
- Bonos soberanos y provinciales, ONs y letras: a tasa fija, escalonada, cupón cero y ajustados por CER.
- Cronograma de rentas y amortizaciones, valor residual, interés corrido y valor técnico.
- Medición a valor razonable o a costo amortizado con tasa efectiva.
- Cobro de renta, amortización y pago final. Bonos previos en la carga inicial.
- Emisión en pesos o moneda extranjera, con dólar oficial, MEP o CCL por instrumento.

**No incluye en esta versión**
- Tasa variable (BADLAR, TAMAR), dólar linked y duales. Se pueden seguir a valor razonable, cargando a mano el importe de cada pago.
- Canjes, defaults, rescates anticipados y rentas capitalizables.
- Cálculo de la desvalorización (RT 54, párr. 220 a 224). Ver sección 10.
- El mismo bono con dos métodos de medición en una compañía.

## 2. Cómo se mide la tenencia

- **Cantidad:** nominales originales. No cambia con las amortizaciones; llega a cero con el pago final o la venta.
- **Precio:** cada 100 nominales originales (`price_base = 100`), con el interés corrido incluido. Valor de mercado = `nominales × precio / 100`. **No se multiplica por el valor residual**: el precio ya lo refleja.
- **Valor residual:** 100 menos las amortizaciones con fecha de pago cumplida, por cada 100 nominales. Se usa para el interés corrido, el valor técnico, los pagos y el costo amortizado.
- **Valor técnico:** residual (ajustado por CER si corresponde) más interés corrido. **Paridad:** precio / valor técnico. Son datos de gestión.

El precio sale solo de la especie de valuación del instrumento, como hoy. AL30, AL30D y AL30C son un instrumento con tres especies.

## 3. Datos del bono

### En el instrumento (tipo con comportamiento nuevo "Bono")

| Campo | Detalle |
|---|---|
| Emisor, fecha de emisión, vencimiento | El vencimiento se guarda. Al cargar el cronograma pasa a ser su última fecha |
| Moneda de emisión | La del instrumento. Es la moneda del cronograma y de la tasa efectiva |
| Ajuste | Ninguno o CER |
| CER base | Valor y fecha. Los dos se cargan a mano |
| Base de días | 30/360, real/365 o real/360. Solo para el interés corrido y el generador |

### Cronograma (`investment.bond.payment`)

Una fila por pago, por cada 100 nominales originales:

| Campo | Detalle |
|---|---|
| Fecha de pago | Única por bono |
| Fecha de corte | Opcional. Vacía: la tenencia al cierre del día anterior al pago. Editable, porque no se confirmó una regla general |
| Tasa anual | Informativa y base del generador |
| Renta y amortización | Importes editables, con seis decimales |
| Fecha del CER | La del índice que usa ese pago. Editable |
| Residual posterior | Calculado |

- Tres formas de carga: a mano, por **Excel** (misma ventana de vista previa de las demás importaciones) o con un **generador** (primera fecha, frecuencia, cantidad de pagos, tasa y cuotas). El generador solo propone filas.
- Las amortizaciones deben sumar 100. Sin eso, el bono no se puede medir a costo amortizado ni cobrar.
- A valor razonable se puede operar sin cronograma, con un aviso visible: el módulo no puede detectar pagos vencidos.
- Una fila con cobros confirmados en cualquier compañía no se modifica ni se borra. Cambiar las futuras no reescribe lo ya devengado: queda en el historial y la tasa efectiva se recalcula desde el valor contable a esa fecha **[contador]**.
- Un instrumento compartido tiene un solo cronograma para todas las compañías. Lo editan Contador y Administrador, igual que el instrumento.

### CER
Los bonos CER recientes ajustan con el índice de diez días hábiles antes de la emisión y antes de cada pago [1]. Cada bono puede tener otra condición, por eso la fecha es editable. El módulo calcula la fecha con la lista de feriados de Configuración y **avisa si falta el año** (`DECISIONS.md`, 31/12/2026).
- Coeficiente = `CER de la fecha / CER base`. Si falta el valor exacto, no se calcula. Nunca se usa el de otro día.
- Los pagos y el devengamiento a costo amortizado usan este coeficiente. A valor razonable el precio ya lo incluye: el CER solo propone el importe del pago.

## 4. Operaciones

| Operación | Cambio |
|---|---|
| Compra y venta | Las de la base. El precio es cada 100 e incluye el interés corrido, que no se separa **[contador]** |
| Cobro de renta y amortización | **Nueva.** Un cobro por fila del cronograma, con una operación por cuenta |
| Transferencia, cambio de método de costo | Las de la base |
| Split, dividendo | No se ofrecen en bonos |
| Carga inicial | Nominales originales, costo (restante u original) y valor contable al corte. Con el original se descuenta lo amortizado desde la compra. Los pagos hasta la fecha de la carga se toman como cobrados |

### Cobro
Botón "Registrar pago" en el bono y en la posición. La ventana propone renta y amortización por cuenta, según los nominales de la fecha de corte. Los importes se pueden corregir para coincidir con la entidad, y se cargan retenciones y gastos como en el dividendo.

- **Todas las cuentas de la compañía juntas.** Con costo unificado, registrar una cuenta antes que otra altera el costo de las demás. El cobro es una cabecera que crea una operación de la base por cuenta, con su nota de crédito, y las confirma o cancela todas en una sola transacción (cancela en orden inverso). Lo que le toca a cada cuenta se calcula antes de aplicar la primera.
- La fecha contable es la de pago. A diferencia del dividendo, respeta el orden: se rechaza si hay una valuación u operación confirmada posterior.
- Las filas se cobran en orden, y cada una una sola vez por compañía (índice único entre las no canceladas).
- Si se vendió entre el corte y el pago, el cobro corresponde a los nominales del corte, y el valor contable se reduce solo por los que estaban en el corte y siguen en cartera. Lo cobrado por los ya vendidos es resultado; los comprados después del corte no se reducen.
- El pago final lleva cantidad, costo y ajuste a cero.
- Nada se registra solo. Un aviso lista los pagos vencidos sin registrar. **La valuación no se confirma si hay uno pendiente** en una tenencia, salvo que se la excluya con motivo: el precio ya bajó por el pago y mostraría una pérdida que no existe.
- **Tampoco se confirma una compra, venta o transferencia** con fecha igual o posterior a un pago pendiente de esa tenencia: primero se registra el pago. Si no, el cobro quedaría rechazado por el orden. Una operación que espera el cierre se puede guardar, pero no confirmar hasta registrarlo.

## 5. Valor razonable

Es lo que ya hace la valuación de la base: diferencia entre valor de mercado y valor contable, con precio y cambio por separado. No se devenga interés.

Al cobrar, la amortización da de baja `valor contable × amortización / residual anterior`. La diferencia con lo cobrado es resultado. Para la renta hay dos criterios posibles **[contador]**:

*100.000 nominales, valor contable 62.000 (con 2.000 de interés corrido). Se cobra renta por 2.000 y amortización por 10.000 (10%). Después cotiza a 54.*

| Criterio | Renta | Amortización | Valuación siguiente | Total |
|---|---|---|---|---|
| **A. La renta es ingreso** | 2.000 | 3.800 | -1.800 | 4.000 |
| B. La renta reduce primero el valor contable | 0 | 4.000 | 0 | 4.000 |

El total es el mismo; cambia la cuenta y, si hay un cierre en el medio, el período. Propongo **A** como inicial, porque así funcionan hoy los dividendos. Queda en un método aislado.

## 6. Costo amortizado

La RT 54 lo define como medición inicial, más lo devengado, menos lo cobrado, con la tasa efectiva que iguala la medición inicial con los flujos por cobrar [2].

- **Tasa efectiva:** anual, `Σ pago / (1 + tasa)^(días/365) = costo`. Incluye los gastos de compra sin IVA, que en este método ya van al costo.
- **De quién es la tasa:** con FIFO, de cada lote. Con PPP, del conjunto: se recalcula en cada compra, transferencia recibida o cambio de método de costo, desde el valor contable de ese día y los pagos futuros.
- **Devengamiento:** en la valuación, `valor contable × ((1 + tasa)^(días/365) - 1)`. Va a intereses ganados, no a tenencia.
- **Devengar antes de operar:** toda compra, venta, transferencia o cobro devenga primero hasta su propia fecha, con su asiento. Sin esto, el interés se mezclaría con el resultado de la venta. Se cancela junto con la operación.
- **Cobro:** el valor contable baja por el importe **del cronograma**, sin resultado. La amortización baja el costo en proporción; el resto sale del ajuste acumulado. Si se cobra otro importe, la diferencia va a intereses ganados o perdidos. El pago final deja el valor contable en cero, con los centavos de redondeo en la misma cuenta.
- **CER:** la tasa efectiva es real y se calcula sobre importes sin ajustar. El ajuste es `valor real anterior × variación del coeficiente` y va a la "Cuenta de ajuste por índice" del perfil; el interés, a intereses ganados **[contador]**.
- **Moneda extranjera:** todo se calcula en la moneda de emisión y se convierte con el dólar del instrumento. Interés y diferencia de cambio van separados, el interés al cambio de la fecha **[contador]**.
- **Compra en otra moneda** (bono en USD pagado en pesos): el costo en USD es el importe dividido por la cotización del dólar del instrumento en la fecha. A costo amortizado, el movimiento del libro lleva ese importe en USD, y de ahí pasa al conjunto y al lote; así se conserva al recalcular después de una cancelación. Si falta la cotización, no se confirma **[contador]**.
- El **valor de mercado** se sigue mostrando en la posición, sin afectar la contabilidad.
- El método de medición queda **fijo desde la primera operación**, como el método de costo. Hoy se lee del perfil: cambiarlo con tenencias a mitad de camino mezclaría los dos métodos.
- El método "Costo" del perfil no se admite en bonos: la RT 54 (párr. 218 b) prevé valor razonable, cotización o costo amortizado para títulos de deuda.

## 7. Dólar

Los tipos de bono admiten MEP y CCL. Cada bono define el suyo, como los CEDEARs. Se usa en los asientos solo si el contador lo acepta (D-02).

Caso frecuente: comprar en pesos y vender la especie D. Compra de 100.000 nominales por $ 70.000.000; venta a USD 65 cada 100, USD 65.000.

| Dólar del bono | Venta en pesos | Resultado |
|---|---|---|
| MEP 1.200 | 78.000.000 | 8.000.000 |
| Oficial 1.100 | 71.500.000 | 1.500.000 |

La diferencia entre ese dólar y el del banco al cobrar sigue las reglas ya desarrolladas en la parte A.

## 8. Asientos

Documentos en el diario de inversiones del perfil; asientos en el diario Varios.

| Evento | Documento | Debe | Haber |
|---|---|---|---|
| Compra | Factura de proveedor | Inversiones | Inversiones a pagar |
| Cobro a valor razonable (criterio A) | Nota de crédito de proveedor | Inversiones a pagar 12.000 | Inversiones 10.000, intereses ganados 2.000 |
| Resultado de la amortización | Asiento | Inversiones 3.800 | Resultado por venta 3.800 |
| Cobro a costo amortizado | Nota de crédito de proveedor | Inversiones a pagar | Inversiones |
| Devengamiento | Asiento | Inversiones | Intereses ganados; ajuste por índice |
| Valuación a mercado | Asiento, el de la base | Inversiones | Resultado por tenencia |

En el cobro del ejemplo, Inversiones baja 6.200 (10.000 - 3.800), igual que el libro. Las retenciones van en su propio documento (D-12). Sin cuentas nuevas en el perfil: si el contador pide separar renta de bonos, se usa otro perfil.

## 9. Cambios técnicos

**Base** (los plazos fijos se actualizan con ella)
- `behavior`: valor "Bono", agregado por el módulo nuevo con `selection_add`.
- Tipo de operación por fuera de `sell` y `dividend`: baja costo y ajuste sin tocar la cantidad. El conjunto ya acepta movimientos `adjust`; hay que extender `investment.ledger._get_kind`, el reparto en lotes con su devolución al cancelar, y `_replay_dollars`, que hoy reparte los dólares del costo por ventas y transferencias.
- Valor contable propio por tenencia en la valuación, **sin reemplazar el precio**. Los plazos fijos lo hacen a través de `_get_prices`; en bonos eso ocultaría el valor de mercado.
- Devengamiento previo a cada operación, y control que otros módulos puedan sumar antes de confirmar.
- Motivo nuevo en las líneas de la valuación: "pago pendiente".
- Método de medición guardado en el conjunto de costo.
- `maturity_date`, `accrued_interest` (posición) e `index_result` (valuación) hoy son de `investment_term_deposit`. Pasan a la base para que los dos módulos los usen sin depender entre sí. Se prueba la actualización con datos y la desinstalación de cada módulo.

**Módulo de bonos**
- Modelos: cronograma, cobro (cabecera con chatter, enlazada a sus operaciones), ventanas de generador y de importación.
- Tipos iniciales, sin cuentas ni productos: bono soberano, bono provincial, obligación negociable y letra.
- Pantallas: menú **Inversiones > Bonos** (ficha con cronograma y tenencia); **Pagos de bonos** (lista y calendario). Chatter abajo en las grillas.
- Filtros de pagos: a cobrar, vencidos sin registrar, próximos 30 días. Agrupar por bono, entidad, moneda y mes. En la posición: vencimiento, interés corrido, residual y paridad como columnas opcionales.

**Permisos:** Lectura consulta. Operador registra cobros, como hoy los dividendos. Contador edita el cronograma, cancela y valúa. Administrador, además, los tipos. Regla por compañía en los cobros. Los métodos públicos nuevos se suman a `test_security_attacks.py`; el Excel usa los límites de las demás importaciones.

**Instructivo:** hojas de alta de un bono, cobro y costo amortizado, más las cuentas del perfil de bonos.

## 10. Límites conocidos
- **Desvalorización:** no se calcula. Un asiento manual en la cuenta de Inversiones rompería la regla mayor = posiciones. Mientras tanto, el contador debería usar una cuenta regularizadora aparte **[contador]**.
- El resultado por precio de un bono a valor razonable incluye el interés: no se informan por separado.
- La exactitud del costo amortizado depende del cronograma cargado. El módulo no lo compara con una fuente oficial.

## 11. Decisiones

**Aprobadas por Zinapsia (30/12/2026)**
1. **Alcance:** tasa fija, cupón cero y CER primero; tasa variable, dólar linked y duales después.
2. **Catálogo:** la lista completa, **sin cronogramas**: solo código, nombre, moneda y vencimiento. Los cronogramas se cargan por Excel o con el generador. Falta encontrar una fuente que se pueda usar: los términos de BYMA restringen redistribuir sus datos. Va en el último paso.
3. **Dólar inicial de los tipos de bono:** oficial, como el resto hasta resolver D-02. Cada bono lo puede cambiar.
4. **Medición inicial:** valor razonable. El costo amortizado se elige con otro perfil.

**Del contador (D-11)**
1. Renta a valor razonable: criterio A o B (sección 5).
2. Interés corrido pagado en la compra: dentro del costo, como se propone, o aparte.
3. Tasa efectiva anual sobre 365 días, y recálculo con PPP en cada compra.
4. CER: tasa real y ajuste separado del interés.
5. Dólar para pasar a USD una compra en pesos, y cambio aplicado al interés.
6. Desvalorización: cómo registrarla.
7. Efecto de cambiar un cronograma con tenencias.

Ninguna impide empezar: cada criterio queda en un método aislado con el valor propuesto. Todas se necesitan antes de usarlo en producción.

## 12. Orden de desarrollo

Con pausa y aprobación al final de cada paso.

1. **Base:** campos compartidos, movimiento de amortización, método de medición fijo y valor propio en la valuación. Sin cambios visibles.
2. **Bono y cronograma:** módulo nuevo, tipos, ficha, generador, Excel, residual, interés corrido y paridad. Compra, venta y valuación a mercado.
3. **Cobros** a valor razonable, avisos y control en la valuación.
4. **Costo amortizado** en pesos y en moneda extranjera. Desarrollado, sin desvalorización (`DECISIONS.md`, 31/12/2026).
5. **CER.** Parte A, datos, feriados y cobros a valor razonable: desarrollada. Parte B, costo amortizado y carga inicial: desarrollada.
6. **Bonos previos** (carga inicial). Desarrollado.
7. **Catálogo** e instructivo.

Con los pasos 1 a 3 ya se puede probar un bono a valor de mercado completo.

## 13. Casos de aceptación

Bonos inventados. En todos: Inversiones = conjunto de costo = libro.

| Caso | Datos | Resultado esperado |
|---|---|---|
| B-01 (UAT-05) | 10.000 nominales a 80 | 8.000 |
| B-02 | Mismo bono con residual 80 y precio 60 | Valor de mercado 6.000, sin aplicar el residual |
| B-03 | Cobro de la sección 5, criterio A | Renta 2.000; amortización 3.800; valor contable 55.800; valuación a 54: -1.800 |
| B-04 | B-03 en dos cuentas, 60.000 y 40.000 nominales, costo unificado | Resultado de la amortización 2.280 y 1.520 |
| B-05 | Pago final | Cantidad, costo y ajuste en cero |
| B-06 | Cancelar el cobro de B-03 | Valor contable 62.000, lotes incluidos |
| B-07 | Cobrar dos veces la misma fila, o salteando una | Rechazado |
| B-08 | Valuar con un pago vencido sin registrar | Bloqueado, salvo exclusión con motivo |
| B-09 | Cupón cero: costo 80.000, paga 100.000 a 730 días | Tasa 11,8034%; a 365 días, 89.442,72 |
| B-10 | B-09, venta de la mitad por 46.000 a los 365 días, sin valuación previa | Interés 9.442,72; resultado de la venta 1.278,64; queda 44.721,36 |
| B-11 | Costo 95.000; paga 10.000 a 365 días y 110.000 a 730 | Tasa 12,9973%; interés 12.347,45 y 12.652,55; tras el primer cobro, 97.347,45 |
| B-12 | Costo 98.000; paga 60.000 (50.000 de amortización) y 55.000 (50.000) | Tasa 11,5403%; interés 11.309,52 y 5.690,48; tras el primer cobro, 49.309,52 |
| B-13 | B-11 en USD, cambio 1.000 y 1.200, a 365 días antes de cobrar | Interés 14.816.940; cambio 19.000.000; valor contable 128.816.940 |
| B-14 | CER: costo 96.000 con coeficiente 1,2; 100.000 reales a 730 días; a 365 días, coeficiente 1,5 | Ajuste 24.000; interés 14.164,08; valor contable 134.164,08 |
| B-15 | B-14 sin el CER de la fecha | No se valúa |
| B-16 | Compra en pesos y venta en dólares (sección 7) | MEP 8.000.000; oficial 1.500.000 |
| B-17 | Carga inicial: valor contable 78.571,43; queda un pago de 88.000 a 365 días | Tasa 12%; interés 9.428,57 |
| B-18 | Bono a costo amortizado, con precio y sin precio | Con precio, la posición muestra el valor de mercado, sin asiento por precio. Sin precio, devenga igual |
| B-19 | Amortizaciones que no suman 100; fila ya cobrada modificada | Rechazado |
| B-20 | Dos compañías con el mismo bono compartido | Cobros independientes y sin acceso cruzado |
| B-21 | Actualizar con plazos fijos UVA cargados | Vencimiento, interés y ajuste sin cambios |
| B-22 | Venta posterior a un pago sin registrar | Rechazada hasta registrar el pago |
| B-23 | B-11, cobrando 9.900 en lugar de 10.000 | Valor contable 97.347,45; intereses perdidos 100 |
| B-24 | 100.000 nominales en el corte, 40.000 vendidos antes del pago | Se cobra por 100.000; el valor contable baja solo por 60.000 |

## 14. Fuentes

1. Resoluciones de emisión de BONCER, por ejemplo la [Resolución Conjunta 14/2023](https://www.argentina.gob.ar/normativa/nacional/norma-380565/texto). Visto en resultados de búsqueda: la condición de cada bono se confirma en su propia resolución.
2. [RT 54, texto ordenado por la RT 59](https://consejo.org.ar/storage/attachments/Resolucion%20Tecnica%20N%2054%20%28TO%20RT%2059%20y%20modi-7TbUsld18i.pdf), párr. 214 a 225 y glosario ("Costo amortizado", "Tasa efectiva"). Leído el 29/12/2026.

**Sin confirmar:** condiciones exactas del AL30, regla general de la fecha de corte de los pagos y fuente del catálogo.
