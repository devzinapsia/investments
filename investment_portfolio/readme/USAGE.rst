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
