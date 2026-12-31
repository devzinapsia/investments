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
