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
| D-06 | Licencia: AGPL-3 como los demás módulos, o una propietaria | Zinapsia | Primera entrega a un cliente |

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
