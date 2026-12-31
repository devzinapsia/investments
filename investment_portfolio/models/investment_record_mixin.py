import logging
from contextlib import contextmanager

from odoo import _, api, models
from odoo.exceptions import AccessError, LockError, UserError

_logger = logging.getLogger(__name__)


class InvestmentRecordMixin(models.AbstractModel):
    """Common protections of the investment records.

    Odoo checks the record rules before a write, not on its result: without
    this, a user could move a record to a company they have no access to.
    """

    _name = "investment.record.mixin"
    _description = "Investment record protections"

    # Many2one that sets the company of the record: fixed once created.
    _fixed_field = "company_id"
    # For the records with a number: code, name and prefix of the sequence,
    # and the field with the date of the number.
    _number = None

    def _is_fixed_change_allowed(self, new_id):
        """Hook for the changes of the fixed field that are safe."""
        self.ensure_one()
        return self[self._fixed_field].id == (new_id or False)

    @api.model
    def _get_calculated_fields(self):
        """Stored fields that only Odoo calculates, e.g. a related company.

        Read-only is for the screens: through RPC they could be written.
        """
        return {
            name for name, field in self._fields.items()
            if field.store and field.readonly and (field.compute or field.related)
        }

    def _check_calculated_fields(self, vals):
        if not self.env.su and self._get_calculated_fields() & set(vals):
            raise AccessError(_("Calculated values cannot be written."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._check_calculated_fields(vals)
        records = super().create(vals_list)
        # default_* context keys and user defaults can also set them.
        for name in self._get_calculated_fields():
            self.env.add_to_compute(self._fields[name], records)
        return records

    def write(self, vals):
        self._check_calculated_fields(vals)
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

    # ------------------------------------------------------------------
    # Records with a flow: a state, a number and a company
    # ------------------------------------------------------------------
    def _lock_record(self, *states):
        """Lock the record, so its flow cannot run twice, and check that it is
        still in one of the states."""
        self.ensure_one()
        self.flush_recordset()
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise UserError(_("Another user is working on this record. Try again in a moment.")) from error
        self.invalidate_recordset(["state"])
        if self.state not in states:
            raise UserError(_("%(record)s is not in the right state for this action.", record=self.display_name))

    def _next_name(self):
        self.ensure_one()
        code, name, prefix, date_field = self._number
        # sudo: users have no rights on sequences. One per company, created
        # the first time it is needed.
        Sequence = self.env["ir.sequence"].sudo().with_company(self.company_id)
        if not Sequence.search_count([("code", "=", code), ("company_id", "=", self.company_id.id)], limit=1):
            Sequence.create({
                "name": name, "code": code, "company_id": self.company_id.id,
                "prefix": prefix + "/%(range_year)s/", "padding": 5, "use_date_range": True,
            })
        return Sequence.next_by_code(code, sequence_date=self[date_field])

    @contextmanager
    def _log_rejection(self, step):
        """Leave a trace of what was rejected, without its data."""
        try:
            yield
        except UserError as error:
            _logger.info(
                "%s %s: %s rejected, user %s (%s)", self._description, self.id, step, self.env.uid, type(error).__name__)
            raise
