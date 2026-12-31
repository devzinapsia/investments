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
