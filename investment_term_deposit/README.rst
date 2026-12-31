=========================
Inversiones: plazos fijos
=========================

Term deposits at banks and other institutions, on top of *Inversiones
financieras*.

* **Any currency:** pesos, dollars, euros or any other with a bank journal in the
  account at the institution. Each deposit is paid and collected with the journal
  of its currency, and always uses the official rate.
* **Constitution:** creates the vendor bill of the capital, without fiscal
  document. The interest is calculated with the rate and the term, and can be
  changed to match the certificate to the cent.
* **UVA:** in the currency of the company. The capital is adjusted by the index of
  each date and the interest is calculated on it. The adjustment and the interest
  are booked apart. Without the index of the date there is no value: the one of
  another day is never used.
* **Accrued interest:** booked by the same valuation of the other investments, as
  interest income and never as a holding gain. In a foreign currency, the exchange
  difference goes apart.
* **Collection:** creates the vendor credit note of the capital and the interest,
  the entry of the interest not booked yet and, if there are withholdings, their
  bill.
* **Early cancellation:** only in UVA. The institution pays its own rate on the original
  capital, and what was accrued in excess goes back to the accounts where it was booked.
* **Renewal:** collects a deposit and constitutes the next one in one step, with the
  capital or with its interest too. The documents compensate each other, and only the
  difference goes through the bank.
* **Position:** each deposit is its own line, with its maturity and its accrued
  interest, together with the other investments. Two deposits are never averaged.
* **Maturities:** calendar, filters and an activity for the responsible some days
  before.

The interest is simple. Nothing is collected or renewed by itself.

The entries have to be validated by the accountant of each company before using
them.

Configuration
=============

Accounting is set up first: this module only selects what already exists.

#. In *Accounting*, create a bank journal for each currency, and select them in
   *Investments > Master data > Accounts at institutions*.
#. In *Accounting*, create a **service** whose expense account is the Investments
   account of the term deposits, and set it in *Investments > Configuration >
   Instrument types > Term deposit*. The type can also have its own accounting
   profile.
#. The interest goes to the interest income account of the accounting profile.
#. For the deposits in UVA, load the index of every date in *Investments > Prices*,
   and set, if wanted, the index adjustment account of the accounting profile. If it
   is empty, the interest accounts are used.
#. For the withholdings, add their services to the charge products of the profile
   and check **Withholding of investments** in them.
#. In *Investments > Configuration > Settings*, set how many days before the
   maturity the responsible is notified.
#. For foreign currencies, keep their official rates up to date in *Accounting*.

Usage
=====

#. In *Investments > Operations > Term deposits*, enter the account, the currency,
   the capital, the date, the term or the maturity, and the rate. Check that the
   interest is the one of the certificate, and click **Constitute** (operators).
#. A deposit that was already in force when the company started to use the module is
   not constituted: click **Load as opening balance** (accountants), or use
   *Import term deposits in force* for several. It enters at its book value of the
   cut-off date, without bill nor payment.
#. Pay it from the bank reconciliation or with **Register payment** (accountants).
   A journal of other currency is refused.
#. Value the investments at the end of the month, as usual: the deposits appear with
   the interest accrued up to that date. No price has to be loaded.
#. From its maturity on, click **Collect** (accountants). The date is the maturity
   or, if the deposit was already valued after it, a later one. Enter there the
   withholdings, if any.
#. To renew it instead, click **Renew** (accountants), and check the capital, the term
   and the rate of the new one. What is left to collect or to pay is shown there. To
   undo it, cancel the new deposit first, and then the collection of the old one.
#. To cancel a deposit in UVA before its maturity, click **Cancel early**
   (accountants), and check the date, the rate and the interest the institution paid.
#. **Cancel the collection** and **Cancel the term deposit** reverse the documents.
   If the investments were valued in between, reverse that valuation first.
#. The terms cannot be changed once it is constituted: cancel it and register it
   again. The certificate number can be completed until it is collected.

Bug Tracker
===========

Bugs are tracked on `GitHub Issues
<https://github.com/devzinapsia/investments/issues>`_.

Credits
=======

Authors
-------

* Zinapsia
