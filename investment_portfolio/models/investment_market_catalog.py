import csv
import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain
from odoo.tools import file_open

from ..sources import BymaSource, CafciSource, SourceError

_logger = logging.getLogger(__name__)

SHIPPED_FILE = "investment_portfolio/data/investment.market.catalog.csv"

INSTRUMENT_TYPES = {
    "stock": "investment_portfolio.instrument_type_stock",
    "cedear": "investment_portfolio.instrument_type_cedear",
    "fund": "investment_portfolio.instrument_type_fund",
}


class InvestmentMarketCatalog(models.Model):
    """Instruments of the market, shared by all the companies.

    It is only a list to choose from: it does not create any instrument until
    a user loads the chosen ones, and changing it never changes them.
    """

    _name = "investment.market.catalog"
    _description = "Investment market catalog"
    _inherit = ["mail.thread", "investment.source.mixin"]
    _order = "kind, fund_manager, name, id"
    _rec_names_search = ["name", "code", "fund_manager"]

    kind = fields.Selection(
        [("stock", "Argentine stock"), ("cedear", "CEDEAR"), ("fund", "Mutual fund")], required=True, tracking=True)
    # Checked in Python: some lists have no codes, and the user completes them.
    code = fields.Char(copy=False, tracking=True, help="Ticker, or CAFCI code of the mutual funds.")
    name = fields.Char(required=True, tracking=True)
    currency_id = fields.Many2one("res.currency", required=True, tracking=True)
    fund_manager = fields.Char(index=True, tracking=True)
    fund_depositary = fields.Char(string="Depositary", tracking=True)
    active = fields.Boolean(default=True, tracking=True)
    source = fields.Selection(
        [("module", "Module"), ("manual", "Manual"), ("cafci", "CAFCI"), ("byma", "BYMA")],
        default="manual", readonly=True, copy=False, help="Where it was taken from.")
    source_key = fields.Char(
        string="Source key", readonly=True, copy=False, help="Identifies it in a list without codes, so it is not added twice.")
    is_loaded = fields.Boolean(
        string="Loaded", compute="_compute_is_loaded", search="_search_is_loaded",
        help="There is already an instrument for it, active or archived.",
    )

    _code_uniq = models.Constraint("UNIQUE (kind, code)", "The code must be unique in the catalog.")
    _source_key_uniq = models.Constraint("UNIQUE (source_key)", "The instrument is already in the catalog.")

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._normalize_vals(vals) for vals in vals_list])

    def write(self, vals):
        return super().write(self._normalize_vals(vals))

    @api.model
    def _normalize_vals(self, vals):
        """The code is compared with the ticker of the instruments."""
        if isinstance(vals.get("code"), str):
            return {**vals, "code": vals["code"].strip().upper() or False}
        return vals

    @api.model
    def _get_kinds_without_code(self):
        """Kinds whose code can be completed later. Extension point."""
        return ()

    @api.constrains("kind", "code")
    def _check_code(self):
        if any(not item.code and item.kind not in self._get_kinds_without_code() for item in self):
            raise ValidationError(_("Enter the code of the instrument."))

    @api.depends("kind", "code", "name")
    @api.depends_context("company")
    def _compute_is_loaded(self):
        loaded = self._filter_loaded()
        for item in self:
            item.is_loaded = item in loaded

    def _search_is_loaded(self, operator, value):
        if operator != "in":
            return NotImplemented
        loaded = Domain("id", "in", self.with_context(active_test=False).search([])._filter_loaded().ids)
        return loaded if True in value else ~loaded

    @api.model
    def _get_instrument_types(self):
        return {kind: self.env.ref(xmlid, raise_if_not_found=False) for kind, xmlid in INSTRUMENT_TYPES.items()}

    @api.model
    def _get_text_key(self, text):
        return " ".join((text or "").split()).lower()

    def _filter_loaded(self):
        """The ones that already are instruments of the company, or shared.
        The funds loaded by hand have no CAFCI code: their name is compared."""
        kinds = {instrument_type.id: kind for kind, instrument_type in self._get_instrument_types().items()
                 if instrument_type}
        codes, names = set(), set()
        for instrument in self.env["investment.instrument"].with_context(active_test=False).search_fetch([
            ("type_id", "in", list(kinds)), ("company_id", "in", (False, self.env.company.id)),
        ], ["type_id", "ticker", "name", "cafci_code"]):
            kind = kinds[instrument.type_id.id]
            if kind == "fund":
                codes.add((kind, instrument.cafci_code))
                names.add(self._get_text_key(instrument.name))
            else:
                codes.add((kind, instrument.ticker))
        return self.filtered(
            lambda item: item.code and (item.kind, item.code) in codes
            or item.kind == "fund" and self._get_text_key(item.name) in names)

    # ------------------------------------------------------------------
    # New rows
    # ------------------------------------------------------------------
    @api.model
    def _get_known_codes(self):
        """Archived ones included, so they are not added again."""
        return {(item.kind, item.code) for item in self.with_context(active_test=False).search_fetch(
            [("code", "!=", False)], ["kind", "code"])}

    @api.model
    def _add_rows(self, rows, source):
        """Create the ones the catalog does not have. The others are not changed.

        :param rows: list of dicts, as ``MarketSource.fetch`` returns them
        """
        known = self._get_known_codes()
        known_keys = set(self.with_context(active_test=False).search([("source_key", "!=", False)]).mapped("source_key"))
        currencies = {
            currency.name: currency.id
            for currency in self.env["res.currency"].with_context(active_test=False).search([])}
        vals_list = []
        for row in rows:
            code, source_key = (row["kind"], row.get("code")), row.get("source_key")
            if row.get("code") and code in known or source_key and source_key in known_keys:
                continue
            known.add(code)
            known_keys.add(source_key)
            vals_list.append({**self._prepare_catalog_vals(row), "currency_id": currencies[row["currency"]], "source": source})
        # They can be thousands: the source and the date are in the record.
        return self.with_context(tracking_disable=True).create(vals_list).with_env(self.env)

    @api.model
    def _prepare_catalog_vals(self, row):
        """Extension point."""
        return {
            "kind": row["kind"], "code": row.get("code"), "name": row["name"], "source_key": row.get("source_key"),
            "fund_manager": row.get("fund_manager"), "fund_depositary": row.get("fund_depositary"),
        }

    @api.model
    def _load_shipped_rows(self):
        with file_open(SHIPPED_FILE, "r", filter_ext=(".csv",)) as file:
            rows = [{**row, "currency": row["currency_id:id"].partition(".")[2]} for row in csv.DictReader(file)]
        return self._add_rows(rows, "module")

    @api.model
    def _get_adapters(self):
        """{value of the field ``source``: adapter}. Extension point."""
        return {"cafci": CafciSource, "byma": BymaSource}

    @api.model
    def _get_source_fields(self):
        """Fields of the company with the chosen lists, and what to say if one
        is empty. Extension point."""
        return {
            "investment_fund_source": _("Mutual funds were not searched: they have no source in the settings."),
            "investment_stock_source": _("Stocks and CEDEARs were not searched: they have no source in the settings."),
        }

    @api.model
    def _get_sources(self):
        """Lists chosen in the settings: {value of the field ``source``: adapter}."""
        adapters, chosen = self._get_adapters(), [self.env.company[name] for name in self._get_source_fields()]
        return {source: adapters[source]() for source in chosen if source in adapters}

    def action_search_new(self):
        """Add to the catalog the instruments of the public lists it does not
        have, and show them. Nothing else is changed."""
        if not self.env.user.has_group("investment_portfolio.group_investment_accountant"):
            raise AccessError(_("Only accountants can search for new instruments."))
        sources = self._get_sources()
        if not sources:
            raise UserError(_("Choose where to search in Configuration > Settings."))
        self._lock_search()
        labels = dict(self._fields["source"]._description_selection(self.env))
        known, added, errors, unknown = self._get_known_codes(), self.browse(), [], []
        for key, source in sources.items():
            try:
                rows, left_out = source.fetch(known)
            except SourceError as error:
                _logger.warning("Investment catalog: %s failed (%s)", key, error.reason)
                errors.append(self._get_source_error(labels[key], error.reason))
                continue
            added |= self._add_rows(rows, key)
            unknown += left_out
        if len(errors) == len(sources):
            raise UserError("\n".join(errors))
        messages = [_("%(count)s new instruments were added.", count=len(added)) if added
                    else _("There are no new instruments.")]
        messages += errors
        if unknown:
            messages.append(_(
                "%(count)s codes could not be identified: %(codes)s. Search again or add them by hand.",
                count=len(unknown), codes=", ".join(sorted(unknown)[:10])))
        without_code = added.filtered(lambda item: not item.code)
        if without_code:
            messages.append(_(
                "%(count)s have no code, which the source does not publish: complete it to load them.",
                count=len(without_code)))
        messages += [text for name, text in self._get_source_fields().items() if not self.env.company[name]]
        return added._notify_search(_("New in the catalog"), messages, not errors and not unknown)

    def action_load(self):
        """Create the instruments of the chosen rows. The ones that already
        exist are skipped and never changed."""
        if not self.env.user.has_group("investment_portfolio.group_investment_accountant"):
            raise AccessError(_("Only accountants can load instruments."))
        self.check_access("read")
        pending = self - self._filter_loaded()
        if not pending:
            raise UserError(_("The chosen instruments are already loaded."))
        without_code = pending.filtered(lambda item: not item.code)
        if without_code:
            raise UserError(_(
                "Complete first the code of these instruments: %(names)s.", names=", ".join(without_code[:10].mapped("name"))))
        inactive = pending.currency_id.filtered(lambda currency: not currency.active)
        if inactive:
            raise UserError(_(
                "Activate first in Accounting the currencies of the chosen instruments: %(currencies)s.",
                currencies=", ".join(inactive.mapped("name")),
            ))
        types = pending._get_instrument_types()
        missing = {item.kind for item in pending if not types[item.kind]}
        if missing:
            raise UserError(_("The instrument type of the chosen instruments does not exist. Update the module."))
        own = pending._get_company_only_codes(types)
        instruments = self.env["investment.instrument"].create([{
            **item._prepare_instrument_vals(),
            "type_id": types[item.kind].id,
            "company_id": self.env.company.id if (types[item.kind].id, item.code) in own else False,
        } for item in pending])
        return {
            "type": "ir.actions.act_window", "name": _("Loaded instruments"), "res_model": "investment.instrument",
            "view_mode": "list,form", "domain": [("id", "in", instruments.ids)],
        }

    def _prepare_instrument_vals(self):
        """Extension point."""
        self.ensure_one()
        vals = {"name": self.name, "currency_id": self.currency_id.id}
        if self.kind == "fund":
            return {**vals, "cafci_code": self.code, "fund_manager": self.fund_manager,
                    "fund_depositary": self.fund_depositary}
        return {**vals, "ticker": self.code}

    def _get_company_only_codes(self, types):
        """Tickers another company has for itself: they cannot be shared, so
        the new instrument is only of the active company."""
        # sudo: to know if the ticker is free. Nothing of the other company is shown.
        others = self.env["investment.instrument"].sudo().with_context(active_test=False).search_fetch([
            ("type_id", "in", [item.id for item in types.values() if item]),
            ("ticker", "in", self.filtered(lambda item: item.kind != "fund").mapped("code")),
            ("company_id", "not in", (False, self.env.company.id)),
        ], ["type_id", "ticker"])
        return {(instrument.type_id.id, instrument.ticker) for instrument in others}
