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
