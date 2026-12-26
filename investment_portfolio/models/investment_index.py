from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

INDEX_TYPES = [("uva", "UVA"), ("cer", "CER")]
INDEX_COLUMNS = [("date", 14), ("type", 12), ("value", 18)]
# They are published in advance, about a month. A date beyond is a mistake.
MAX_DAYS_AHEAD = 60


class InvestmentIndex(models.Model):
    """Value of an index on each date, to adjust the investments that use it."""

    _name = "investment.index"
    _description = "Investment index"
    _inherit = ["investment.quote.mixin"]
    _order = "date desc, index_type, id desc"
    _rec_name = "index_type"

    company_id = fields.Many2one(
        "res.company", required=True, index=True, default=lambda self: self.env.company)
    index_type = fields.Selection(INDEX_TYPES, string="Index", required=True)
    value = fields.Float(digits=(16, 6), required=True, aggregator="avg")

    _company_date_uniq = models.Constraint(
        "UNIQUE (company_id, index_type, date, source)", "There is already a value of this index for the date and the source.")
    _value_positive = models.Constraint("CHECK (value > 0)", "The value must be greater than zero.")

    @api.constrains("date")
    def _check_date(self):
        for index in self:
            try:
                index._check_import_date(index.date)
            except UserError as error:
                raise ValidationError(str(error)) from error

    def _check_import_date(self, day):
        if day > fields.Date.context_today(self) + timedelta(days=MAX_DAYS_AHEAD):
            raise UserError(_("The date cannot be more than %(days)s days ahead.", days=MAX_DAYS_AHEAD))

    @api.model
    def _get_value(self, company, index_type, day):
        """Value of the exact date, or zero if it is not loaded: the one of
        another day is never used instead."""
        # sudo: called with the investments already allowed to the user.
        return self.sudo().search([
            ("company_id", "=", company.id), ("index_type", "=", index_type), ("date", "=", day),
        ])._sort_quotes()[:1].value


class InvestmentIndexImport(models.TransientModel):
    _name = "investment.index.import"
    _description = "Investment index import"
    _inherit = ["investment.import.mixin"]

    _max_rows = 5000
    _column_types = {"date": ("date", True), "type": ("text", True), "value": ("number", True)}

    line_ids = fields.One2many("investment.index.import.line", "import_id", string="Lines", readonly=True)

    def _check_import_access(self):
        super()._check_import_access()
        self.env["investment.index"].check_access("create")

    def _get_titles(self):
        return _("Import indexes"), _("UVA and CER indexes")

    def _get_columns(self):
        labels = [_("Date"), _("Index"), _("Value")]
        return [(key, label, width) for (key, width), label in zip(INDEX_COLUMNS, labels)]

    def _get_guide(self):
        return [
            _("One row for each date and index."),
            _("Index: UVA or CER."),
            _("Every date is needed, weekends included: the value of another day is not used."),
            _("A value already imported for the same date is updated."),
        ], []

    def _get_rows(self):
        Index = self.env["investment.index"]
        rows, seen = [], set()
        for number, cells in self._read_file():
            row = {"row": number, "error": False}
            try:
                values = self._parse_cells(cells)
                index_type = values["type"].lower()
                if index_type not in dict(INDEX_TYPES):
                    raise UserError(_("The index must be UVA or CER."))
                Index._check_import_date(values["date"])
                if (values["date"], index_type) in seen:
                    raise UserError(_("There are two values of the same index for the same date."))
                seen.add((values["date"], index_type))
                row.update(date=values["date"], index_type=index_type, value=values["value"])
                if Index._fields["value"].convert_to_cache(values["value"], Index) <= 0:
                    raise UserError(_("The value is too small."))
            except UserError as error:
                row["error"] = str(error)
            rows.append(row)
        return rows

    def _import_rows(self, rows):
        indexes = self.env["investment.index"]._load_quotes([
            {"company_id": self.env.company.id, "index_type": row["index_type"], "date": row["date"],
             "value": row["value"], "source": "excel"}
            for row in rows
        ], ["company_id", "index_type"], "value")
        return {
            "type": "ir.actions.act_window", "name": _("Imported indexes"), "res_model": "investment.index",
            "view_mode": "list", "domain": [("id", "in", indexes.ids)],
        }


class InvestmentIndexImportLine(models.TransientModel):
    """Result of the check, only to show it."""

    _name = "investment.index.import.line"
    _description = "Investment index import line"
    _order = "row, id"

    import_id = fields.Many2one("investment.index.import", required=True, index=True, ondelete="cascade")
    row = fields.Integer()
    date = fields.Date()
    index_type = fields.Selection(INDEX_TYPES, string="Index")
    value = fields.Float(digits=(16, 6))
    error = fields.Char()
