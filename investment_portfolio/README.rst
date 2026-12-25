=======================
Inversiones financieras
=======================

Master data and parameters for the financial investments of the company.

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
* **Access rights:** reader, operator, accountant and administrator.

**Accounting is set up first.** This module works on top of an accounting that
is already configured: it only selects existing journals, accounts and
currencies, and never creates them.

Operations, bills, cost of sales and the position view are not available yet.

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

Bug Tracker
===========

Bugs are tracked on `GitHub Issues
<https://github.com/devzinapsia/investments/issues>`_.

Credits
=======

Authors
-------

* Zinapsia
