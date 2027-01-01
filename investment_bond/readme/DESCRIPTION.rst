Sovereign and provincial bonds, corporate bonds and bills, on top of *Inversiones
financieras*.

* **Bond:** issuer, issue date, maturity and day base, in the same form of the other
  instruments. The price is always for each 100 original nominals and includes the
  accrued interest.
* **Schedule of payments:** income and amortization for each 100 original nominals. It is
  loaded by hand, with a generator or from a spreadsheet. The last two replace the whole
  schedule. Every change stays in the history of the bond.
* **Calculated values:** residual value, accrued interest, technical value and parity,
  today in the bond and at any date in the position. What cannot be calculated is empty,
  never zero.
* **Operations:** purchases, sales, transfers and valuations of the base module. The
  nominals do not change with the amortizations.
* **Collections:** each payment is registered once per company, for every account together,
  with the nominals held at the record date. What the institution paid can be corrected,
  and the withholdings added. It is confirmed or cancelled as a whole. The amortization
  reduces the cost and the accumulated valuation; the income is a result.
* **Market catalog:** the national bonds and bills, and a button that searches the new ones in the
  monthly file of the `Secretaría de Finanzas
  <https://www.argentina.gob.ar/economia/finanzas/estructura-financiera-de-titulos-publicos>`_
  of Argentina (Creative Commons Attribution 4.0). It has no codes: the accountant completes
  them. The schedule is not taken from it. The initial list is of 2026-11-30.
* **Payments and collections** have a list and a calendar; the collections, also a pivot and
  a graph.
* **Pending payments:** they stop the valuation of the bond, unless it is left out with a
  reason, and its operations from the payment date on.
* **Notices:** an activity before each payment, for the user chosen in the settings.
* **Bonds bought before using the module:** the opening balance takes what is left of the
  cost, or calculates it from the original one. The payments up to that date are taken as
  collected.
* **Measurement:** at fair value or at amortized cost, by bond and company.
* **Amortized cost:** the effective annual rate makes the payments still to come equal to the
  book value. With the average there is one for the holding; with FIFO, one for each lot. The
  valuations book the interest, and every operation books it first up to its own date, in its
  own entry. A collection reduces the value by the amount of the schedule. It is calculated in
  the currency of the bond, with the exchange difference apart. The impairment is not
  calculated.
* **Bonds adjusted by CER:** the schedule goes without the adjustment, and each
  payment is multiplied by the index of its date over the base index of the bond. The date is
  some business days before, which the bond sets, and the holidays have to be loaded. Without
  the index of that date, nothing is collected. At amortized cost the rate is real, and the
  adjustment is booked apart from the interest.

Not included yet: variable rate, dollar linked and dual bonds.

After uninstalling the module, the operations of the collections stay, but they can no
longer be cancelled.

The entries have to be validated by the accountant of each company before using
them.
