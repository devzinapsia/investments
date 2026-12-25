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
* **Accounting documents:** a purchase creates the vendor bill of the asset,
  and a sale its vendor credit note plus the entry of the result. The charges
  go in their own bill, with VAT. They are standard Odoo documents, paid and
  reconciled as any other bill, and the operation is settled when nothing is
  left to pay.
* **Analytic distribution:** optional in purchases and sales. It applies to the
  charges and the results, never to the account of the investment.
* **Position:** holdings by institution, account and instrument, with their cost
  and share of the portfolio, today or at a past date. An instrument held at two
  institutions is one total when grouped by instrument.
* **Import of opening balances:** from a spreadsheet, with a template and a check
  of every row. Either all the rows are imported or none.
* **Access rights:** reader, operator, accountant and administrator.

**Accounting is set up first.** This module works on top of an accounting that
is already configured: it only selects existing journals, accounts and
currencies, and never creates them.

The prices, the market value and the holding gains are not available yet.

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
#. Create in Accounting a **service** for each kind of asset, whose expense
   account is the Investments account (a current or non-current asset account),
   and set it in *Configuration > Instrument types*. An instrument can have its
   own. The account is fixed by the first operation of the instrument.
#. Create a service for each charge (commissions, fees), with its expense
   account and its VAT, and add them to the accounting profile.
#. *Configuration > Settings* tells whether the internal transfer account and
   its reconciliation model are ready. They are set up in Accounting.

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
#. Confirming creates the documents, posted or in draft according to the
   settings. Their amounts and status can only be changed from the operation.
#. If the journal of the charges uses fiscal documents, their bill stays in
   draft until the document type and number are completed.
#. Reconcile the bank transaction with the documents, or click **Register
   payment** (accountants). The operation becomes settled by itself.
#. Cancelling reverses the documents with their original date. Undo the
   reconciliations first. If the bill of the charges is a posted fiscal
   document, register before the credit note of the institution.
#. *Investments > Position* shows the holdings, by trade date, and *Position at a
   date* the ones of a past day. Click a line to see its operations. Cancelled
   operations never appear, and the percentage is over the total cost of the
   company, whatever the filters are.
#. In the vendor bills, use the *Investments* filter, the group by *Investment
   operation* or its optional column to find the documents of the operations.
#. To load the initial holdings, go to *Investments > Operations > Import opening
   balances* (accountants). Download the template, fill in one row for each
   purchase still held, choose the cut-off date and click **Check file**. If no
   row has errors, click **Import**. The accounts and the instruments must exist,
   and each file accepts up to 500 rows. A reference already used in the account
   is refused, so the same file is never imported twice.

Bug Tracker
===========

Bugs are tracked on `GitHub Issues
<https://github.com/devzinapsia/investments/issues>`_.

Credits
=======

Authors
-------

* Zinapsia
