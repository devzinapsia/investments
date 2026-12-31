# Roadmap — investments

| Etapa | Alcance | Estado |
|---|---|---|
| 1. Base | Maestros, parámetros, lotes, carga inicial, compra, venta y transferencia de acciones y CEDEARs, facturas de proveedor, conciliación, vista única | Desarrollada. Falta la prueba en staging |
| 2. Valuación | Precios manuales y por Excel, FCI, resultado por tenencia, dividendos, splits. **Prioridad:** ver toda la posición en pesos, dólar oficial, MEP o CCL | Desarrollada. Falta la prueba en staging y la validación del contador (D-02, D-08, D-09) |
| 3. Renta fija | Dólar por instrumento y espera del cierre en la base; `investment_term_deposit` (con UVA) y después `investment_bond` | En desarrollo: dólar por instrumento y plazos fijos, desarrollados. Bonos, en desarrollo: faltan CER a costo amortizado (paso 5, parte B) y catálogo (paso 7) (`etapa-3-bonos-diseno.md`) |
| 4. Conectores | IOL o PPI primero; después CAFCI y BYMA. Conciliación con la entidad | Pendiente |
| 5. Argentina | Costo fiscal, retenciones e inflación | Pendiente |

**Una etapa termina cuando:** pasan sus pruebas y las de seguridad, funciona el ciclo de instalar, desinstalar y reinstalar, actualiza desde la versión anterior y el contador aprobó los asientos.

La etapa 1 no se entrega a clientes sin la 2.

**Opcional:** formulario único de transferencia de fondos.

**Vencimientos en el Calendario de Odoo:** desarrollado, módulo puente `investment_portfolio_calendar` (`auto_install = True`). Criterios en `DECISIONS.md`.

**Activos a futuro:** ONs, letras, cauciones, ETFs, cheques de pago diferido, pagarés, fideicomisos, cripto, futuros y opciones.

**Pedido por Zinapsia (31/12/2026), para pensar más adelante: proyección de inversiones en tesorería.** Con el módulo Dashboard y su submódulo de tesorería instalados, ver cómo mostrar y proyectar las inversiones (vencimientos, cobros esperados).
- Condición: los módulos no se conocen entre sí.
- Sin diseñar ni decidir. No desarrollar sin un plan aprobado.
