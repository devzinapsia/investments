# Decisiones — investments

Estado: abierta / decidida (fecha). El agente no resuelve una abierta por su cuenta.

## Abiertas

| ID | Decisión | Responde | Bloquea |
|---|---|---|---|
| D-11 | Bonos: desvalorización (`etapa-3-bonos-diseno.md`, sección 11). El CER está decidido (31/12/2026); lo valida el contador de cada cliente | Contador | Calcularla en el módulo |
| D-03 | Fórmula del ajuste por inflación | Contador | Etapa 5 |
| D-04 | Tratamiento de los CEDEARs en Ganancias | Asesor fiscal | Etapa 5 |
| D-05 | Primer conector (IOL o PPI) y sus términos de uso para un producto de terceros | Zinapsia | Etapa 4 |

## Decididas (25/12/2026)

| Decisión | Detalle |
|---|---|
| Repositorio | `investments`, rama `19.0`. Público |
| D-06, licencia | AGPL-3, la misma que Gestión de tarjetas de crédito |
| Edición | Los clientes usan Enterprise; la base depende solo de `account` |
| Compra y venta | Factura y nota de crédito de proveedor a la entidad, con producto que define la cuenta |
| Cargos | Factura fiscal separada de la del activo |
| Fondos | Transferencia interna estándar de Odoo |
| Resultados | Cuentas de intereses ganados e intereses perdidos obligatorias; el resto, opcionales |
| Medición | FCI por valor de cuotaparte; CEDEARs a cotización |
| Costo | PPP o FIFO, por cuenta o unificado. Inicial: PPP por cuenta |
| Parámetros | Instrumento, tipo, ajustes globales |
| Publicación | Automática o borrador, en Ajustes. Inicial: automática |
| Operaciones retroactivas | Se rechazan |
| Dólar | Oficial, MEP y CCL; los dos últimos en tabla propia. Contable inicial: oficial |
| Módulos | Separados por comportamiento |

### Etapa 1, paso 1 (25/12/2026)

| Decisión | Detalle |
|---|---|
| Contabilidad primero | El módulo se implementa sobre una contabilidad ya definida. Diarios (incluidos los de cada moneda), cuentas y monedas se crean en Contabilidad; el módulo solo los selecciona y nunca los crea |
| Ajustes | Pantalla propia (`investment.settings`), porque los ajustes generales exigen administrador del sistema |
| Parámetros del tipo | `company_dependent`, igual que en el instrumento |
| Edición de maestros | Instrumentos y especies: Contador y Administrador. Tipos, cuentas en entidades, perfiles y parámetros: solo Administrador |
| Permisos contables | Lectura y Operador: ninguno. Contador y Administrador: `account.group_account_user`. Revisar "Registrar pago" del Operador en el paso 3 |
| Método de medición | Se define en el perfil contable y se hereda a través de él |
| Productos | Los campos de producto de perfil, tipo e instrumento van en el paso 3 |
| Aviso de cuenta puente y modelo de conciliación | Paso 3 |
| Historial | Chatter también en tipos y perfiles. En registros compartidos, el mensaje indica la compañía y lo ven las demás |
| Compañía de los maestros | Fija desde el alta, para que nadie mueva registros a otra compañía. Un instrumento solo puede pasar de una compañía a compartido |
| Tipos iniciales | Fuente en inglés ("Stock", "CEDEAR") y traducción "Acción" |
| D-07, asistente para cambiar método o alcance del costo con operaciones cargadas | Hecho en la etapa 2, paso 7. Un cambio en Ajustes sigue afectando solo a los instrumentos sin operaciones (E1-13) |

### Etapa 1, paso 2 (25/12/2026)

| Decisión | Detalle |
|---|---|
| Transferencia con PPP | El pool y el libro mueven el costo promedio. Los lotes conservan fecha y costo originales, como trazabilidad |
| Cargos en el costo | Solo los de compra, sin IVA, y si no se mide a valor razonable. Los de venta y los que la entidad factura aparte van a gastos. **A validar con el contador** |
| Fecha de la cancelación en el libro | La de la operación original. Se rechaza si el período está bloqueado |
| Método y alcance | Fijos por compañía e instrumento desde la primera operación. Si se cancelan todas, se vuelven a tomar los parámetros |
| Fecha que manda | La de concertación, para el orden y los bloqueos. No se aceptan fechas futuras |
| Tipo de cambio | Propone el oficial. Si no hay, es obligatorio cargarlo: nunca se usa 1 |
| Monedas mezcladas en PPP | No se separa la diferencia de cambio hasta que la tenencia vuelva a cero |
| Boleto repetido | Se rechaza por cuenta, salvo que la operación anterior esté cancelada |
| Cancelación | Solo la última operación del pool; en transferencias, de los dos |
| Numeración | `OPI/<año>/<número>`, una secuencia por compañía. No se usa `INV/` porque es el prefijo habitual de las facturas |
| Migración | De `19.0.1.0.0` a `19.0.1.1.0` no hay script: solo se agregan tablas. Actualización probada con maestros cargados |

### Etapa 1, paso 3 (25/12/2026)

| Decisión | Detalle |
|---|---|
| Cuenta de Inversiones | Fija por compañía e instrumento desde la primera operación, igual que el método de costo |
| Producto del activo | En el tipo, con excepción por instrumento. Servicio cuya cuenta de gastos es de activo, sin moneda propia |
| Productos de cargos | Lista en el perfil. El Operador solo elige de ahí, así no define cuentas |
| Fecha contable | La de concertación. Odoo correría las facturas de fechas pasadas |
| Factura de cargos | Con documentos fiscales queda en borrador hasta completar tipo y número. Si el período está bloqueado, va al siguiente abierto |
| Protección | Importes y estado de los documentos solo cambian desde la operación. Contabilidad puede publicarlos y completar el comprobante |
| Cancelación | Borradores: se anulan. Publicados: se revierten con su fecha, sin conciliar. Cargos fiscales publicados: primero la nota de crédito de la entidad |
| Registrar pago | Solo Contador y Administrador. Al Operador habría que darle Facturación |
| Liquidada | Automática: documentos publicados y sin saldo. Vuelve a Confirmada si se rompe la conciliación |
| Carga inicial sin asiento | Casilla en la operación |
| Diferencia de cambio del pago | La genera Odoo, con las cuentas de la compañía |
| Analítica | Distribución opcional en la operación, para cargos y resultados. Nunca en la cuenta de Inversiones. Sin campo de proyecto: se usa su cuenta analítica |
| Operaciones del paso 2 | No se les crean documentos. Se pueden cancelar |

### Etapa 1, paso 4 (25/12/2026)

| Decisión | Detalle |
|---|---|
| Fecha de la posición | La de concertación, aunque no esté pagada. No se aceptan fechas futuras |
| Operaciones canceladas | No aparecen, tampoco en fechas pasadas |
| Costo unificado | Cada cuenta muestra su cantidad al costo promedio de la compañía. Una línea toma la diferencia de centavos |
| Totales | Cantidad y costo unitario solo se suman para un mismo instrumento. Si se mezclan, quedan vacíos |
| % de cartera | Sobre el costo total de la compañía a esa fecha, aunque haya filtros. En la etapa 2 podrá ser sobre valor de mercado |
| Moneda | Costo en la moneda de la compañía y, opcional, en la original. El selector pesos, dólar oficial, MEP y CCL va en la etapa 2, como prioridad: MEP y CCL necesitan su tabla de cotizaciones |
| Kanban y vencimiento (FRD 6) | No se incluyen: el vencimiento llega con renta fija y el kanban no suma sin precios |
| Método y alcance en el instrumento | Con operaciones cargadas se muestran los que fijó la primera, no los de los parámetros |

### Etapa 1, paso 5 (25/12/2026)

| Decisión | Detalle |
|---|---|
| Fecha de corte | Única por archivo: fecha de las operaciones y de los asientos. La compra original queda en el lote y ordena el FIFO |
| Costo | Manda el costo total, exacto al centavo. El precio unitario es informativo |
| Todo o nada | Con una fila con error no se carga ninguna. Al importar se vuelve a leer el archivo |
| Referencia | Obligatoria y única por cuenta, salvo operaciones canceladas. Evita cargar dos veces el mismo archivo |
| Tipo de cambio | Obligatorio en otra moneda. Nunca se completa con el actual |
| Maestros | No se crean desde el archivo. Si un número de cuenta o un ticker se repite, se usa el nombre de la cuenta o el ISIN |
| Límites | `.xlsx` sin macros ni fórmulas, 5 MB y 500 filas. Se habían propuesto 2.000, pero tardaban 188 segundos y Odoo corta a los 120 (o a los 60 de procesador). Con 500: 38 y 18 |
| Migración | De `19.0.1.3.0` a `19.0.1.4.0` no hay script: solo se agregan dos columnas vacías |

### Etapa 2 (25/12/2026)

Diseño aprobado con sus seis decisiones (`etapa-2-diseno.md`). Detalles definidos al desarrollar, a revisar en la prueba:

| Decisión | Detalle |
|---|---|
| Precio en otra moneda | Pasa a pesos al dólar oficial y después al dólar elegido. Una especie en USD vista en MEP no muestra su propio precio en USD. Aislado en `_get_price_rate` |
| Costo en dólares | Cada compra a la cotización de su fecha. Un split o un cambio de regla no lo modifican |
| % de cartera | Sobre el valor de mercado total de la compañía |
| Orden de la valuación | Se valúa antes de cargar las operaciones del período siguiente. Una tenencia con operaciones posteriores no se puede valuar |
| Precio usado | Si una valuación confirmada lo usó, no se cambia ni se borra hasta revertirla |
| FCI | Importe exacto opcional. El valor de cuotaparte puede diferir hasta 0,1 % del que surge de importe y cuotapartes (`PRICE_TOLERANCE`) |
| Especie por defecto | Todo instrumento nuevo tiene una, con ticker, ISIN o nombre, para poder cargarle precio |
| Dividendo | Por unidad, sobre la tenencia de la cuenta a la fecha de registro. No bloquea ni es bloqueado por otras operaciones |
| Split | Uno por instrumento y compañía, solo Contador. Los precios anteriores dejan de usarse |
| Cambio de método o alcance | Es una operación más, solo Administrador, con fecha y motivo. Costo total, valor contable y costo en dólares no cambian y no hay asiento. De PPP a FIFO, cada lote toma el costo promedio |
| Cancelar un split o un cambio de regla | Solo si no hay ningún movimiento posterior del instrumento en la compañía, en ninguna cuenta |
| Pantallas | En los formularios con grilla, el chatter va abajo y la hoja usa todo el ancho. Las valuaciones llevan chatter |

### Etapa 3 (26/12/2026)

| Decisión | Detalle |
|---|---|
| Dólar por instrumento | Cada CEDEAR o bono define si usa MEP o CCL. Acciones, fondos y plazos fijos, siempre el oficial. Su uso en los asientos sigue sujeto a D-02 |
| Cierre de la rueda | Una venta puede tener que esperar el cierre para conocer la cotización. Forma aprobada en `etapa-3-diseno.md` |
| Staging | La prueba se hace más adelante, con todas las etapas juntas |
| Plazos fijos en moneda extranjera | En cualquier moneda, por ejemplo pesos, dólares y euros, contra el diario de banco de esa moneda. Siempre con la cotización oficial: MEP y CCL no se aplican a plazos fijos |

### Etapa 3, paso 4 (26/12/2026)

| Decisión | Detalle |
|---|---|
| Acciones | Tipos separados. Argentinas: moneda de la compañía y dólar oficial. Del exterior: dólares y CCL inicial, que se puede cambiar. Definición de Zinapsia; su uso en el balance sigue abierto (D-02) |
| MEP y CCL | Por ahora solo CEDEARs y acciones del exterior. Bonos, más adelante |
| Parámetros del tipo | Se siguen heredando. El tipo muestra el valor en uso de método, alcance y perfil |
| Plazos fijos | Siempre dólar oficial, en cualquier moneda, contra el diario bancario de esa moneda |
| Desinstalar plazos fijos | Las tenencias y sus documentos quedan en la base como instrumentos comunes |
| Catálogo de instrumentos | Zinapsia decidió incluir en el módulo la lista completa de acciones argentinas, CEDEARs y fondos, con su sociedad gerente. Para bonos se aplica el mismo criterio. Se carga lo que elige el usuario: ningún instrumento se crea al instalar. Desde el 31/12/2026 se edita y se busca lo nuevo (ver al final) |
| Fuentes del catálogo | Datos del 23/12/2026. Códigos: BYMA. Nombres de CEDEARs: listados públicos de EE. UU. Fondos: planilla diaria de CAFCI. Los términos de BYMA prohíben reproducir su contenido y piden licencia para redistribuir datos; Zinapsia lo sabía al decidir. No se encontraron los de CAFCI |
| Qué queda afuera del catálogo | Variantes de plazo, derechos de suscripción, códigos sin cotización confirmada, códigos que hoy son de otra empresa y fondos en liquidación. Se pueden crear a mano |
| `account_payment_authorization_payment_pro` | No se tiene en cuenta: sin adaptaciones ni pruebas con ese módulo. Instalado, borra el vínculo entre el pago y la factura, y el control de doble pago no funciona si el diario no tiene cuenta de pagos pendientes |
| Valor contable en la carga inicial | Opcional, en moneda de la compañía. En una tenencia en moneda extranjera, si difiere del costo, precio y diferencia de cambio quedan juntos hasta venderla toda, también para las compras posteriores del mismo instrumento. A validar con el contador (D-10) |

### Etapa 3, paso 5 (26/12/2026)

| Decisión | Detalle |
|---|---|
| Inversiones previas | Una empresa puede empezar con inversiones vigentes y hay que poder cargarlas. Entran a una fecha de corte por su valor contable, con o sin asiento. Solo Contador |
| Plazo fijo vigente | Se registra como carga inicial, sin factura ni pago. Se proponen el interés devengado y la cotización oficial al corte; los dos se pueden corregir. El interés no puede superar el del vencimiento |
| Importación de plazos fijos | Archivo propio, hasta 300 filas. El certificado es obligatorio y evita cargar dos veces el mismo |
| Orden de lo que falta | UVA, precancelación (solo UVA) y renovación. Plan aprobado en `etapa-3-diseno.md` |
| Migración | De `19.0.1.15.0` a `19.0.1.16.0`, y de `19.0.1.0.0` a `19.0.1.1.0` en plazos fijos, no hay script: solo se agregan columnas vacías |
| Plazo fijo UVA | El UVA de constitución queda guardado en el plazo fijo. El ajuste va a la "Cuenta de ajuste por índice" del perfil; vacía, a las de intereses. Al cobrar, ajuste e interés se pueden corregir para coincidir con el banco. Asientos a validar con el contador (D-10) |
| Falta un valor UVA | No se valúa ni se propone el cobro, salvo que se escriban los importes a mano. Nunca se usa el de otro día |
| Precancelación | Solo UVA. Interés simple sobre el capital original a la tasa del certificado, sin ajuste. Lo devengado de más vuelve a las cuentas donde se registró, no a intereses perdidos. La reversión va a la fecha de la precancelación, aunque lo devengado sea de un ejercicio anterior o de la carga inicial. No se controla el plazo mínimo. A validar con el contador (D-10) |
| Registro tardío de la precancelación | Se puede cargar después del vencimiento, con la fecha real. El plazo fijo queda "Cobrado", con la marca "Precancelado" |
| Migración de UVA | A `19.0.1.17.0` en la base y `19.0.1.3.0` en plazos fijos no hay script. A `19.0.1.2.0` en plazos fijos, el script completa el interés cobrado de los ya cobrados. La plantilla de Excel de plazos fijos suma tres columnas |

**Supuesto a confirmar con un certificado real:** al precancelar, el banco no paga nada del ajuste UVA. El interés se puede corregir a mano.

**Renovación (29/12/2026), desarrollada.** Los asientos se validan con el contador (D-10).
- Se usa la ventana de cobro. Cierra el anterior y constituye el nuevo en un solo paso, con la misma fecha y en la misma moneda.
- "Al vencer" solo propone la opción. Ninguna tarea automática renueva ni registra asientos.
- Con intereses incluidos, el capital nuevo propuesto es capital más intereses, menos retenciones sin impuestos.
- La nota de crédito, la factura nueva y la de retenciones se compensan entre sí. Si alguna queda en borrador, se compensa al publicarse. Con alguna en borrador, también la de retenciones que espera su número, no se puede registrar el pago; conciliar desde el extracto sí.
- Para deshacer, primero se cancela el plazo fijo nuevo; el anterior queda cobrado. No se puede anular el cobro del anterior con el nuevo vigente.
- A `19.0.1.4.0` en plazos fijos no hay script: solo se agregan columnas.

**Renovación en UVA (decidido por Zinapsia, 29/12/2026):** "renovar capital" es el capital ajustado. El importe se puede cambiar.

**Bonos (decidido por Zinapsia, 30/12/2026).** Diseño aprobado en `etapa-3-bonos-diseno.md`. Los asientos se validan con el contador (D-11).
- Primero tasa fija, cupón cero y CER. Tasa variable, dólar linked y duales, después.
- El catálogo lleva la lista completa sin cronogramas. Fuente: ver al final, **Catálogo de bonos**.
- Dólar inicial de los tipos de bono: oficial. Cada bono lo puede cambiar.
- Medición inicial: valor razonable.

**Bonos, paso 1 (30/12/2026), desarrollado.**
- El método de medición queda fijo con la primera operación, para todos los instrumentos. Al actualizar, cada tenencia toma el de su perfil en ese momento.
- El pago de renta y amortización es un tipo de operación nuevo. No se puede crear, confirmar ni cancelar a mano: solo lo hace el cobro del bono, para todas las cuentas juntas.
- Con costo unificado, cada cuenta toma su parte del valor anterior al pago. El orden entre cuentas no cambia el resultado. La excepción es el último pago con FIFO: cada cuenta consume los lotes más antiguos, como en una venta, y el orden cambia la parte de cada una, pero no el total.
- El último pago deja la tenencia de la cuenta en cero.
- Vencimiento, interés devengado y ajuste por índice son columnas de la base. El filtro "Plazos fijos" busca por tipo y no por vencimiento.

**Bonos, paso 2 (31/12/2026), desarrollado.**
- Interés corrido: la renta del próximo pago por los días transcurridos sobre los del período. No usa la tasa, así sirve para importes editados o importados. El día de pago vuelve a cero. Un pago que es solo amortización no corta el período.
- 30/360 es la variante europea: el día 31 cuenta como 30. En el generador, un período entero vale siempre lo mismo, aunque termine en febrero.
- El generador y el Excel reemplazan todo el cronograma, solo si las amortizaciones suman 100. A mano puede quedar incompleto: los valores calculados quedan vacíos.
- Paridad: un precio en otra moneda se convierte con el dólar del bono. Sin cotización, queda vacía.
- Los bonos se operaban solo a valor razonable. El costo amortizado se habilitó en el paso 4; el CER, en el 5.
- La posición calcula la paridad en la base, para cualquier instrumento que informe su valor técnico.

**Bonos, paso 3 (31/12/2026), desarrollado.**
- Un cobro por pago y compañía, con todas las cuentas. Registra el operador y anula el contador.
- La amortización baja el valor de lo que se tenía a la fecha de corte y se conservó: el saldo mínimo de la cuenta desde entonces. Lo vendido y vuelto a comprar cuenta como nuevo. Con FIFO solo toma lotes comprados hasta el corte; con promedio no se distinguen.
- FIFO con costo unificado: una venta de otra cuenta consume los lotes más antiguos. Si queda menos valor del corte que nominales cobrados, el resto de la amortización es resultado. A validar con el contador (D-11).
- La parte del capital sale siempre del cronograma, aunque se corrija el importe cobrado.
- Un pago pendiente frena la valuación del bono, salvo exclusión con motivo, y las operaciones desde la fecha de pago. Se controla por compañía, no por cuenta.
- Con un cobro en cualquier compañía, también en borrador, las filas hasta esa fecha quedan fijas.
- Los avisos son actividades en el bono, una por pago y compañía, para una sola persona elegida en Ajustes.
- El botón se llama "Registrar cobro", para no confundirlo con "Registrar pago" de las operaciones, que es el del banco.
- A `19.0.1.20.0` en la base y `19.0.1.1.0` en bonos no hay script: tablas y columnas nuevas, y la moneda de cada pago la completa Odoo.
- Al desinstalar, las operaciones de los cobros quedan y ya no se pueden anular.

**Calendario de Odoo (decidido por Zinapsia, 31/12/2026), desarrollado.** Módulo `investment_portfolio_calendar`.
- Las personas a las que se les actualiza el calendario se eligen en Ajustes: pueden ser varias. Ellas ven los eventos y reciben la alarma.
- Los eventos muestran importes. Si alguien sincroniza su calendario con Google u Outlook, esos importes salen de Odoo: se acepta.
- Alarma por defecto: notificación de Odoo un día antes. Se cambia en Ajustes por cualquiera de Calendario.
- Un evento que la persona borra no se vuelve a crear. Lo cobrado queda como "Cobrado", con el importe real.
- Un evento privado por persona, sin invitaciones, para los próximos 12 meses. Solo informa y no considera feriados. Las actividades de aviso siguen igual.
- La base define `res.company._get_investment_due_dates` y cada módulo de activos informa sus fechas. `investment.calendar.entry` guarda qué evento tiene cada persona y lo último que se escribió: así se respeta lo que la persona cambia.
- Límites de Odoo: la alarma de un día antes de un evento de todo el día empieza a las 5 en Argentina, y el buscador encuentra eventos privados de otros por el texto del título.
- Los pagos de bonos se identifican por bono y fecha: recargar el cronograma conserva los eventos. Si cambia la fecha de un pago, se crea otro evento, aunque la persona hubiera borrado el anterior.
- Al desinstalar, se borran sus eventos.

**Bonos, paso 4, costo amortizado (decidido por Zinapsia, 31/12/2026), desarrollado.** El contador de cada cliente lo valida antes de producción.
- **Tasa efectiva:** anual sobre 365 días, con los gastos de compra incluidos. Los que la entidad factura aparte no se conocen al comprar: van a gasto y no entran en la tasa.
- **Varias compras:** con PPP, una sola tasa que se recalcula en cada compra; con FIFO, una por lote.
- **Bono en USD pagado en pesos:** el costo pasa a USD con el dólar del bono de la fecha de compra. Sin cotización no se confirma.
- **Interés en moneda extranjera:** al tipo de cambio de la fecha. La diferencia de cambio va aparte.
- **Cambio de cronograma:** no se toca lo registrado y la tasa se recalcula desde el último valor registrado (última valuación u operación), no desde el día en que se edita. Confirmado por Zinapsia el 31/12/2026. Para que rija desde ese día, valuar antes.
- **Desvalorización:** fuera de este paso. El contador la registra a mano y no se refleja en la posición. Se sugiere una cuenta regularizadora aparte.
- La tasa no se guarda: se calcula desde el valor contable y los pagos que faltan. Así una anulación no tiene nada más que restaurar.
- El interés previo a una operación es un movimiento del libro marcado como interés devengado, con su propio asiento con fecha de la operación. Se revierte con ella. Con un período cerrado, la operación se rechaza.
- Las transferencias y los cambios de costo también devengan.
- La diferencia entre lo cobrado y el cronograma, y la renta de lo vendido después del corte, van a intereses.
- La tasa de la posición es la actual: a una fecha pasada queda vacía.
- **Defecto conocido, anterior a este paso:** con 1.000 millones de nominales o más, el redondeo de Odoo con 6 decimales puede rechazar un cobro por diferencia de tenencia. Se corrige aparte.
- Sin script de migración: columnas nuevas y dos restricciones que Odoo actualiza.

**Criterios contables (decididos por Zinapsia, 31/12/2026).** Cierran D-01, D-02, D-08, D-09, D-10 y la parte de D-11 ya desarrollada. El contador de cada cliente revisa las cuentas elegidas antes de usarlo en producción.
- **MEP y CCL (D-02):** queda como está. La contabilidad se lleva en la moneda de la compañía; el dólar de cada instrumento solo convierte a esa moneda lo que cotiza en dólares. No se agrega nada más.
- **Comprobante de los cargos (D-01):** el que emita cada entidad. La factura tiene que poder ir a un diario fiscal o a uno no fiscal, con valores por defecto en Ajustes. Desarrollado: se busca primero en la cuenta en entidad, después en el perfil y por último en Ajustes.
- **Valuación y venta (D-08):** la diferencia de valor va a resultados, con precio y tipo de cambio separados. La venta se mide sobre el valor contable.
- **Cargos de compra:** gasto a valor razonable; parte del costo con los otros métodos.
- **Dividendos (D-09):** nota de crédito de la entidad contra ingresos por dividendos.
- **Plazos fijos (D-10):** devengamiento, ajuste UVA, precancelación y renovación, como están.
- **Carga inicial (D-10):** entra al valor contable. La cuenta de contrapartida tiene que tener un valor por defecto en Ajustes. Desarrollado: el perfil puede tener otra.
- **Bonos (D-11):** la renta es ingreso al cobrarla y la amortización baja el valor contable en proporción. El interés corrido de la compra queda dentro del costo.
- **Bonos previos (paso 6):** la carga inicial toma por defecto el costo **restante**; el original se elige. Con el original se descuenta solo lo amortizado desde la compra: costo × residual al corte / residual al comprar. Un pago con la misma fecha que la carga se toma como ya cobrado. Uno en curso se cobra si la fecha original de compra es igual o anterior a su fecha de corte.
- **Retenciones (D-12):** son impuestos que la entidad descuenta de lo que paga, no una compra. Van separadas de las comisiones, en su propio documento y en un diario no fiscal, sin impuestos. El producto se marca como **Retención de inversiones**. Sin la marca siguen en la factura de cargos, como antes.

**Cantidades grandes (31/12/2026), corregido.** Base `19.0.1.25.0`, bonos `19.0.1.5.0`.
- Desde unos 280 millones de unidades, el redondeo de Odoo con 6 decimales sumaba 0,000001 a algunas cantidades, y desde 1.000 millones, a todas. Un cobro o una venta total podían rechazarse.
- Las cantidades usan un campo propio (`investment_portfolio/fields.py`) que redondea exacto. Por debajo de 100 millones el cálculo es el de siempre.
- Límite: por encima de unos 4.000 millones, un número no guarda 6 decimales. Las cantidades enteras son exactas.
- Sin script de migración: el tipo de columna no cambia. Una cantidad grabada antes con la millonésima de más no se corrige sola: hay que cancelar y volver a cargar la operación.

**Bonos, paso 5, CER (plan aprobado por Zinapsia, 31/12/2026).** El contador de cada cliente valida la decisión 1.
1. Tasa real. El ajuste va a la "Cuenta de ajuste por índice" y el interés a intereses ganados, como en los plazos fijos UVA.
2. Al valuar u operar se usa el CER de 10 días hábiles antes, el mismo plazo que en los pagos. El plazo se puede editar por bono, y la fecha, en cada pago.
3. Lista de feriados en Configuración, con aviso si falta el año.
4. Cada registro guarda el coeficiente que usó. Corregir después un CER no cambia lo contabilizado.
5. Sin el CER de la fecha no se valúa ni se confirma. Nunca se usa el de otro día.
6. Pagos futuros sin CER publicado: importe sin ajustar, con esa aclaración.
7. Un ajuste negativo va a la misma cuenta.
- Solo bonos en pesos. Orden: A) datos, feriados y cobros a valor razonable; B) costo amortizado, carga inicial e instructivo. Pausa al final de cada parte.

**Bonos, paso 5, parte A (31/12/2026), desarrollado.** Bonos `19.0.1.6.0`, base `19.0.1.26.0`, se actualizan juntos.
- El cronograma se carga sin el ajuste. El valor residual tampoco se ajusta: es la parte del capital que falta devolver.
- La fecha del CER se calcula siempre, así los feriados que se cargan después cuentan. Solo se guarda la que se escribe a mano en un pago.
- Los feriados son una lista única, sin compañía: son los del país, y los bonos pueden ser compartidos. La carga el contador.
- El CER es de cada compañía, como el UVA. La moneda del bono tiene que ser la de la compañía.
- El cobro guarda fecha, índice y coeficiente. Si cambian con el cobro en borrador, hay que proponer los valores de nuevo.
- A costo amortizado se rechaza hasta la parte B. El ajuste no se puede cambiar si el bono tiene operaciones a costo amortizado.
- El Excel del cronograma tiene una columna más, opcional. Las planillas anteriores sirven.
- El generador conserva las fechas del índice escritas a mano. Una planilla con otra fecha para un pago ya cobrado se rechaza.

**Revisión del código (31/12/2026).** Base `19.0.1.26.1`, plazos fijos `19.0.1.7.1`, bonos `19.0.1.6.1`, se actualizan juntos. Sin cambios de importes, asientos ni reglas.
- Única diferencia, sin efecto en los asientos: con FIFO, si el precio está en otra moneda que la compra, el ajuste informativo en moneda original de cada lote se redondea con la moneda del lote. Antes usaba la del precio. Solo se nota si las dos monedas tienen distinta cantidad de decimales.
- No hace falta otro módulo base: `investment_portfolio` ya lo es, y el resto depende de él. Un segundo obligaría a mover modelos e identificadores con migración, sin ganar nada.
- A la base pasa lo que dos o más modelos repetían: bloqueo del registro, numeración, registro de los rechazos y redondeo de los lotes. Lo que usa un solo módulo queda en ese módulo (los feriados, en bonos).
- Las valuaciones, los plazos fijos y los cobros de bonos también dejan en el log sus rechazos, como pide `docs/SECURITY.md`.
- Archivos nuevos en la base: `investment_operation_holding.py` (consumo de lotes), `investment_position_dollar.py` y `dollar_replay.py` (costo en dólares).

**Bonos, paso 5, parte B (31/12/2026), desarrollado.** Base `19.0.1.27.0`, bonos `19.0.1.7.0`, se actualizan juntos.
- La tasa efectiva es real: valor contable sin ajuste contra los pagos sin ajuste. El ajuste es el valor contable anterior por la variación del CER, y el interés es el resto.
- El libro guarda el **valor del índice** de cada movimiento, no el coeficiente. Así, corregir un CER no cambia lo registrado: la diferencia entra en el ajuste siguiente. Corregir el índice base cambia la tasa desde ahí, como un cambio de cronograma, y no crea un ajuste falso.
- El día de un pago se usa el CER de ese pago, aunque su fecha se haya escrito a mano. Así el cobro no deja diferencia.
- Dos operaciones del mismo día usan el mismo índice, salvo que la segunda sea un cobro con otra fecha.
- En la carga inicial, el valor contable tiene que incluir el ajuste. Si falta, avisa y deja seguir: el contador decide.
- El asiento de interés previo a una operación lleva una línea más, la del ajuste. Sin cuenta de ajuste usa las de intereses, según el signo.
- La operación y la valuación en borrador también avisan si faltan los feriados del año.
- Sin script de migración: las columnas nuevas del libro quedan vacías en los movimientos anteriores y nadie las lee. El índice guardado solo se usa en bonos CER a costo amortizado, que antes no se podían operar.

**Fuentes públicas y catálogo editable (31/12/2026), desarrollado.** Base `19.0.1.28.0`, bonos `19.0.1.8.1`, se actualizan juntos.
- **La fuente la elige el usuario** en Ajustes, por compañía. Vacía, no se busca nada. Para sumar otra: un adaptador en `sources/` y su valor en la selección.

| Dato | Fuentes | Inicial | Cuándo |
|---|---|---|---|
| UVA y CER | BCRA, API de estadísticas monetarias v4.0 (series 31 y 30) | BCRA | Botón y tarea diaria |
| Fondos del catálogo | CAFCI, planilla diaria | CAFCI | Botón |
| Acciones y CEDEARs | BYMA | Vacía | Botón |
| Bonos y letras nacionales | Secretaría de Finanzas, planilla mensual (licencia CC BY 4.0) | Secretaría de Finanzas | Botón |
| Feriados | BCRA (bancarios) o Ministerio del Interior (nacionales) | BCRA | Botón |

- **BYMA** arranca vacía: sus términos prohíben usar su contenido sin autorización y piden licencia para uso comercial. La elige quien la tenga. Las bases neutralizadas la pierden. No es una API documentada y no se probó en vivo desde el módulo.
- **Feriados:** el 10/11/2026 fue feriado bancario según el BCRA, y local según el calendario nacional. **Decidido por Zinapsia (31/12/2026): para el CER se usa el BCRA.** Es el valor inicial desde bonos `19.0.1.8.1`, y la actualización cambia a BCRA las compañías que tenían el Ministerio.
- Otra evidencia a favor del BCRA: el 11/07/2025 está solo ahí, y el archivo nacional de 2024 no existe, mientras que el BCRA tiene páginas desde 2016.
- El índice base de un bono se propone solo si están los feriados del año de emisión: con toda la serie cargada, un día equivocado también tendría valor.
- Del calendario nacional no se toman los días no laborables de algunas religiones ni los feriados locales. El Jueves Santo sí. Solo cuentan las fechas del año pedido: el archivo trae el 1° de enero siguiente, y daría ese año por cargado.
- **Índices:** lo cargado a mano o con Excel tiene prioridad y nunca se pisa. La primera vez se trae toda la serie (unos 13.000 valores por compañía) y después los últimos 30 días. Un salto diario mayor al 5 % rechaza la respuesta entera. La tarea es solo para compañías en pesos.
- Se eliminó el asistente **Importar índices**: queda la importación estándar de Odoo en la lista.
- **Catálogo:** se puede crear, editar y archivar (contador) y eliminar (administrador). Es común a todas las compañías. Ya no se carga en cada actualización, que pisaba los cambios: solo al instalar. Una versión que agregue filas las tiene que sumar en su propio script de migración.
- Toda conexión es de solo lectura, a servidores fijos en el código, con certificado, tiempo y tamaño límite, sin redirecciones y sin credenciales.

**Catálogo de bonos (01/01/2027), desarrollado.** Base `19.0.1.29.0`, bonos `19.0.1.9.0`, se actualizan juntos. Aprobado por Zinapsia.
- **Cómo se suma una fuente:** la pública y gratuita es un adaptador dentro del módulo que la usa. La que pide contrato, usuario o clave va en un submódulo por proveedor, que agrega su opción en Ajustes.
- **Fuente:** planilla mensual de la Secretaría de Finanzas. El nombre del archivo cambia: se busca en su página, y solo se acepta ese servidor y ese nombre. Se leen las hojas de detalle, por sus encabezados.
- **Quedan afuera** (decidido): letras intransferibles, préstamos garantizados, unidades vinculadas al PBI, bonos en yenes y los de ley Londres. También la letra colocada directamente a organismos (hoja OL).
- **Códigos:** la planilla no los trae. La lista inicial, del 30/11/2026, tiene los confirmados en los llamados a licitación, en la misma planilla o en las valuaciones 2024 de ARCA. Los demás van vacíos: 20 de 81. `TB27P` quedó vacío porque Finanzas y ARCA no coinciden.
- Sin código, cada instrumento se reconoce por hoja, fechas, moneda y ley (`source_key`). Editarlo o archivarlo no lo duplica; eliminarlo sí lo vuelve a traer.
- **Especie:** al cargarlo se crea la que cotiza en pesos, que es la que lleva el código sin letra. Con la moneda del bono, un precio en pesos se leería como dólares.
- **Moneda:** la de los nominales. Los atados al dólar figuran en dólares aunque paguen en pesos. **Pendiente:** su cobro en pesos; hoy el cobro se registra en la moneda del bono.
- **Pendiente:** revisar las condiciones de uso de ARCA. Solo se tomaron de ahí códigos públicos.
- El cronograma no se importa: la amortización y la tasa son textos. Los bonos a tasa TAMAR, BADLAR o duales se cargan, pero sus pagos variables se completan a mano.
- **ON y bonos provinciales:** alta manual. No se encontró una fuente gratuita con códigos. La API oficial de BYMA los tiene, con contrato.
