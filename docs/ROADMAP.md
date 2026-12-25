# Roadmap — investments

| Etapa | Alcance | Estado |
|---|---|---|
| 1. Base | Maestros, parámetros, lotes, carga inicial, compra, venta y transferencia de acciones y CEDEARs, facturas de proveedor, conciliación, vista única | En desarrollo. Pasos 1 a 4 de 5 terminados y carga por Excel; falta la prueba en staging |
| 2. Valuación | Precios manuales y por Excel, FCI, resultado por tenencia, dividendos, splits. **Prioridad:** ver toda la posición en pesos, dólar oficial, MEP o CCL | Pendiente de diseño |
| 3. Renta fija | `investment_term_deposit` (con UVA) y después `investment_bond` | Pendiente |
| 4. Conectores | IOL o PPI primero; después CAFCI y BYMA. Conciliación con la entidad | Pendiente |
| 5. Argentina | Costo fiscal, retenciones e inflación | Pendiente |

**Una etapa termina cuando:** pasan sus pruebas y las de seguridad, funciona el ciclo de instalar, desinstalar y reinstalar, actualiza desde la versión anterior y el contador aprobó los asientos.

La etapa 1 no se entrega a clientes sin la 2.

**Opcional:** formulario único de transferencia de fondos.

**Activos a futuro:** ONs, letras, cauciones, ETFs, acciones del exterior, cheques de pago diferido, pagarés, fideicomisos, cripto, futuros y opciones.
