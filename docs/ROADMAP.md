# Roadmap — investments

| Etapa | Alcance | Estado |
|---|---|---|
| 1. Base | Maestros, parámetros, lotes, carga inicial, compra, venta y transferencia de acciones y CEDEARs, facturas de proveedor, conciliación, vista única | Desarrollada. Falta la prueba en staging |
| 2. Valuación | Precios manuales y por Excel, FCI, resultado por tenencia, dividendos, splits. **Prioridad:** ver toda la posición en pesos, dólar oficial, MEP o CCL | Desarrollada. Falta la prueba en staging y la validación del contador (D-02, D-08, D-09) |
| 3. Renta fija | Dólar por instrumento y espera del cierre en la base; `investment_term_deposit` (con UVA) y después `investment_bond` | En desarrollo: dólar por instrumento y plazos fijos, desarrollados. Bonos, en desarrollo: pasos 1 a 3 de 7 (`etapa-3-bonos-diseno.md`) |
| 4. Conectores | IOL o PPI primero; después CAFCI y BYMA. Conciliación con la entidad | Pendiente |
| 5. Argentina | Costo fiscal, retenciones e inflación | Pendiente |

**Una etapa termina cuando:** pasan sus pruebas y las de seguridad, funciona el ciclo de instalar, desinstalar y reinstalar, actualiza desde la versión anterior y el contador aprobó los asientos.

La etapa 1 no se entrega a clientes sin la 2.

**Opcional:** formulario único de transferencia de fondos.

**Pedido por Zinapsia (31/12/2026), sin diseñar: vencimientos en el Calendario de Odoo.** Vencimientos de plazos fijos y pagos de bonos como eventos de la aplicación Calendario, con sus alarmas.
- Propuesta: módulo puente `investment_portfolio_calendar` (`auto_install = True`), que depende de la base y de `calendar`. La base define un punto de extensión y cada módulo de activos informa sus fechas, así plazos fijos y bonos siguen sin depender entre sí.
- Los eventos se crean, mueven y borran con el plazo fijo o el cronograma, sin duplicarse.
- Decidido: las personas se eligen en Ajustes y los eventos muestran importes (`DECISIONS.md`). A definir en el diseño: con cuánta anticipación suena la alarma.
- Es lo próximo a planificar: el paso 3 de bonos ya define qué pagos corresponden a la empresa.

**Activos a futuro:** ONs, letras, cauciones, ETFs, cheques de pago diferido, pagarés, fideicomisos, cripto, futuros y opciones.
