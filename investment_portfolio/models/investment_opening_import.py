from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round

from ..fields import Quantity, round_quantity
from .investment_cost_pool import QUANTITY_PRECISION

# Each row posts its own entry: many more would exceed the time limits of a
# request (60 seconds of CPU, 120 in total, by default).
MAX_ROWS = 500
# Columns of the file, in order, and their width in the template.
COLUMNS = [
    ("reference", 14), ("account", 18), ("instrument", 26), ("acquisition_date", 22),
    ("quantity", 16), ("currency", 10), ("cost", 18), ("rate", 28), ("book_value", 30),
]


class InvestmentOpeningImport(models.TransientModel):
    """Opening balances from a spreadsheet."""

    _name = "investment.opening.import"
    _description = "Investment opening balance import"
    _inherit = ["investment.import.mixin"]

    _max_rows = MAX_ROWS
    _column_types = {
        "reference": ("text", True), "account": ("text", True), "instrument": ("text", True),
        "acquisition_date": ("date", False), "quantity": ("number", True), "currency": ("text", True),
        "cost": ("number", True), "rate": ("number", False), "book_value": ("number", False),
    }

    date = fields.Date(
        string="Cut-off date", required=True, default=fields.Date.context_today,
        help="Date of all the operations and their entries. The original purchase date is kept in the lots.",
    )
    without_entry = fields.Boolean(
        string="Without journal entry",
        help="Use it when the balance is already in the opening entry of the accounting.",
    )
    total_cost = fields.Monetary(string="Total cost", currency_field="company_currency_id", readonly=True)
    total_book_value = fields.Monetary(
        string="Total book value", currency_field="company_currency_id", readonly=True)
    line_ids = fields.One2many("investment.opening.import.line", "import_id", string="Lines", readonly=True)

    @api.onchange("date", "without_entry")
    def _onchange_values(self):
        self.is_checked = False

    def _check_import_access(self):
        super()._check_import_access()
        self.env["investment.operation"].check_access("create")

    def _get_titles(self):
        return _("Import opening balances"), _("Investment opening balances")

    def _get_check_vals(self, rows):
        return {
            "total_cost": sum(row["company_cost"] for row in rows),
            "total_book_value": sum(row.get("book_value") or row["company_cost"] for row in rows),
        }

    def _import_rows(self, rows):
        operations = self.env["investment.operation"].create([self._prepare_operation_vals(row) for row in rows])
        for row, operation in zip(rows, operations):
            try:
                operation.action_confirm()
            except UserError as error:
                # Raised again, so nothing is saved.
                raise UserError(_("Row %(row)s: %(error)s Nothing was imported.", row=row["row"], error=error)) from error
        return {
            "type": "ir.actions.act_window", "name": _("Imported opening balances"),
            "res_model": "investment.operation", "view_mode": "list,form",
            "domain": [("id", "in", operations.ids)], "context": {"create": False},
        }

    def _get_columns(self):
        """Columns of the file, in order: (key, label, width)."""
        labels = [
            _("Reference"),
            _("Account number"),
            _("Instrument (ticker or ISIN)"),
            _("Original purchase date"),
            _("Quantity"),
            _("Currency"),
            _("Total cost"),
            _("Exchange rate of the purchase"),
            _("Book value at the cut-off date"),
        ]
        return [(key, label, width) for (key, width), label in zip(COLUMNS, labels)]

    # ------------------------------------------------------------------
    # Rows
    # ------------------------------------------------------------------
    def _get_rows(self):
        """Values of each row and its error, if any."""
        if not self.date or self.date > fields.Date.context_today(self):
            raise UserError(_("The cut-off date cannot be in the future."))
        data = self._get_master_data()
        rows, seen = [], set()
        for number, cells in self._read_file():
            row = {"row": number, "error": False, "company_cost": 0.0}
            try:
                row.update(self._parse_row(cells, data))
                key = (row["account_id"], row["reference"])
                if key in seen:
                    raise UserError(_("The reference %(reference)s is repeated in the file.", reference=row["reference"]))
                seen.add(key)
                if key in data["used"]:
                    raise UserError(_(
                        "The reference %(reference)s was already used in the account.", reference=row["reference"]))
                row["company_cost"] = self._check_row(row, data)
            except UserError as error:
                row["error"] = str(error)
            rows.append(row)
        return rows

    def _get_master_data(self):
        """Active records of the company, by the texts that identify them."""
        company = self.env.company
        accounts = self.env["investment.account"].search([("company_id", "=", company.id)])
        instruments = self.env["investment.instrument"].search([
            ("company_id", "in", (False, company.id)), ("is_managed", "=", False)])
        data = {
            "account": self._index_records([(text, item) for item in accounts for text in (item.number, item.name)]),
            "instrument": self._index_records(
                [(text, item) for item in instruments for text in (item.ticker, item.isin)]),
            "currency": self._index_records([(item.name, item) for item in self.env["res.currency"].search([])]),
            "checked": {},
        }
        data["used"] = {
            (operation.account_id.id, operation.external_ref)
            for operation in self.env["investment.operation"].search([
                ("account_id", "in", accounts.ids), ("external_ref", "!=", False), ("state", "!=", "cancelled")])
        }
        return data

    def _get_ambiguous_message(self, label, text):
        return _(
            "%(column)s: %(value)s matches several records. Use the name of the account or the ISIN of the instrument.",
            column=label, value=text)

    def _parse_row(self, cells, data):
        values = self._parse_cells(cells)
        labels = {key: label for key, label, _width in self._get_columns()}
        if values["acquisition_date"] and values["acquisition_date"] > self.date:
            raise UserError(_("%(column)s cannot be after the cut-off date.", column=labels["acquisition_date"]))
        found = {
            key: self._find_record(data[key], values[key], labels[key]) for key in ("account", "instrument", "currency")
        }
        currency, rate = found["currency"], values["rate"]
        if currency == self.env.company.currency_id:
            if rate not in (None, 1):
                raise UserError(_("The exchange rate of the company currency must be 1."))
            rate = 1.0
        elif rate is None:
            raise UserError(_("Enter the exchange rate of the purchase: it is never completed with the current one."))
        quantity = round_quantity(values["quantity"], 6)
        if abs(quantity - values["quantity"]) > 1e-9 * max(1, values["quantity"]):
            raise UserError(_("The quantity has more than 6 decimals."))
        return {
            "reference": values["reference"],
            "account_id": found["account"].id,
            "instrument_id": found["instrument"].id,
            "currency_id": currency.id,
            "acquisition_date": values["acquisition_date"] or self.date,
            "quantity": quantity,
            "cost": currency.round(values["cost"]),
            "rate": float_round(rate, precision_digits=6),
            "book_value": self.env.company.currency_id.round(values["book_value"] or 0.0),
        }

    def _prepare_operation_vals(self, row):
        return {
            "operation_type": "opening",
            "account_id": row["account_id"],
            "instrument_id": row["instrument_id"],
            "trade_date": self.date,
            "acquisition_date": row["acquisition_date"],
            "quantity": row["quantity"],
            "opening_cost": row["cost"],
            "opening_book_value": row["book_value"],
            "currency_id": row["currency_id"],
            "rate": row["rate"],
            "external_ref": row["reference"],
            "opening_without_entry": self.without_entry,
        }

    def _check_row(self, row, data):
        """Checks of the confirmation, without saving anything.

        :return: cost in company currency
        """
        operation = self.env["investment.operation"].new(self._prepare_operation_vals(row))
        operation._set_amounts()
        instrument, account = operation.instrument_id._origin, operation.account_id._origin
        profile = instrument._get_effective_parameter("profile_id", self.env.company)[0]
        operation._validate_operation(profile)
        key = (account, instrument)
        if key not in data["checked"]:
            try:
                # sudo: as in the confirmation, users only read the pools.
                pool = self.env["investment.cost.pool"].sudo()._find(self.env.company, instrument, account)
                operation._check_chronology(pool)
                pool._get_asset_account(self.env.company, instrument)
                data["checked"][key] = False
            except UserError as error:
                data["checked"][key] = str(error)
        if data["checked"][key]:
            raise UserError(data["checked"][key])
        return operation.gross_company_amount

    def _get_guide(self):
        lines = [
            _("One row for each purchase still held, or one for each instrument if there is no detail."),
            _("Reference: a text of your own, such as CI-001. It cannot be repeated in the account."),
            _("Account number: or the name of the account, if two institutions have the same number."),
            _("Original purchase date: optional. It sets the order of FIFO. If empty, the cut-off date is used."),
            _("Total cost: in the currency of the row, without charges nor VAT."),
            _("Exchange rate: only for currencies other than the one of the company, at the purchase date."),
            _("Book value: optional, in company currency. What the accounting says at the cut-off date. If empty, the cost."),
        ]
        company = self.env.company
        accounts = self.env["investment.account"].search([("company_id", "=", company.id)])
        instruments = self.env["investment.instrument"].search([
            ("company_id", "in", (False, company.id)), ("is_managed", "=", False)])
        currencies = self.env["res.currency"].search([])
        return lines, [
            ((_("Account number"), _("Account"), _("Institution")),
             [(account.number, account.name, account.partner_id.name) for account in accounts]),
            ((_("Ticker"), _("ISIN"), _("Instrument"), _("Instrument type")),
             [(item.ticker, item.isin, item.name, item.type_id.name) for item in instruments]),
            ((_("Currency"),), [(currency.name,) for currency in currencies]),
        ]


class InvestmentOpeningImportLine(models.TransientModel):
    """Result of the check, only to show it."""

    _name = "investment.opening.import.line"
    _description = "Investment opening balance import line"
    _order = "row, id"

    import_id = fields.Many2one("investment.opening.import", required=True, index=True, ondelete="cascade")
    row = fields.Integer()
    reference = fields.Char()
    account_id = fields.Many2one("investment.account")
    instrument_id = fields.Many2one("investment.instrument")
    acquisition_date = fields.Date(string="Original purchase date")
    quantity = Quantity(digits=QUANTITY_PRECISION)
    currency_id = fields.Many2one("res.currency")
    cost = fields.Monetary(string="Total cost")
    rate = fields.Float(string="Exchange rate", digits=(16, 6))
    company_currency_id = fields.Many2one(related="import_id.company_currency_id", string="Company currency")
    company_cost = fields.Monetary(string="Cost in company currency", currency_field="company_currency_id")
    book_value = fields.Monetary(string="Book value at the cut-off date", currency_field="company_currency_id")
    error = fields.Char()
