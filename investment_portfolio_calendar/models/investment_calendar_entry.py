import hashlib
import json

from markupsafe import Markup

from odoo import _, fields, models
from odoo.fields import Command


class InvestmentCalendarEntry(models.Model):
    """Which event each person has for each due date. Without its event, or
    with the event archived, the person deleted it: it is not created again."""

    _name = "investment.calendar.entry"
    _description = "Investment calendar entry"

    company_id = fields.Many2one("res.company", required=True, index=True, ondelete="cascade")
    user_id = fields.Many2one("res.users", required=True, index=True, ondelete="cascade")
    key = fields.Char(required=True)
    date = fields.Date(required=True)
    event_id = fields.Many2one("calendar.event", index="btree_not_null", ondelete="set null")
    # What was written the last time: what the person changes later is kept.
    signature = fields.Char()
    alarm_id = fields.Many2one("calendar.alarm", ondelete="set null")

    _key_uniq = models.Constraint(
        "UNIQUE (company_id, user_id, key)", "The person already has this due date in the calendar.")

    def _get_events(self):
        """The events as their owner, in a context of our own: Odoo mails the
        guests when other user writes, and the external calendars are synced
        with the account of the current one."""
        self.ensure_one()
        user = self.user_id
        # sudo: called by the scheduled action and by the administrators of
        # investments, only for the events this model created.
        env = self.env(user=user.id, su=True, context={
            "lang": user.lang, "tz": user.tz, "allowed_company_ids": self.company_id.ids,
            "no_mail_to_attendees": True, "skip_attendee_notification": True, "skip_contact_description": True,
            "calendar_no_videocall": True, "tracking_disable": True, "mail_create_nolog": True,
        })
        return env["calendar.event"].browse(self.event_id.id)

    def _prepare_text(self, item):
        lines = list(item["lines"])
        if len(self.user_id.company_ids) > 1:
            lines.append(_("Company: %(company)s", company=self.company_id.name))
        return {
            "name": item["title"],
            "description": Markup("<p>%s</p>") % Markup("<br/>").join(lines)}

    def _update(self, item, alarm):
        """Create the event or correct what has changed. Nothing is written if
        everything is the same.

        :param item: see ``res.company._get_investment_due_dates``
        """
        self.ensure_one()
        text, event = self._prepare_text(item), self._get_events()
        signature = hashlib.sha256(json.dumps([*text.values(), str(item["date"])]).encode()).hexdigest()
        dates = {"start_date": item["date"], "stop_date": item["date"]}
        if not self.signature:
            event = event.create({
                **text, **dates, "allday": True, "user_id": self.user_id.id,
                "start": fields.Datetime.to_datetime(item["date"]), "stop": fields.Datetime.to_datetime(item["date"]),
                "partner_ids": [Command.set(self.user_id.partner_id.ids)],
                # Any employee can see the calendar of the others.
                "privacy": "private", "show_as": "free",
                "alarm_ids": [Command.set(alarm.ids)],
                "res_model_id": self.env["ir.model"]._get_id(item["record"]._name), "res_id": item["record"].id,
                # Otherwise Odoo creates a meeting activity in the record.
                "activity_ids": [Command.clear()],
            })
            self.write({"event_id": event.id, "signature": signature, "alarm_id": alarm.id, "date": item["date"]})
            return
        if not event or not event.active:
            return
        vals = {}
        if self.signature != signature:
            vals.update(text)
            if self.date != item["date"]:
                vals.update(dates)
        if self.alarm_id != alarm and event.alarm_ids == self.alarm_id.with_env(event.env):
            vals["alarm_ids"] = [Command.set(alarm.ids)]
            self.alarm_id = alarm
        if vals:
            event.write(vals)
            self.write({"signature": signature, "date": item["date"]})

    def _drop(self):
        for entry in self:
            entry._get_events().unlink()
        self.unlink()
