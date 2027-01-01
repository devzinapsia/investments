import csv

from odoo import _, api, fields, models
from odoo.fields import Command
from odoo.tools import file_open

from ..sources import TreasurySource

SHIPPED_BONDS_FILE = "investment_bond/data/investment.market.catalog.bond.csv"

BOND_TYPES = {
    "sovereign": "investment_bond.instrument_type_sovereign",
    "provincial": "investment_bond.instrument_type_provincial",
    "corporate": "investment_bond.instrument_type_corporate",
    "bill": "investment_bond.instrument_type_bill",
}


class InvestmentMarketCatalog(models.Model):
    _inherit = "investment.market.catalog"

    kind = fields.Selection(selection_add=[
        ("sovereign", "Sovereign bond"), ("provincial", "Provincial bond"), ("corporate", "Corporate bond"),
        ("bill", "Treasury bill"),
    ], ondelete=dict.fromkeys(BOND_TYPES, "cascade"))
    source = fields.Selection(
        selection_add=[("treasury", "Secretariat of Finance")], ondelete={"treasury": "set default"})
    issuer = fields.Char(tracking=True)
    issue_date = fields.Date(string="Issue date", tracking=True)
    maturity_date = fields.Date(string="Maturity", tracking=True)
    law = fields.Selection([("ar", "Argentina"), ("ny", "New York"), ("other", "Other")], string="Applicable law", tracking=True)
    interest_rate = fields.Char(string="Interest rate", tracking=True, help="Only to read: the schedule is loaded in the bond.")
    payment_terms = fields.Text(
        string="Payment terms", help="As its source says. Only to read: the schedule is loaded in the bond.")

    @api.model
    def _get_kinds_without_code(self):
        return (*super()._get_kinds_without_code(), *BOND_TYPES)

    @api.model
    def _get_instrument_types(self):
        return {**super()._get_instrument_types(),
                **{kind: self.env.ref(xmlid, raise_if_not_found=False) for kind, xmlid in BOND_TYPES.items()}}

    def _filter_loaded(self):
        """A bill can be loaded as a bond, or with an own type."""
        loaded = super()._filter_loaded()
        tickers = set(self.env["investment.instrument"].with_context(active_test=False).search_fetch([
            ("type_id.behavior", "=", "bond"), ("company_id", "in", (False, self.env.company.id)), ("ticker", "!=", False),
        ], ["ticker"]).mapped("ticker"))
        return loaded | self.filtered(lambda item: item.kind in BOND_TYPES and item.code in tickers)

    # ------------------------------------------------------------------
    # New rows
    # ------------------------------------------------------------------
    @api.model
    def _get_adapters(self):
        return {**super()._get_adapters(), "treasury": TreasurySource}

    @api.model
    def _get_source_fields(self):
        return {**super()._get_source_fields(), "investment_bond_source": _(
            "Bonds were not searched: they have no source in the settings.")}

    @api.model
    def _add_rows(self, rows, source):
        """Without the ones already matured."""
        today = fields.Date.context_today(self)
        return super()._add_rows([
            row for row in rows if not row.get("maturity_date") or fields.Date.to_date(row["maturity_date"]) >= today
        ], source)

    @api.model
    def _prepare_catalog_vals(self, row):
        names = ("issuer", "issue_date", "maturity_date", "law", "interest_rate", "payment_terms")
        return {**super()._prepare_catalog_vals(row), **{name: row.get(name) or False for name in names}}

    @api.model
    def _load_shipped_bonds(self):
        with file_open(SHIPPED_BONDS_FILE, "r", filter_ext=(".csv",)) as file:
            return self._add_rows(list(csv.DictReader(file)), "module")

    def _prepare_instrument_vals(self):
        vals = super()._prepare_instrument_vals()
        if self.kind not in BOND_TYPES:
            return vals
        # In the market the code without a letter is always the one in pesos,
        # whatever the currency of the bond is.
        return {
            **vals, "issuer": self.issuer, "issue_date": self.issue_date, "maturity_date": self.maturity_date,
            "listing_ids": [Command.create({"code": self.code, "currency_id": self.env.ref("base.ARS").id})],
        }
