# Decisiones — investments

Estado: abierta / decidida (fecha). El agente no resuelve una abierta por su cuenta.

## Abiertas

| ID | Decisión | Responde | Bloquea |
|---|---|---|---|
| D-01 | Comprobante que respalda los cargos en cada entidad y su tipo de documento | Contador | No. Queda en borrador |
| D-02 | Si se acepta valuar con MEP o CCL en el balance, y cómo exponer la brecha inicial | Contador | Etapa 2 |
| D-03 | Fórmula del ajuste por inflación | Contador | Etapa 5 |
| D-04 | Tratamiento de los CEDEARs en Ganancias | Asesor fiscal | Etapa 5 |
| D-05 | Primer conector (IOL o PPI) y sus términos de uso para un producto de terceros | Zinapsia | Etapa 4 |
| D-06 | Licencia: AGPL-3 como los demás módulos, o una propietaria. Mientras tanto el módulo lleva AGPL-3 | Zinapsia | Primera entrega a un cliente |

## Decididas (25/12/2026)

| Decisión | Detalle |
|---|---|
| Repositorio | `investments`, rama `19.0` |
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
| D-07, asistente para cambiar método o alcance del costo con operaciones cargadas | Se hace en la etapa 2. Hasta entonces los pools existentes conservan los suyos y un cambio en Ajustes solo afecta a los nuevos (E1-13) |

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
