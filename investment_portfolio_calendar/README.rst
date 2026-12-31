=======================
Inversiones: calendario
=======================

Shows in the Odoo calendar what the company has to collect from its investments: the
maturity of each term deposit and each payment of the bonds.

* The people are chosen in the settings of each company. Each one gets a private all-day
  event, with its amount and its own reminder. Other employees only see *Busy*.
* The events are updated once a day: a change of date, nominals or amount corrects them,
  and what was sold or cancelled is deleted. What was collected stays as *Collected*.
* It is only informative: it creates no entries and sends no invitations. The activities of
  the term deposits and bonds stay as they are.
* It works with the modules of term deposits and bonds that are installed, any of them or
  both.

Configuration
=============

In *Investments > Configuration > Settings*, block **Calendar**, an investment administrator:

#. Chooses the people. They need access to Investments and to the company. With nobody
   chosen, no events are created.
#. Chooses the reminder: any of the Calendar app, a notification or an email. The default one
   is a notification one day before. The events last all day, so in Argentina it is shown from
   5 in the morning until noon, to whoever has Odoo open.
#. Saves. The events are created at that moment.

Usage
=====

#. Open the *Calendar* app: the due dates of the next 12 months are in the calendar of each
   chosen person. The button of the event opens the term deposit or the bond.
#. To see a change without waiting for the daily update, an administrator clicks **Update now**
   in the settings.
#. Each person can change the reminder of an event, or delete it: it is not created again.
   Other changes are kept until the investment changes: then the title and the detail are
   written again, and also the date if it is another one.
#. If the payment date of a bond changes, its event is deleted and there is a new one, with the
   reminder of the settings.

Known limits:

* Odoo hides the title of a private event from other employees, but its search still finds
  it by the words of the title, amounts included.
* With Google or Outlook synchronization, the amounts reach that calendar.
* Bank holidays are not considered.
* Uninstalling the module deletes its events.

Bug Tracker
===========

Bugs are tracked on `GitHub Issues
<https://github.com/devzinapsia/investments/issues>`_.

Credits
=======

Authors
-------

* Zinapsia
