from odoo import _, api, models
from odoo.exceptions import UserError


class InvestmentSourceMixin(models.AbstractModel):
    """What the searches in public lists have in common."""

    _name = "investment.source.mixin"
    _description = "Investment search in a public list"

    @api.model
    def _lock_search(self):
        """Two searches at once would add the same rows."""
        self.env.cr.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s))", [self._name])
        if not self.env.cr.fetchone()[0]:
            raise UserError(_("Another user is doing the same search. Try again in a minute."))

    @api.model
    def _get_source_error(self, name, reason):
        return {
            "connection": _("%(source)s does not answer. Try again later.", source=name),
            "missing": _("%(source)s no longer publishes its list in the same address. Nothing was added from it.", source=name),
            "format": _("%(source)s has changed the format of its list. Nothing was added from it.", source=name),
            "empty": _("%(source)s has no quotes yet. Search again while the market is open.", source=name),
        }[reason]

    def _notify_search(self, title, messages, is_complete, views=("list", "form"), domain=None):
        """Message with the result, and the list of what was added (self)."""
        action = {"type": "ir.actions.act_window_close"}
        if self:
            action = {
                "type": "ir.actions.act_window", "name": title, "res_model": self._name,
                "views": [(False, view) for view in views], "domain": domain or [("id", "in", self.ids)],
            }
        return {
            "type": "ir.actions.client", "tag": "display_notification",
            "params": {
                "title": title, "message": " ".join(messages), "sticky": True,
                "type": "success" if is_complete else "warning", "next": action,
            },
        }
