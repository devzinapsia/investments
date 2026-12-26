from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

PRICE_COLUMNS = [("listing", 18), ("currency", 12), ("date", 14), ("price", 18)]


class InvestmentPrice(models.Model):
    """Price of a listing on a date, for the price base of its instrument."""

    _name = "investment.price"
    _description = "Investment price"
    _inherit = ["investment.quote.mixin"]
    _fixed_field = "listing_id"
    _rec_name = "listing_id"

    listing_id = fields.Many2one(
        "investment.instrument.listing", string="Listing", required=True, index=True, ondelete="restrict",
        domain="[('instrument_id.is_managed', '=', False)]")
    instrument_id = fields.Many2one(related="listing_id.instrument_id", store=True, index=True, string="Instrument")
    currency_id = fields.Many2one(related="listing_id.currency_id", store=True, string="Currency")
    company_id = fields.Many2one(related="listing_id.company_id", store=True, index=True)
    price = fields.Float(digits="Investment price", required=True, aggregator="avg")

    _listing_date_source_uniq = models.Constraint(
        "UNIQUE (listing_id, date, source)", "There is already a price of this listing for the date and the source.")
    _price_positive = models.Constraint("CHECK (price > 0)", "The price must be greater than zero.")

    def _get_waiting_operations(self):
        return self.env["investment.operation"]._get_waiting_for([
            ("is_price_pending", "=", True), ("instrument_id", "in", self.instrument_id.ids),
            ("trade_date", "in", list(set(self.mapped("date")))),
        ])

    def write(self, vals):
        if {"listing_id", "date", "price", "source"} & set(vals):
            self._check_not_used()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _check_not_used(self):
        """A confirmed valuation keeps the price it was made with."""
        # sudo: a shared price may be used by a company the user cannot read.
        line = self.env["investment.valuation.line"].sudo().search([
            ("price_id", "in", self.ids), ("valuation_id.state", "=", "confirmed")], limit=1)
        if line:
            raise UserError(_(
                "The price of %(listing)s of %(date)s was used in a confirmed valuation: reverse it to change the price.",
                listing=line.price_id.listing_id.code, date=format_date(self.env, line.price_id.date),
            ))

    @api.model
    def _get_prices(self, company, instruments, day):
        """Valid price of each instrument for the company on a date.

        Only from the valuation listing, not older than the maximum age. An
        instrument without a valid price is not in the result: it is never
        replaced by zero, by an old price nor by another listing.

        :return: dict {instrument: price}
        """
        # sudo: called with the holdings already allowed to the user. Prices
        # follow the company of their instrument.
        instruments = instruments.sudo()
        rules = {}
        for instrument in instruments:
            listing = instrument._get_valuation_listing(company)
            if listing:
                age = instrument._get_effective_parameter("price_max_age", company)[0]
                first = day - timedelta(days=age)
                rules[listing.id] = (instrument, max(filter(None, (first, instrument._get_first_price_date(company, day)))))
        if not rules:
            return {}
        prices = self.sudo().search([
            ("listing_id", "in", list(rules)), ("date", "<=", day), ("date", ">=", min(rule[1] for rule in rules.values())),
        ])
        result = {}
        for price in prices._sort_quotes():
            instrument, first = rules[price.listing_id.id]
            if price.date >= first:
                result.setdefault(instrument.id, price)
        return {instrument: result[instrument.id] for instrument in instruments if instrument.id in result}


class InvestmentPriceImport(models.TransientModel):
    """Prices from a spreadsheet, by the code of the listing."""

    _name = "investment.price.import"
    _description = "Investment price import"
    _inherit = ["investment.import.mixin"]

    _max_rows = 5000
    _column_types = {
        "listing": ("text", True), "currency": ("text", False), "date": ("date", True), "price": ("number", True)}

    line_ids = fields.One2many("investment.price.import.line", "import_id", string="Lines", readonly=True)

    def _check_import_access(self):
        super()._check_import_access()
        self.env["investment.price"].check_access("create")

    def _get_titles(self):
        return _("Import prices"), _("Investment prices")

    def _get_columns(self):
        labels = [_("Listing"), _("Currency"), _("Date"), _("Price")]
        return [(key, label, width) for (key, width), label in zip(PRICE_COLUMNS, labels)]

    def _get_listings(self):
        return self.env["investment.instrument.listing"].search([
            ("company_id", "in", (False, self.env.company.id)), ("instrument_id.active", "=", True),
            ("instrument_id.is_managed", "=", False)])

    def _get_guide(self):
        return [
            _("One row for each listing and date."),
            _("Currency: optional. Only needed if two instruments have the same listing code."),
            _("Price: in the currency of the listing, for the price base of the instrument."),
            _("A price already imported for the same date is updated."),
        ], [
            ((_("Listing"), _("Currency"), _("Instrument")),
             [(item.code, item.currency_id.name, item.instrument_id.name) for item in self._get_listings()]),
        ]

    def _get_rows(self):
        listings = self._index_records([(item.code, item) for item in self._get_listings()])
        labels = {key: label for key, label, _width in self._get_columns()}
        Price = self.env["investment.price"]
        rows, seen = [], set()
        for number, cells in self._read_file():
            row = {"row": number, "error": False}
            try:
                values = self._parse_cells(cells)
                found = listings.get(values["listing"].lower())
                if found and values["currency"]:
                    found = found.filtered(lambda item, name=values["currency"]: item.currency_id.name == name.upper())
                listing = self._find_record({values["listing"].lower(): found}, values["listing"], labels["listing"])
                Price._check_import_date(values["date"])
                if (listing, values["date"]) in seen:
                    raise UserError(_("There are two prices of %(listing)s for the same date.", listing=listing.code))
                seen.add((listing, values["date"]))
                row.update(listing_id=listing.id, date=values["date"], price=values["price"])
                if Price._fields["price"].convert_to_cache(values["price"], Price) <= 0:
                    raise UserError(_("The price is too small."))
            except UserError as error:
                row["error"] = str(error)
            rows.append(row)
        return rows

    def _import_rows(self, rows):
        prices = self.env["investment.price"]._load_quotes([
            {"listing_id": row["listing_id"], "date": row["date"], "price": row["price"], "source": "excel"}
            for row in rows
        ], ["listing_id"], "price")
        return {
            "type": "ir.actions.act_window", "name": _("Imported prices"), "res_model": "investment.price",
            "view_mode": "list", "domain": [("id", "in", prices.ids)],
        }


class InvestmentPriceImportLine(models.TransientModel):
    """Result of the check, only to show it."""

    _name = "investment.price.import.line"
    _description = "Investment price import line"
    _order = "row, id"

    import_id = fields.Many2one("investment.price.import", required=True, index=True, ondelete="cascade")
    row = fields.Integer()
    listing_id = fields.Many2one("investment.instrument.listing", string="Listing")
    currency_id = fields.Many2one(related="listing_id.currency_id", string="Currency")
    date = fields.Date()
    price = fields.Float(digits="Investment price")
    error = fields.Char()
