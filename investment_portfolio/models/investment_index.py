import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import format_date

from ..sources import SERIES, BcraIndexSource, SourceError

_logger = logging.getLogger(__name__)

INDEX_TYPES = [("uva", "UVA"), ("cer", "CER")]
# They are published in advance, about a month. A date beyond is a mistake.
MAX_DAYS_AHEAD = 60
# Asked again each time, in case one was corrected.
REVIEW_DAYS = 30
# Between a value loaded by hand and the official one, for its rounding.
MAX_DIFFERENCE = 0.0001


class InvestmentIndex(models.Model):
    """Value of an index on each date, to adjust the investments that use it."""

    _name = "investment.index"
    _description = "Investment index"
    _inherit = ["investment.quote.mixin", "investment.source.mixin"]
    _order = "date desc, index_type, id desc"
    _rec_name = "index_type"
    _source_priority = ("manual", "excel", "bcra")

    company_id = fields.Many2one(
        "res.company", required=True, index=True, default=lambda self: self.env.company)
    index_type = fields.Selection(INDEX_TYPES, string="Index", required=True)
    value = fields.Float(digits=(16, 6), required=True, aggregator="avg")
    source = fields.Selection(selection_add=[("bcra", "Central bank")], ondelete={"bcra": "cascade"})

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

    # ------------------------------------------------------------------
    # Search in a public list
    # ------------------------------------------------------------------
    @api.model
    def _get_source(self, company):
        """Adapter chosen in the settings. Extension point, with its selection."""
        return {"bcra": BcraIndexSource}.get(company.investment_index_source)

    @api.model
    def _get_search_start(self, company, index_type):
        """The whole series the first time: a bond may need an old date."""
        first = SERIES[index_type][1]
        domain = [("company_id", "=", company.id), ("index_type", "=", index_type), ("source", "=", "bcra")]
        oldest = self.search(domain, order="date", limit=1)
        if not oldest or oldest.date > first:
            return first
        today = fields.Date.context_today(self)
        return min(self.search(domain, order="date desc", limit=1).date, today) - timedelta(days=REVIEW_DAYS)

    @api.model
    def _search_new(self, company, source):
        """Add the values that are not loaded, and correct the ones the source
        has corrected. The ones loaded by hand are never changed.

        :return: number of new values, and the ones loaded by hand that differ
        """
        limit = fields.Date.context_today(self) + timedelta(days=MAX_DAYS_AHEAD)
        found = {
            index_type: source.fetch(index_type, self._get_search_start(company, index_type)) for index_type in SERIES}
        before = self.search_count([("company_id", "=", company.id)])
        self._load_quotes([
            {"company_id": company.id, "index_type": index_type, "date": day, "value": value, "source": "bcra"}
            for index_type, values in found.items() for day, value in sorted(values.items()) if day <= limit
        ], ["company_id", "index_type"], "value")
        different = self.search([
            ("company_id", "=", company.id), ("source", "!=", "bcra"), ("index_type", "in", list(SERIES)),
        ]).filtered(lambda index: index.date in found[index.index_type]
                    and abs(index.value / found[index.index_type][index.date] - 1) > MAX_DIFFERENCE)
        return self.search_count([("company_id", "=", company.id)]) - before, different

    def action_search_new(self):
        if not self.env.user.has_group("investment_portfolio.group_investment_operator"):
            raise AccessError(_("Only operators can load the indexes."))
        self.check_access("create")
        company = self.env.company
        source = self._get_source(company)
        if not source:
            raise UserError(_("Choose the source of the indexes in Configuration > Settings."))
        self._lock_search()
        name = dict(self._fields["source"]._description_selection(self.env))[company.investment_index_source]
        try:
            count, different = self._search_new(company, source())
        except SourceError as error:
            _logger.warning("Investment indexes: %s failed (%s)", company.investment_index_source, error.reason)
            raise UserError(self._get_source_error(name, error.reason)) from error
        messages = [_("%(count)s values were added.", count=count) if count else _("There are no new values.")]
        if different:
            messages.append(_(
                "Review these ones, loaded by hand, that are not the ones of the source: %(values)s. They are still used.",
                values=", ".join(
                    "%s %s" % (index.index_type.upper(), format_date(self.env, index.date)) for index in different[:10])))
        return self.search([("company_id", "=", company.id)], limit=1)._notify_search(
            _("UVA and CER indexes"), messages, not different, views=("list", "graph"),
            domain=[("company_id", "=", company.id)])

    @api.model
    def _cron_get_indexes(self):
        """Only the companies in pesos: the others cannot use these indexes."""
        companies = self.env["res.company"].search([
            ("currency_id.name", "=", "ARS"), ("investment_index_source", "!=", False)])
        for company in companies:
            Index = self.with_company(company)
            try:
                with self.env.cr.savepoint():
                    count, _different = Index._search_new(company, Index._get_source(company)())
                _logger.info("Investment indexes: %s new values, company %s", count, company.id)
            except (SourceError, UserError) as error:
                # Tried again the next day. The screens that need a value warn.
                _logger.warning("Investment indexes: company %s, the search failed (%s)",
                                company.id, getattr(error, "reason", type(error).__name__))
