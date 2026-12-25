from odoo import _, models
from odoo.exceptions import ValidationError

INVESTMENT_ACCOUNT_TYPES = ("asset_current", "asset_non_current")


class ProductProduct(models.Model):
    _inherit = "product.product"

    def _get_investment_account(self, company):
        """Investments account of the product of an asset, or an error if the
        product cannot be used for it."""
        self.ensure_one()
        # sudo: operators cannot read every account. Only used to validate
        # it and to book the operation.
        product = self.sudo().with_company(company)
        if product.company_id and product.company_id != company:
            raise ValidationError(_("The product %(product)s belongs to another company.", product=product.display_name))
        if product.type != "service":
            raise ValidationError(_("The product %(product)s must be a service.", product=product.display_name))
        # It can also come from the product category or the company.
        account = product.product_tmpl_id.get_product_accounts()["expense"]
        if not account or not account.active or account.account_type not in INVESTMENT_ACCOUNT_TYPES:
            raise ValidationError(_(
                "The expense account of the product %(product)s must be an active current or non-current asset account: "
                "it is the account of the investment.",
                product=product.display_name,
            ))
        if account.currency_id and account.currency_id != company.currency_id:
            raise ValidationError(_(
                "The account %(account)s only accepts one foreign currency. The results are booked in the currency of "
                "the company: use an account without currency.",
                account=account.display_name,
            ))
        return account
