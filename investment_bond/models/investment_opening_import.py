from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.investment_portfolio.models.investment_opening_import import InvestmentOpeningImport as BaseImport


class InvestmentOpeningImport(models.TransientModel):
    _inherit = "investment.opening.import"

    _column_types = {**BaseImport._column_types, "cost_kind": ("text", False)}

    missing_book_values = fields.Char(string="Without book value", compute="_compute_missing_book_values")

    @api.depends("line_ids.book_value", "line_ids.instrument_id", "company_id")
    def _compute_missing_book_values(self):
        """See ``investment.operation.is_book_value_missing``."""
        for wizard in self:
            company, lines = wizard.company_id, wizard.line_ids.filtered(
                lambda line: line.instrument_id.adjustment_index and not line.book_value)
            # sudo: only the method of the holding, of the company of the file.
            Pool = self.env["investment.cost.pool"].sudo()
            bonds = lines.instrument_id.filtered(lambda bond, company=company: Pool._get_measurement(
                company, bond, bond._get_effective_parameter("profile_id", company)[0].sudo()) == "amortized_cost")
            wizard.missing_book_values = ", ".join(bonds.mapped("display_name"))

    def _get_columns(self):
        return [*super()._get_columns(), ("cost_kind", _("Cost of the bond"), 20)]

    def _get_valid_headers(self):
        """The files prepared without this module have no last column."""
        headers = super()._get_valid_headers()
        return headers | {header[:-1] for header in headers} | {(*header[:-1], "") for header in headers}

    def _get_cost_kinds(self):
        """What the cell can say, in any of the languages installed: {text: is original}."""
        kinds = {}
        for code in {"en_US", *(code for code, _name in self.env["res.lang"].get_installed())}:
            wizard = self.with_context(lang=code)
            kinds[wizard.env._("Remaining").lower()] = False
            kinds[wizard.env._("Original").lower()] = True
        return kinds

    def _parse_row(self, cells, data):
        row = super()._parse_row(cells, data)
        values = self._parse_cells(cells)
        kind = (values["cost_kind"] or "").lower()
        kinds = self._get_cost_kinds()
        if kind and kind not in kinds:
            raise UserError(_("%(column)s must be Original or Remaining.", column=self._get_columns()[-1][1]))
        row["is_original_cost"] = bool(kind) and kinds[kind]
        # Without the date, the base uses the one of the cut-off.
        if row["is_original_cost"] and not values["acquisition_date"]:
            raise UserError(_("The original cost of a bond needs its original purchase date."))
        return row

    def _prepare_operation_vals(self, row):
        return {**super()._prepare_operation_vals(row), "is_original_cost": row["is_original_cost"]}

    def _get_guide(self):
        lines, tables = super()._get_guide()
        return [
            *lines,
            _("Cost of the bond: only for bonds. Original, if the total cost is the one of the purchase: what was amortized "
              "since then is taken from it. Remaining or empty, if it is what is left at the cut-off date."),
            _("Quantity of a bond: always the original nominals, also if part of the capital was paid back."),
            _("Bonds with a payment in progress: enter the original purchase date, or the payment is not proposed for collection."),
        ], tables


class InvestmentOpeningImportLine(models.TransientModel):
    _inherit = "investment.opening.import.line"

    is_original_cost = fields.Boolean(string="Original cost")
