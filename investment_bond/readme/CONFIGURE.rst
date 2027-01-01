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
