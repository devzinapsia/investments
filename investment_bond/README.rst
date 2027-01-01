==================
Inversiones: bonos
==================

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

Configuration
=============

Accounting is set up first: this module only selects what already exists.

#. In *Accounting*, create a **service** whose expense account is the Investments account
   of the bonds, and set it in *Investments > Configuration > Instrument types*, in the
   types of bond that will be used: sovereign bond, provincial bond, corporate bond and
   treasury bill.
#. Set there an accounting profile measured at **fair value**, if the default one is not. For
   the bonds that will be held to maturity, create another one at **amortized cost**, with its
   interest accounts, and set it in the *Parameters* tab of each bond. The first operation
   fixes the method.
#. The types start with the official dollar. Each bond can use MEP or CCL instead, in the
   *Parameters* tab. Its first operation fixes it.
#. In *Investments > Configuration > Settings*, choose who is notified of the payments and
   how many days before.
#. For the bonds adjusted by CER, get the holidays of each year in *Investments >
   Configuration > Holidays*. Their source, the bank holidays by default, is chosen in
   *Settings*. The index is in *Investments > Prices > UVA and CER indexes*.
   In the bond, choose the adjustment and enter its base index.
#. Choose in *Settings* the source of the bonds of the market catalog, or leave it empty.

Usage
=====

#. In *Investments > Master data > Bonds* (accountants), create the bond: name, ticker,
   type, main currency (the one of the issue), issuer, issue date and day base.
#. In *Listings*, add the ones it is traded with, e.g. in pesos and in dollars, and choose
   the valuation listing.
#. Save, and in *Schedule* click **Generate the schedule** or **Import the schedule**, or
   enter the payments by hand. The amortizations must add up to 100.
#. Check the schedule against the terms of the bond: the module does not compare it with an
   official source.
#. Buy, sell and transfer it in *Investments > Operations*, in original nominals and with
   the price for each 100. Load its prices and value it as the other investments.
#. When a payment arrives, open *Investments > Operations > Payments of the bonds* and click
   **Register collection**, or use the same button in the schedule of the bond. Review the
   nominals, the income and the amortization, add the withholdings and confirm. Only
   accountants cancel a collection.
#. To load a bond bought before using the module, register an opening balance with its original
   nominals. The cost is what is left at the cut-off date, or the original one: in that case
   mark it, enter the original purchase date, and what was amortized since then is taken from it.
#. At amortized cost, complete the schedule before buying. The purchase shows the effective
   rate. Value it each month as the others: it needs no price. In an opening balance, the book
   value has to be the amortized cost at the cut-off date.
#. In the position, the filter **Bonds** and the optional columns show the maturity, the
   accrued interest, the residual value, the parity and the effective rate.

Bug Tracker
===========

Bugs are tracked on `GitHub Issues
<https://github.com/devzinapsia/investments/issues>`_.

Credits
=======

Authors
-------

* Zinapsia
