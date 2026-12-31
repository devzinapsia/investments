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
* **Measurement:** only fair value for now.

Not included yet: collection of the payments, amortized cost, CER, variable rate, dollar
linked and dual bonds. Until the collections are available, a valuation after a payment
shows a loss that does not exist: use it only for tests.

The entries have to be validated by the accountant of each company before using
them.

Configuration
=============

Accounting is set up first: this module only selects what already exists.

#. In *Accounting*, create a **service** whose expense account is the Investments account
   of the bonds, and set it in *Investments > Configuration > Instrument types*, in the
   types of bond that will be used: sovereign bond, provincial bond, corporate bond and
   treasury bill.
#. Set there an accounting profile measured at **fair value**, if the default one is not.
#. The types start with the official dollar. Each bond can use MEP or CCL instead, in the
   *Parameters* tab. Its first operation fixes it.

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
#. In the position, the filter **Bonds** and the optional columns show the maturity, the
   accrued interest, the residual value and the parity.

Bug Tracker
===========

Bugs are tracked on `GitHub Issues
<https://github.com/devzinapsia/investments/issues>`_.

Credits
=======

Authors
-------

* Zinapsia
