from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

RATE_TYPES = [("mep", "MEP dollar"), ("ccl", "CCL dollar")]
FX_COLUMNS = [("date", 14), ("type", 12), ("rate", 18)]


class InvestmentFxRate(models.Model):
    """MEP and CCL dollars, in company currency per dollar.

    Only for the investments: they never reach the rates of Odoo, which are
    the ones the invoices use.
    """

    _name = "investment.fx.rate"
    _description = "Investment dollar rate"
    _inherit = ["investment.quote.mixin"]
    _order = "date desc, rate_type, id desc"
    _rec_name = "rate_type"
    _source_priority = ("manual", "excel", "calculated")

    company_id = fields.Many2one(
        "res.company", required=True, index=True, default=lambda self: self.env.company)
    rate_type = fields.Selection(RATE_TYPES, string="Dollar", required=True)
    rate = fields.Float(digits=(16, 6), required=True, aggregator="avg")
    source = fields.Selection(selection_add=[("calculated", "Calculated")], ondelete={"calculated": "cascade"})
    local_price = fields.Float(string="Price in company currency", digits="Investment price", readonly=True, aggregator="avg")
    dollar_price = fields.Float(string="Price in dollars", digits="Investment price", readonly=True, aggregator="avg")

    _company_date_uniq = models.Constraint(
        "UNIQUE (company_id, rate_type, date, source)", "There is already a rate of this dollar for the date and the source.")
    _rate_positive = models.Constraint("CHECK (rate > 0)", "The rate must be greater than zero.")

    def _get_waiting_operations(self):
        return self.env["investment.operation"]._get_waiting_for([
            ("is_rate_pending", "=", True), ("company_id", "in", self.company_id.ids),
            ("dollar", "in", list(set(self.mapped("rate_type")))), ("trade_date", "in", list(set(self.mapped("date")))),
        ])

    @api.model
    def _get_dollar(self):
        return self.env.ref("base.USD")

    @api.model
    def _get_quote(self, company, rate_type, day):
        """MEP or CCL rate to use on ``day``, empty if there is no valid one."""
        # sudo: called with the operations already allowed to the user.
        age = timedelta(days=company.sudo().investment_price_max_age)
        return self.sudo().search([
            ("company_id", "=", company.id), ("rate_type", "=", rate_type), ("date", "<=", day), ("date", ">=", day - age),
        ])._sort_quotes()[:1]

    @api.model
    def _get_rates(self, company, rate_type, days, currency=None):
        """Company currency per dollar, or per unit of ``currency``, on each date, with the maximum age of
        the company. The dates without a valid rate are not in the result.

        :param rate_type: "official", "mep" or "ccl"
        :param currency: only for the official rate, the dollar by default
        :return: dict {date: rate}
        """
        days = set(days)
        if not days:
            return {}
        # sudo: called with the holdings already allowed to the user.
        age = timedelta(days=company.sudo().investment_price_max_age)
        currency = currency or self._get_dollar()
        if rate_type == "official":
            if company.currency_id == currency:
                return dict.fromkeys(days, 1.0)
            known = dict.fromkeys(self.env["res.currency.rate"].sudo().search([
                ("currency_id", "=", currency.id), ("company_id", "in", (False, company.root_id.id)),
                ("name", "<=", max(days)), ("name", ">=", min(days) - age),
            ]).mapped("name"))
        else:
            known = {}
            for quote in self.sudo().search([
                ("company_id", "=", company.id), ("rate_type", "=", rate_type),
                ("date", "<=", max(days)), ("date", ">=", min(days) - age),
            ])._sort_quotes():
                known.setdefault(quote.date, quote.rate)
        result, dates = {}, sorted(known, reverse=True)
        for day in days:
            found = next((item for item in dates if item <= day), None)
            if found and found >= day - age:
                if known[found] is None:
                    known[found] = self.env["res.currency"]._get_conversion_rate(
                        currency, company.currency_id, company, found)
                result[day] = known[found]
        return result

    @api.model
    def _calculate(self, day):
        """Rates of the date from the reference listings of the company: the
        price in company currency over the one in dollars, both of that date."""
        company = self.env.company
        local = company.investment_local_listing_id
        vals_list, missing = [], []
        for rate_type, listing in (
            ("mep", company.investment_mep_listing_id), ("ccl", company.investment_ccl_listing_id),
        ):
            if not local or not listing:
                continue
            quotes = [
                self.env["investment.price"].search([("listing_id", "=", item.id), ("date", "=", day)])._sort_quotes()[:1]
                for item in (local, listing)
            ]
            if not all(quotes):
                missing += [item.code for item, quote in zip((local, listing), quotes) if not quote]
                continue
            vals_list.append({
                "company_id": company.id, "rate_type": rate_type, "date": day, "source": "calculated",
                "rate": quotes[0].price / quotes[1].price,
                "local_price": quotes[0].price, "dollar_price": quotes[1].price,
            })
        if not vals_list and not missing:
            raise UserError(_("Choose the reference listings in the investment settings."))
        if missing:
            raise UserError(_(
                "There is no price on that date for: %(listings)s.", listings=", ".join(sorted(set(missing)))))
        return self._load_quotes(vals_list, ["company_id", "rate_type"], "rate")


class InvestmentFxRateCalculate(models.TransientModel):
    _name = "investment.fx.rate.calculate"
    _description = "Investment dollar rate calculation"

    date = fields.Date(required=True, default=fields.Date.context_today)

    def action_calculate(self):
        self.ensure_one()
        self.check_access("write")
        self.env["investment.fx.rate"].check_access("create")
        rates = self.env["investment.fx.rate"]._calculate(self.date)
        return {
            "type": "ir.actions.act_window", "name": _("Calculated dollars"), "res_model": "investment.fx.rate",
            "view_mode": "list", "domain": [("id", "in", rates.ids)],
        }


class InvestmentFxRateImport(models.TransientModel):
    _name = "investment.fx.rate.import"
    _description = "Investment dollar rate import"
    _inherit = ["investment.import.mixin"]

    _max_rows = 5000
    _column_types = {"date": ("date", True), "type": ("text", True), "rate": ("number", True)}

    line_ids = fields.One2many("investment.fx.rate.import.line", "import_id", string="Lines", readonly=True)

    def _check_import_access(self):
        super()._check_import_access()
        self.env["investment.fx.rate"].check_access("create")

    def _get_titles(self):
        return _("Import dollars"), _("MEP and CCL dollars")

    def _get_columns(self):
        labels = [_("Date"), _("Dollar"), _("Rate")]
        return [(key, label, width) for (key, width), label in zip(FX_COLUMNS, labels)]

    def _get_guide(self):
        return [
            _("One row for each date and dollar."),
            _("Dollar: MEP or CCL. The official one is loaded in Accounting."),
            _("Rate: company currency per dollar."),
            _("A rate already imported for the same date is updated."),
        ], []

    def _get_rows(self):
        Rate = self.env["investment.fx.rate"]
        rows, seen = [], set()
        for number, cells in self._read_file():
            row = {"row": number, "error": False}
            try:
                values = self._parse_cells(cells)
                rate_type = values["type"].lower()
                if rate_type not in dict(RATE_TYPES):
                    raise UserError(_("The dollar must be MEP or CCL."))
                Rate._check_import_date(values["date"])
                if (values["date"], rate_type) in seen:
                    raise UserError(_("There are two rates of the same dollar for the same date."))
                seen.add((values["date"], rate_type))
                row.update(date=values["date"], rate_type=rate_type, rate=values["rate"])
                if Rate._fields["rate"].convert_to_cache(values["rate"], Rate) <= 0:
                    raise UserError(_("The rate is too small."))
            except UserError as error:
                row["error"] = str(error)
            rows.append(row)
        return rows

    def _import_rows(self, rows):
        rates = self.env["investment.fx.rate"]._load_quotes([
            {"company_id": self.env.company.id, "rate_type": row["rate_type"], "date": row["date"],
             "rate": row["rate"], "source": "excel"}
            for row in rows
        ], ["company_id", "rate_type"], "rate")
        return {
            "type": "ir.actions.act_window", "name": _("Imported dollars"), "res_model": "investment.fx.rate",
            "view_mode": "list", "domain": [("id", "in", rates.ids)],
        }


class InvestmentFxRateImportLine(models.TransientModel):
    """Result of the check, only to show it."""

    _name = "investment.fx.rate.import.line"
    _description = "Investment dollar rate import line"
    _order = "row, id"

    import_id = fields.Many2one("investment.fx.rate.import", required=True, index=True, ondelete="cascade")
    row = fields.Integer()
    date = fields.Date()
    rate_type = fields.Selection(RATE_TYPES, string="Dollar")
    rate = fields.Float(digits=(16, 6))
    error = fields.Char()
