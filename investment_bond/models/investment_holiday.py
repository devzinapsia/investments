import logging
from datetime import timedelta

from odoo import _, api, fields, models, tools
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_date

from odoo.addons.investment_portfolio.sources import SourceError

from ..sources import BcraSource, InteriorSource

_logger = logging.getLogger(__name__)


class InvestmentHoliday(models.Model):
    """Days without banks, to find the date of the index of a bond.

    Without company: they are the public holidays of the country, and the
    bonds that use them can be shared."""

    _name = "investment.holiday"
    _description = "Investment holiday"
    _inherit = ["investment.source.mixin"]
    _order = "date desc"
    _rec_name = "date"

    date = fields.Date(required=True)
    name = fields.Char(string="Reason", required=True)

    _date_uniq = models.Constraint("UNIQUE (date)", "The holiday is already loaded.")

    @api.model_create_multi
    def create(self, vals_list):
        holidays = super().create(vals_list)
        self.env.registry.clear_cache()
        return holidays

    def write(self, vals):
        result = super().write(vals)
        self.env.registry.clear_cache()
        return result

    def unlink(self):
        result = super().unlink()
        self.env.registry.clear_cache()
        return result

    @api.model
    @tools.ormcache()
    def _get_dates(self):
        # sudo: public dates, the same for every user.
        return frozenset(self.sudo().search([]).mapped("date"))

    @api.model
    def _go_back(self, day, count):
        """The business day that is ``count`` business days before a date."""
        holidays = self._get_dates()
        while count > 0:
            day -= timedelta(days=1)
            if day.weekday() < 5 and day not in holidays:
                count -= 1
        return day

    @api.model
    def _get_missing_years(self, periods):
        """Years of some periods without any holiday loaded.

        :param periods: list of (start, end)
        """
        loaded = {day.year for day in self._get_dates()}
        return sorted({year for period in periods for year in range(period[0].year, period[1].year + 1)} - loaded)

    # ------------------------------------------------------------------
    # Search in a public list
    # ------------------------------------------------------------------
    @api.model
    def _get_source(self):
        """Adapter chosen in the settings. Extension point, with its selection."""
        return {"interior": InteriorSource, "bcra": BcraSource}.get(self.env.company.investment_holiday_source)

    @api.model
    def _get_years_to_search(self):
        """Last year, this one and the next, and the ones the bonds need."""
        year = fields.Date.context_today(self).year
        records = [
            *self.env["investment.instrument"].search([("adjustment_index", "!=", False)]),
            *self.env["investment.operation"].search([
                ("instrument_id.adjustment_index", "!=", False), ("state", "in", ("draft", "waiting"))]),
            *self.env["investment.valuation"].search([("state", "=", "draft")]),
            *self.env["investment.bond.collection"].search([
                ("instrument_id.adjustment_index", "!=", False), ("state", "=", "draft")]),
        ]
        missing = {int(item) for record in records for item in (record.missing_holiday_years or "").split(", ") if item}
        return sorted({year - 1, year, year + 1} | missing)

    def action_search_new(self):
        """Add the holidays that are not loaded. The others are not changed."""
        if not self.env.user.has_group("investment_portfolio.group_investment_accountant"):
            raise AccessError(_("Only accountants can load the holidays."))
        adapter = self._get_source()
        if not adapter:
            raise UserError(_("Choose the source of the holidays in Configuration > Settings."))
        self._lock_search()
        source, name = adapter(), dict(self.env["res.company"]._fields[
            "investment_holiday_source"]._description_selection(self.env))[self.env.company.investment_holiday_source]
        found, missing, years = {}, [], []
        for year in self._get_years_to_search():
            try:
                found.update(source.fetch(year))
                years.append(year)
            except SourceError as error:
                if error.reason != "missing":
                    _logger.warning("Investment holidays: %s failed (%s)", source.url % year, error.reason)
                    raise UserError(self._get_source_error(name, error.reason)) from error
                missing.append(str(year))
        if not years:
            raise UserError(self._get_source_error(name, "missing"))
        loaded = self.search([])
        dates = set(loaded.mapped("date"))
        added = self.create([{"date": day, "name": found[day]} for day in sorted(found) if day not in dates])
        messages = [_("%(count)s holidays were added.", count=len(added)) if added else _("There are no new holidays.")]
        if missing:
            messages.append(_("Not published by the source: %(years)s.", years=", ".join(missing)))
        # Moved by a decree, loaded by mistake or from other source.
        extra = sorted(
            day for day in dates - found.keys() if day.year in years and day.weekday() < 5)
        if extra:
            messages.append(_(
                "Review these ones, loaded before, that the source does not have: %(dates)s.",
                dates=", ".join(format_date(self.env, day) for day in extra[:10])))
        return added._notify_search(name, messages, not missing and not extra, views=("list",))
