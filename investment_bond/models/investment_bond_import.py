from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round

from .investment_bond_payment import AMOUNT_DIGITS

# Columns of the file, in order, and their width in the template.
COLUMNS = [("payment_date", 16), ("record_date", 16), ("nominal_rate", 18), ("income_amount", 16), ("amortization_amount", 18),
           ("index_date", 16)]


class InvestmentBondImport(models.TransientModel):
    """Schedule of one bond, from a spreadsheet."""

    _name = "investment.bond.import"
    _description = "Investment bond schedule import"
    _inherit = ["investment.import.mixin"]

    _max_rows = 600
    _column_types = {
        "payment_date": ("date", True), "record_date": ("date", False), "nominal_rate": ("amount", False),
        "income_amount": ("amount", False), "amortization_amount": ("amount", False), "index_date": ("date", False),
    }

    instrument_id = fields.Many2one("investment.instrument", string="Bond", required=True, ondelete="cascade")
    current_count = fields.Integer(string="Current payments", compute="_compute_current_count")
    line_ids = fields.One2many("investment.bond.import.line", "import_id", string="Lines", readonly=True)

    def _compute_current_count(self):
        for wizard in self:
            wizard.current_count = len(wizard.instrument_id.payment_ids)

    def _check_import_access(self):
        super()._check_import_access()
        self.instrument_id._check_schedule_access()

    def _get_titles(self):
        return _("Import the schedule"), _("Bond schedule")

    def _get_columns(self):
        labels = [_("Payment date"), _("Record date"), _("Annual rate (%)"), _("Income"), _("Amortization"),
                  _("Index date")]
        return [(key, label, width) for (key, width), label in zip(COLUMNS, labels)]

    def _get_valid_headers(self):
        """The files prepared before the last column was added."""
        headers = super()._get_valid_headers()
        return headers | {header[:-1] for header in headers} | {(*header[:-1], "") for header in headers}

    def _get_guide(self):
        return [
            _("One row for each payment of the bond, also the ones already paid."),
            _("Income and amortization: for each 100 original nominals, as the terms of the bond say. They do not "
              "depend on the holding."),
            _("The amortizations must add up to 100."),
            _("Record date: optional. If empty, the day before the payment."),
            _("Annual rate: optional, only informative."),
            _("Index date: optional, only for bonds adjusted by CER. If empty, the business days before that the bond says. "
              "The amounts go without the adjustment."),
            _("The file replaces the whole schedule of the bond."),
        ], []

    def _parse_amount(self, value, label, required):
        return float_round(super()._parse_amount(value, label, required), precision_digits=AMOUNT_DIGITS)

    def _get_rows(self):
        rows, seen = [], set()
        for number, cells in self._read_file():
            row = {"row": number, "error": False}
            try:
                row.update(self._parse_cells(cells))
                self._check_row(row, seen)
            except UserError as error:
                row["error"] = str(error)
            rows.append(row)
        amortizations = [row.get("amortization_amount", 0.0) for row in rows]
        if not any(row["error"] for row in rows) and not self.instrument_id._is_total_complete(amortizations):
            rows[-1]["error"] = self.instrument_id._get_total_message(amortizations)
        return rows

    def _check_row(self, row, seen):
        day, issue_date = row["payment_date"], self.instrument_id.issue_date
        if day in seen:
            raise UserError(_("The payment date is repeated in the file."))
        seen.add(day)
        if issue_date and day <= issue_date:
            raise UserError(_("The payments must be after the issue date."))
        if row["record_date"] and row["record_date"] > day:
            raise UserError(_("The record date cannot be after the payment."))
        if row["index_date"] and row["index_date"] > day:
            raise UserError(_("The index date cannot be after the payment."))
        if not row["income_amount"] and not row["amortization_amount"]:
            raise UserError(_("Enter an income or an amortization."))

    def _import_rows(self, rows):
        self.instrument_id._replace_schedule([{key: row[key] for key, _size in COLUMNS} for row in rows])
        return {"type": "ir.actions.act_window_close"}


class InvestmentBondImportLine(models.TransientModel):
    """Result of the check, only to show it."""

    _name = "investment.bond.import.line"
    _description = "Investment bond schedule import line"
    _order = "row, id"

    import_id = fields.Many2one("investment.bond.import", required=True, index=True, ondelete="cascade")
    row = fields.Integer()
    payment_date = fields.Date(string="Payment date")
    record_date = fields.Date(string="Record date")
    nominal_rate = fields.Float(string="Annual rate (%)", digits=(16, 6))
    income_amount = fields.Float(string="Income", digits=(16, AMOUNT_DIGITS))
    amortization_amount = fields.Float(string="Amortization", digits=(16, AMOUNT_DIGITS))
    index_date = fields.Date(string="Index date")
    error = fields.Char()
