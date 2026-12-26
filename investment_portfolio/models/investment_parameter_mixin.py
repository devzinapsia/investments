from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .res_company import COST_METHODS, COST_SCOPES, DOLLARS

# Inheritable parameter -> res.company field with the global value, if any.
PARAMETER_FIELDS = {
    "cost_method": "investment_cost_method",
    "cost_scope": "investment_cost_scope",
    "profile_id": "investment_profile_id",
    "product_id": None,
    "price_max_age": "investment_price_max_age",
    # Only for the types that allow it, so there is no global value.
    "dollar": None,
}


class InvestmentParameterMixin(models.AbstractModel):
    """Parameters that a level can override; an empty value means "inherit".

    They are company dependent: instruments and types can be shared by several
    companies, and each one keeps its own values. No ``default=`` here, it
    would break the inheritance.
    """

    _name = "investment.parameter.mixin"
    _description = "Investment parameters"
    _inherit = ["mail.thread"]

    # copy=False: users who cannot set parameters can still duplicate records.
    cost_method = fields.Selection(
        COST_METHODS, string="Cost method", company_dependent=True, copy=False,
        help="Leave it empty to inherit the value.",
    )
    cost_scope = fields.Selection(
        COST_SCOPES, string="Cost scope", company_dependent=True, copy=False,
        help="Per account, each account keeps its own cost. Unified, all the accounts of the company share it. "
             "Leave it empty to inherit the value.",
    )
    profile_id = fields.Many2one(
        "investment.accounting.profile", string="Accounting profile", company_dependent=True, copy=False,
        check_company=True, ondelete="restrict",
        help="Leave it empty to inherit the value.",
    )
    product_id = fields.Many2one(
        "product.product", string="Asset product", company_dependent=True, copy=False,
        check_company=True, ondelete="restrict", domain="[('type', '=', 'service')]",
        help="Service of the asset bills. Its expense account is the account of the investment. "
             "Leave it empty to inherit the value.",
    )
    price_max_age = fields.Integer(
        string="Maximum age of the prices", company_dependent=True, copy=False,
        help="Days a price can be used after its date. Leave it at zero to inherit the value.",
    )
    dollar = fields.Selection(
        DOLLARS, string="Dollar", company_dependent=True, copy=False,
        help="Exchange rate of the operations and the prices in dollars. Leave it empty to inherit the value; "
             "without any, the official one.",
    )
    can_edit_parameters = fields.Boolean(string="Can edit parameters", compute="_compute_can_edit_parameters")

    def _get_parameter_company(self):
        """Company whose parameters apply to the record."""
        return self.env.company

    @api.depends_context("uid", "company")
    def _compute_can_edit_parameters(self):
        is_admin = self.env.user.has_group("investment_portfolio.group_investment_admin")
        for record in self:
            record.can_edit_parameters = is_admin and record._get_parameter_company() == self.env.company

    @api.constrains("profile_id")
    def _check_profile_company(self):
        """check_company only gives the domain here: the check of Odoo fails
        with an AttributeError on models without company, as the types."""
        for record in self:
            # sudo: the profile may belong to a company the user cannot read.
            profile = record.profile_id.sudo()
            if profile and profile.company_id != self.env.company:
                raise ValidationError(_("The accounting profile belongs to another company."))

    @api.constrains("product_id")
    def _check_product_account(self):
        for record in self:
            if record.product_id:
                record.product_id._get_investment_account(self.env.company)

    @api.constrains("price_max_age")
    def _check_price_max_age(self):
        if any(record.price_max_age < 0 for record in self):
            raise ValidationError(_("The maximum age of the prices cannot be negative."))

    @api.constrains("dollar")
    def _check_dollar(self):
        for record in self:
            instrument_type = record.type_id if "type_id" in record._fields else record
            if record.dollar in ("mep", "ccl") and not instrument_type.allows_dollar:
                raise ValidationError(_(
                    "%(type)s always uses the official rate: MEP and CCL are only for the instrument types that allow them.",
                    type=instrument_type.display_name,
                ))

    def _check_parameter_access(self):
        if not self.env.su and not self.env.user.has_group("investment_portfolio.group_investment_admin"):
            raise AccessError(_("Only investment administrators can change the parameters."))

    def _check_parameter_company(self):
        """The values are stored for the active company: refuse to save them
        where they would never apply."""
        for record in self:
            company = record._get_parameter_company()
            if company != self.env.company:
                raise UserError(_(
                    "%(record)s belongs to %(company)s. Switch to that company to change its parameters.",
                    record=record.display_name, company=company.name,
                ))

    def _get_parameter_labels(self):
        self.ensure_one()
        labels = {}
        for name in PARAMETER_FIELDS:
            field = self._fields[name]
            value = self[name]
            if field.type == "many2one":
                # sudo: only the name, for the chatter of this record.
                labels[name] = value.sudo().display_name if value else _("Inherited")
            elif field.type == "integer":
                labels[name] = str(value) if value else _("Inherited")
            else:
                labels[name] = dict(field._description_selection(self.env))[value] if value else _("Inherited")
        return labels

    def _log_parameter_changes(self, old_labels):
        """Log old and new values with the company they belong to.

        The standard tracking does not say the company, and it merges the
        changes made for two companies in one transaction.
        """
        for record in self:
            new_labels = record._get_parameter_labels()
            changes = Markup().join(
                Markup("<li>%s: %s → %s</li>") % (
                    self._fields[name]._description_string(self.env), old_labels[record.id][name], new_labels[name],
                )
                for name in PARAMETER_FIELDS if old_labels[record.id][name] != new_labels[name]
            )
            if changes:
                record._message_log(body=Markup("<p>%s</p><ul>%s</ul>") % (
                    _("Parameters changed for %(company)s", company=self.env.company.name), changes,
                ))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if any(vals.get(name) for name in PARAMETER_FIELDS):
                self._check_parameter_access()
            # Explicit empty values, so default_* context keys or user
            # defaults can neither skip the check nor set a parameter silently.
            for name in PARAMETER_FIELDS:
                vals.setdefault(name, False)
        records = super().create(vals_list)
        inherited = dict.fromkeys(PARAMETER_FIELDS, _("Inherited"))
        for record, vals in zip(records, vals_list):
            if any(vals[name] for name in PARAMETER_FIELDS):
                record._check_parameter_company()
                record._log_parameter_changes({record.id: inherited})
        return records

    def write(self, vals):
        if not any(name in vals for name in PARAMETER_FIELDS):
            return super().write(vals)
        self._check_parameter_access()
        old_labels = {record.id: record._get_parameter_labels() for record in self}
        result = super().write(vals)
        self._check_parameter_company()
        self._log_parameter_changes(old_labels)
        return result
