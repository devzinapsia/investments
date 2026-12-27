from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round

# Each row posts its own entry: see the import of opening balances.
MAX_ROWS = 300
# Columns of the file, in order, and their width in the template.
COLUMNS = [
    ("certificate", 18), ("account", 18), ("currency", 10), ("capital", 18), ("start_date", 20), ("maturity_date", 16),
    ("nominal_rate", 24), ("interest", 20), ("opening_interest", 30), ("rate", 34),
    ("deposit_type", 14), ("start_index", 24), ("opening_adjustment", 34),
]


class InvestmentTermDepositImport(models.TransientModel):
    """Term deposits already in force, from a spreadsheet."""

    _name = "investment.term.deposit.import"
    _description = "Investment term deposit import"
    _inherit = ["investment.import.mixin"]

    _max_rows = MAX_ROWS
    _column_types = {
        "certificate": ("text", True), "account": ("text", True), "currency": ("text", True),
        "capital": ("number", True), "start_date": ("date", True), "maturity_date": ("date", True),
        "nominal_rate": ("number", True), "interest": ("number", False), "opening_interest": ("number", False),
        "rate": ("number", False), "deposit_type": ("text", False), "start_index": ("number", False),
        "opening_adjustment": ("number", False),
    }

    date = fields.Date(
        string="Cut-off date", required=True, default=fields.Date.context_today,
        help="Date of the opening balance and of its entry. The results are calculated from this date on.",
    )
    without_entry = fields.Boolean(
        string="Without journal entry",
        help="Use it when the balance is already in the opening entry of the accounting.",
    )
    total_book_value = fields.Monetary(
        string="Total book value", currency_field="company_currency_id", readonly=True)
    line_ids = fields.One2many("investment.term.deposit.import.line", "import_id", string="Lines", readonly=True)

    def _check_import_access(self):
        super()._check_import_access()
        self.env["investment.term.deposit"]._check_accountant()

    def _get_titles(self):
        return _("Import term deposits in force"), _("Term deposits in force")

    def _get_columns(self):
        """Columns of the file, in order: (key, label, width)."""
        labels = [
            _("Certificate"),
            _("Account number"),
            _("Currency"),
            _("Capital"),
            _("Constitution date"),
            _("Maturity"),
            _("Nominal annual rate (%)"),
            _("Interest at maturity"),
            _("Interest at the cut-off date"),
            _("Exchange rate of the cut-off date"),
            _("Type"),
            _("UVA at the constitution"),
            _("UVA adjustment at the cut-off date"),
        ]
        return [(key, label, width) for (key, width), label in zip(COLUMNS, labels)]

    def _get_guide(self):
        company = self.env.company
        accounts = self.env["investment.account"].search([("company_id", "=", company.id)])
        return [
            _("One row for each term deposit still in force. The certificate cannot be repeated in the account."),
            _("Account number: or the name of the account, if two institutions have the same number."),
            _("A term deposit with a rate of 0% has to be loaded by hand."),
            _("Interest at maturity: optional. If empty, it is calculated with 365 days."),
            _("Interest at the cut-off date: optional. If empty, the part of the days elapsed."),
            _("Exchange rate: only for foreign currencies. If empty, the official one of the cut-off date."),
            _("Type: UVA, or empty for a traditional one. The last two columns are only for UVA."),
            _("UVA at the constitution and adjustment: optional. If empty, they are calculated with the indexes loaded."),
        ], [
            ((_("Account number"), _("Account"), _("Institution")),
             [(account.number, account.name, account.partner_id.name) for account in accounts]),
            ((_("Currency"),), [(currency.name,) for currency in accounts.journal_line_ids.currency_id]),
        ]

    # ------------------------------------------------------------------
    # Rows
    # ------------------------------------------------------------------
    def _get_check_vals(self, rows):
        return {"total_book_value": sum(row["book_value"] for row in rows)}

    def _get_rows(self):
        if not self.date or self.date > fields.Date.context_today(self):
            raise UserError(_("The cut-off date cannot be in the future."))
        company = self.env.company
        accounts = self.env["investment.account"].search([("company_id", "=", company.id)])
        data = {
            "account": self._index_records([(text, item) for item in accounts for text in (item.number, item.name)]),
            "currency": self._index_records([(item.name, item) for item in self.env["res.currency"].search([])]),
        }
        used = {
            (deposit.account_id.id, deposit.certificate) for deposit in self.env["investment.term.deposit"].search([
                ("account_id", "in", accounts.ids), ("certificate", "!=", False), ("state", "!=", "cancelled")])
        }
        rows, seen = [], set()
        for number, cells in self._read_file():
            row = {"row": number, "error": False, "book_value": 0.0}
            try:
                row.update(self._parse_row(cells, data))
                key = (row["account_id"], row["certificate"])
                if key in seen:
                    raise UserError(_("The certificate %(certificate)s is repeated in the file.", certificate=key[1]))
                seen.add(key)
                if key in used:
                    raise UserError(_("The certificate %(certificate)s already exists in the account.", certificate=key[1]))
            except UserError as error:
                row["error"] = str(error)
            rows.append(row)
        return rows

    def _parse_row(self, cells, data):
        """Values of the row, checked as the opening balance will be."""
        values = self._parse_cells(cells)
        labels = {key: label for key, label, _width in self._get_columns()}
        account = self._find_record(data["account"], values["account"], labels["account"])
        currency = self._find_record(data["currency"], values["currency"], labels["currency"])
        if values["maturity_date"] <= values["start_date"]:
            raise UserError(_("The maturity must be after the constitution date."))
        vals = {
            "certificate": values["certificate"], "account_id": account.id, "currency_id": currency.id,
            "capital": currency.round(values["capital"]), "start_date": values["start_date"],
            "term_days": (values["maturity_date"] - values["start_date"]).days, "nominal_rate": values["nominal_rate"],
            "deposit_type": self._parse_deposit_type(values["deposit_type"]),
        }
        is_uva = vals["deposit_type"] == "uva"
        if is_uva and currency != self.env.company.currency_id:
            raise UserError(_("The term deposits in UVA are only in the currency of the company."))
        if is_uva and values["interest"] is not None:
            raise UserError(_("The interest at maturity of a term deposit in UVA is not known: leave it empty."))
        if not is_uva and (values["start_index"] or values["opening_adjustment"]):
            raise UserError(_("Only the term deposits in UVA have an adjustment."))
        deposit = self.env["investment.term.deposit"].new(vals)
        interest = deposit.interest if values["interest"] is None else currency.round(values["interest"])
        deposit.interest = interest
        if values["start_index"]:
            deposit.start_index = float_round(values["start_index"], precision_digits=6)
        deposit._check_start_index()
        deposit._check_journal()
        rate = values["rate"]
        if currency == self.env.company.currency_id:
            if rate not in (None, 1):
                raise UserError(_("The exchange rate of the company currency must be 1."))
            rate = 1.0
        elif rate is None:
            rate = deposit._get_official_rate(self.date)
        rate = float_round(rate, precision_digits=6)
        amounts = deposit._get_amounts(self.date) or (0.0, 0.0)
        opening_adjustment, opening_interest = (
            currency.round(amount if values[name] is None else values[name])
            for name, amount in zip(("opening_adjustment", "opening_interest"), amounts))
        deposit._check_opening_values(self.date, opening_interest, rate, opening_adjustment)
        return {
            **vals, "maturity_date": values["maturity_date"], "interest": interest,
            "opening_interest": opening_interest, "opening_adjustment": opening_adjustment, "rate": rate,
            "start_index": deposit.start_index,
            "book_value": self.env.company.currency_id.round(
                (vals["capital"] + opening_adjustment + opening_interest) * rate),
        }

    @api.model
    def _parse_deposit_type(self, text):
        selection = self.env["investment.term.deposit"]._fields["deposit_type"]._description_selection(self.env)
        options = {label.lower(): key for key, label in selection}
        kind = options.get((text or "").lower()) if text else "traditional"
        if not kind:
            raise UserError(_("The type must be UVA, or empty."))
        return kind

    def _import_rows(self, rows):
        names = ("certificate", "account_id", "currency_id", "capital", "start_date", "term_days", "nominal_rate", "interest",
                 "deposit_type", "start_index")
        deposits = self.env["investment.term.deposit"].create([{name: row[name] for name in names} for row in rows])
        for row, deposit in zip(rows, deposits):
            try:
                deposit._load_opening(self.date, row["opening_interest"], row["rate"], self.without_entry, row["opening_adjustment"])
            except UserError as error:
                # Raised again, so nothing is saved.
                raise UserError(_("Row %(row)s: %(error)s Nothing was imported.", row=row["row"], error=error)) from error
        return {
            "type": "ir.actions.act_window", "name": _("Imported term deposits"),
            "res_model": "investment.term.deposit", "view_mode": "list,form",
            "domain": [("id", "in", deposits.ids)], "context": {"create": False},
        }


class InvestmentTermDepositImportLine(models.TransientModel):
    """Result of the check, only to show it."""

    _name = "investment.term.deposit.import.line"
    _description = "Investment term deposit import line"
    _order = "row, id"

    import_id = fields.Many2one("investment.term.deposit.import", required=True, index=True, ondelete="cascade")
    row = fields.Integer()
    certificate = fields.Char()
    account_id = fields.Many2one("investment.account")
    currency_id = fields.Many2one("res.currency")
    capital = fields.Monetary()
    start_date = fields.Date(string="Constitution date")
    term_days = fields.Integer(string="Term in days")
    maturity_date = fields.Date(string="Maturity")
    nominal_rate = fields.Float(string="Nominal annual rate (%)", digits=(16, 4))
    interest = fields.Monetary(string="Interest at maturity")
    opening_interest = fields.Monetary(string="Interest at the cut-off date")
    rate = fields.Float(string="Exchange rate", digits=(16, 6))
    deposit_type = fields.Selection([("traditional", "Traditional"), ("uva", "UVA")], string="Type")
    start_index = fields.Float(string="UVA at the constitution", digits=(16, 6))
    opening_adjustment = fields.Monetary(string="UVA adjustment at the cut-off date")
    company_currency_id = fields.Many2one(related="import_id.company_currency_id", string="Company currency")
    book_value = fields.Monetary(string="Book value at the cut-off date", currency_field="company_currency_id")
    error = fields.Char()


class InvestmentOpeningImport(models.TransientModel):
    _inherit = "investment.opening.import"

    def _get_guide(self):
        lines, tables = super()._get_guide()
        return [*lines, _("Term deposits have their own file: Operations > Import term deposits in force.")], tables
