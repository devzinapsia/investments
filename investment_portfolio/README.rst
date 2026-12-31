=======================
Inversiones financieras
=======================

Financial investments of the company: master data, operations and their cost.

* **Instruments:** Argentine and foreign stocks, CEDEARs and mutual funds, with ticker, ISIN, currency, price base
  and listings. They can belong to one company or be shared.
* **Market catalog:** Argentine stocks, CEDEARs and mutual funds to choose from,
  with the manager of each fund. Nothing is created until a user loads it.
  It can be edited, and a button searches for the new ones.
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
* **Mutual funds:** subscriptions and redemptions with the exact amount informed
  by the institution, checked against the units and the unit value.
* **Dividends and splits:** a cash dividend creates a vendor credit note, checked
  against the holding at the record date. A split changes the units of every
  account of the company, without any entry nor change of the cost.
* **Prices and dollars:** prices by listing and date, and MEP and CCL dollars,
  entered by hand, imported from a spreadsheet or, the dollars, calculated from
  the prices of a security. A price older than the maximum age is not used.
* **Position:** holdings by institution, account and instrument, with their cost,
  market value and gain, today or at a past date, in local currency or in
  official, MEP or CCL dollars. An instrument held at two institutions is one
  total when grouped by instrument.
* **Valuation:** books the holding result of the investments measured at fair
  value, with the price result apart from the exchange difference. A holding
  without a valid price is never valued at zero: load it or leave it out with a
  reason.
* **Change of the cost method or scope:** from a date on, with its reason. The
  previous operations keep their results.
* **Import of opening balances:** from a spreadsheet, with a template and a check
  of every row. Either all the rows are imported or none.
* **Access rights:** reader, operator, accountant and administrator.

**Accounting is set up first.** This module works on top of an accounting that
is already configured: it only selects existing journals, accounts and
currencies, and never creates them.

The entries of the valuations and the dividends have to be validated by the
accountant of each company before using them.

**Table of contents**

.. contents::
   :local:

Configuration
=============

Before starting, in *Accounting*, create or identify:

* one bank journal per currency for each bank or broker account;
* a purchase journal for the assets. With the Argentine localization, disable
  *Use Documents?* on it;
* a purchase journal for the charges, with fiscal documents or without them
  according to what the institutions issue, and a miscellaneous journal;
* a payable account for the investments, other than the trade payables;
* the interest income and interest expense accounts and, optionally, the ones
  for sale, holding and exchange results and for dividends.

Then:

#. Give the users one of the *Investments* access rights: **Reader**,
   **Operator**, **Accountant** or **Administrator**. Accountants and
   administrators also get the accounting features of Odoo.
#. In *Investments > Configuration > Accounting profiles*, create a profile and
   select those journals and accounts.
#. In *Investments > Configuration > Settings*, choose the cost method, the cost
   scope, the default accounting profile, how operations are posted, the maximum
   age of the prices, how valuations are confirmed and the reference listings of
   the MEP and CCL dollars. The journal of the charges, the one of the withholdings
   and the counterpart of the opening balances are also there: the accounting profile
   can have its own journal of charges and counterpart, and the account at the
   institution, its own journal of charges.
#. Optionally, set other values in *Instrument types*. They apply to the active
   company only. Each type shows the cost method, cost scope and accounting
   profile in use, also when they are inherited.
#. Argentine and foreign stocks are separate types. Foreign stocks are in
   dollars and start with the CCL dollar; CEDEARs also allow MEP and CCL, to be
   chosen in the type or in the instrument. The other types use the official rate.
#. Create in Accounting a **service** for each kind of asset, whose expense
   account is the Investments account (a current or non-current asset account),
   and set it in *Configuration > Instrument types*. An instrument can have its
   own. The account is fixed by the first operation of the instrument.
#. Create a service for each charge (commissions, fees), with its expense
   account and its VAT, and add them to the accounting profile. In the ones for
   withholdings, check **Withholding of investments**: they get their own document,
   without taxes nor fiscal number, apart from the bill of the commissions.
#. In *Configuration > Settings*, choose the public lists where the button and the daily
   task search: the central bank for the UVA and CER indexes, CAFCI for the mutual funds
   and, only if the company is authorized by BYMA, BYMA for the stocks and CEDEARs. If
   empty, nothing is searched.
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
   instruments without operations. To change them for an instrument in use, go to
   *Configuration > Change the cost method or scope* (administrators).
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
   operations never appear, and the percentage is over the total market value of
   the company, whatever the filters are. The buttons of the list switch between
   local currency and official, MEP and CCL dollars. In dollars, each purchase
   uses the rate of its own date. What has no valid price or rate stays empty.
#. In the vendor bills, use the *Investments* filter, the group by *Investment
   operation* or its optional column to find the documents of the operations.
#. To load the initial holdings, go to *Investments > Operations > Import opening
   balances* (accountants). Download the template, fill in one row for each
   purchase still held, choose the cut-off date and click **Check file**. If no
   row has errors, click **Import**. The accounts and the instruments must exist,
   and each file accepts up to 500 rows. A reference already used in the account
   is refused, so the same file is never imported twice.
   If the accounting does not carry a holding at its cost, enter its book value at
   the cut-off date too: what it gained before is not a result of the period.
#. Load the prices in *Investments > Prices*, by hand or with *Import prices*, and
   the MEP and CCL dollars with *Import dollars* or *Calculate dollars*.
#. At the end of the period, create a valuation in *Investments > Valuations*
   (accountants), click **Calculate**, review it and confirm it. Do it **before**
   registering the operations of the next period: a holding with later
   operations cannot be valued. Reversing the last valuation undoes it.
#. For a mutual fund, use *Operations > Subscriptions and redemptions* and enter the
   units and the exact amount. The unit value usually refers to 1,000 units.
#. Register the cash dividends in *Operations > Dividends*, with the amount per unit
   and the withholdings as charges. If the record date is not the trade date,
   enter it.
#. Register a split or a stock dividend in *Operations > Splits and stock dividends*
   (accountants), once per instrument. The prices before that date are no longer
   used. Register as a sale the fractions the institution pays.

Bug Tracker
===========

Bugs are tracked on `GitHub Issues
<https://github.com/devzinapsia/investments/issues>`_.

Credits
=======

Authors
-------

* Zinapsia
