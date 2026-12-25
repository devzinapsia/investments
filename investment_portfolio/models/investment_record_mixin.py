from odoo import _, models
from odoo.exceptions import UserError


class InvestmentRecordMixin(models.AbstractModel):
    """Common protections of the investment records.

    Odoo checks the record rules before a write, not on its result: without
    this, a user could move a record to a company they have no access to.
    """

    _name = "investment.record.mixin"
    _description = "Investment record protections"

    # Many2one that sets the company of the record: fixed once created.
    _fixed_field = "company_id"

    def _is_fixed_change_allowed(self, new_id):
        """Hook for the changes of the fixed field that are safe."""
        self.ensure_one()
        return self[self._fixed_field].id == (new_id or False)

    def write(self, vals):
        name = self._fixed_field
        if name in vals and not all(record._is_fixed_change_allowed(vals[name]) for record in self):
            raise UserError(_(
                "%(field)s cannot be changed. Archive the record and create another one.",
                field=self._fields[name]._description_string(self.env),
            ))
        # The context comes from the browser: it must not switch the audit off.
        context = self.env.context
        if context.get("tracking_disable") or context.get("mail_notrack"):
            self = self.with_context(tracking_disable=False, mail_notrack=False)
        return super(InvestmentRecordMixin, self).write(vals)
