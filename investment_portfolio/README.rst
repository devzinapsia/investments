=======================
Inversiones financieras
=======================

Financial investments of the company: master data, operations and their cost.

* **Instruments:** stocks and CEDEARs, with ticker, ISIN, currency, price base
  and listings. They can belong to one company or be shared.
* **Accounts at institutions:** the accounts of the company at banks and
  brokers, with one bank journal per currency.
* **Accounting profiles:** journals, accounts and measurement method used to
  book the investments of a company.
* **Parameters:** cost method (weighted average or FIFO), cost scope (per
  account or unified) and accounting profile. They are resolved in this order:
  instrument, instrument type, company settings. An empty value inherits, and
  the instrument shows the value in use and where it comes from.
* **Operations:** opening balances, purchases, sales and transfers of
  securities between accounts, in the company currency or a foreign one.
  Confirming one calculates its cost and, for a sale, the result, with the
  exchange difference apart when the whole cost is in the currency of the sale.
* **Lots and movements:** each purchase creates a lot, and each sale consumes
  the oldest ones. The movements are append-only: cancelling an operation adds
  the inverse ones.
* **Access rights:** reader, operator, accountant and administrator.

**Accounting is set up first.** This module works on top of an accounting that
is already configured: it only selects existing journals, accounts and
currencies, and never creates them.

Bills, journal entries, payments and the position view are not available yet: at
this point the operations do not create any accounting document.

**Table of contents**

.. contents::
   :local:

Configuration
=============

Before starting, in *Accounting*, create or identify:

* one bank journal per currency for each bank or broker account;
* a purchase journal for the assets. With the Argentine localization, disable
  *Use Documents?* on it;
* the fiscal purchase journal for the charges, and a miscellaneous journal;
* a payable account for the investments, other than the trade payables;
* the interest income and interest expense accounts and, optionally, the ones
  for sale, holding and exchange results.

Then:

#. Give the users one of the *Investments* access rights: **Reader**,
   **Operator**, **Accountant** or **Administrator**. Accountants and
   administrators also get the accounting features of Odoo.
#. In *Investments > Configuration > Accounting profiles*, create a profile and
   select those journals and accounts.
#. In *Investments > Configuration > Settings*, choose the cost method, the cost
   scope, the default accounting profile and how operations are posted.
#. Optionally, set other values in *Instrument types*. They apply to the active
   company only.

Usage
=====

#. In *Investments > Master data > Accounts at institutions*, create each account
   and select its bank journal for each currency (administrators).
#. In *Investments > Master data > Instruments*, create the instruments and their
   listings (accountants and administrators).
   The company of an instrument is set when it is created; later it can only be
   cleared, to share it. The company of accounts and profiles cannot change.
#. The *Parameters* tab of an instrument shows the values in use and their
   origin. Administrators can set its own values there; clearing one makes it
   inherit again.
#. Parameter changes are recorded in the chatter with the user, the date and the
   company. On a shared instrument, the other companies can see those messages.
#. In *Investments > Operations*, register the purchases, sales and transfers of
   securities, and click **Confirm**. A sale shows the quantity available in the
   account and the estimated result before confirming. Opening balances are
   created from *All operations* by accountants.
#. Operations are confirmed in order: one with a date before the last confirmed
   operation of the holding is refused. Cancel the later ones first, from the
   last to the first (accountants), and register them again.
#. The cost method and the cost scope of an instrument are fixed by its first
   operation in the company. Later changes of the parameters apply to the
   instruments without operations.
#. The charges are entered without VAT. They are part of the cost of a purchase
   only if the profile does not measure at fair value and the institution does
   not bill them apart.

Bug Tracker
===========

Bugs are tracked on `GitHub Issues
<https://github.com/devzinapsia/investments/issues>`_.

Credits
=======

Authors
-------

* Zinapsia
