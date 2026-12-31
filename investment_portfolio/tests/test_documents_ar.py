from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import InvestmentCommon


@tagged("post_install", "post_install_l10n", "-at_install")
class TestDocumentsArgentina(InvestmentCommon):
    """E1-17: runs only with l10n_ar installed."""

    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template("ar_ri")
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        cuit = {
            "l10n_latam_identification_type_id": cls.env.ref("l10n_ar.it_cuit").id, "vat": "30111111118",
            "l10n_ar_afip_responsibility_type_id": cls.env.ref("l10n_ar.res_IVARI").id,
            "country_id": cls.env.ref("base.ar").id,
        }
        cls.company_a.partner_id.write(cuit)
        cls.broker.write({**cuit, "vat": "30714295698"})
        cls.vat = cls.env["account.tax"].search([
            ("company_id", "=", cls.company_a.id), ("type_tax_use", "=", "purchase"), ("amount", "=", 21),
            ("tax_group_id.l10n_ar_vat_afip_code", "=", "5"),
        ], limit=1)
        cls.charge_product.supplier_taxes_id = cls.vat
        cls.profile_a.charges_journal_id.l10n_latam_use_documents = True

    def _complete(self, charge, number="00001-00000001"):
        charge = charge.with_user(self.users["accountant"]).with_context(allowed_company_ids=self.company_a.ids)
        charge.write({
            "l10n_latam_document_type_id": self.env.ref("l10n_ar.dc_a_f").id, "l10n_latam_document_number": number})
        charge.action_post()

    def test_e1_17_fiscal_documents(self):
        buy = self._operation("buy", 100, 1000, **self._charges(500))
        asset, charge = buy.asset_move_id, buy.charge_move_id
        self.assertEqual((asset.state, charge.state), ("posted", "draft"))
        self.assertTrue(buy.is_charge_number_pending)
        self.assertFalse(buy.has_draft_documents)
        self.assertFalse(asset.l10n_latam_use_documents)
        self.assertTrue(charge.l10n_latam_use_documents)
        self._assert_books()
        self._complete(charge)
        self.assertRecordValues(charge, [{"state": "posted", "amount_total": 605, "date": self.day}])
        self.assertFalse(buy.is_charge_number_pending)
        self._assert_books()

    def test_e1_17_vat_book(self):
        """The VAT book of Enterprise has the charges and not the asset."""
        if "account.ar.vat.line" not in self.env:
            self.skipTest("l10n_ar_reports is not installed")
        buy = self._operation("buy", 100, 1000, **self._charges(500))
        self._complete(buy.charge_move_id)
        self.env.flush_all()
        lines = self.env["account.ar.vat.line"].search([("move_id", "in", buy.move_ids.ids)])
        self.assertEqual(lines.move_id, buy.charge_move_id)
        self.assertAlmostEqual(sum(lines.mapped("vat_21")), 105)
        report = self.env.ref("l10n_ar_reports.l10n_ar_vat_book_report")
        domain = report.get_options({})["forced_domain"]
        moves = self.env["account.move.line"].search([*domain, ("move_id", "in", buy.move_ids.ids)]).move_id
        self.assertEqual(moves, buy.charge_move_id)

    def test_withholdings_without_fiscal_document(self):
        """The commission waits for its number; the withholding does not, and
        it is not in the VAT book."""
        product = self._new_service(self.asset_account.copy({"code": "TWH1"}), is_investment_withholding=True)
        self.profile_a.charge_product_ids += product
        self._operation("buy", 100, 1000)
        sale = self._operation("sell", 10, 1000, days=1, charge_ids=[
            *self._charges(50)["charge_ids"], (0, 0, {"product_id": product.id, "amount": 100})])
        charge, withholding = sale.charge_move_id, sale.withholding_move_id
        self.assertEqual((charge.state, withholding.state), ("draft", "posted"))
        self.assertTrue(charge.l10n_latam_use_documents)
        self.assertFalse(withholding.l10n_latam_use_documents or withholding.amount_tax)
        self.assertTrue(sale.is_charge_number_pending)
        with self.assertRaisesRegex(ValidationError, "fiscal documents"), self.env.cr.savepoint():
            self.company_a.investment_withholding_journal_id = self.profile_a.charges_journal_id
        if "account.ar.vat.line" in self.env:
            self._complete(charge)
            self.env.flush_all()
            lines = self.env["account.ar.vat.line"].search([("move_id", "in", sale.move_ids.ids)])
            self.assertEqual(lines.move_id, charge)
        self._assert_books()

    def test_cancel_with_fiscal_charges(self):
        buy = self._operation("buy", 100, 1000, **self._charges(500))
        buy.action_cancel()
        self.assertEqual(buy.charge_move_id.state, "cancel")
        buy = self._operation("buy", 100, 1000, **self._charges(500))
        self._complete(buy.charge_move_id)
        with self.assertRaisesRegex(UserError, "credit note of the institution"):
            buy.action_cancel()
        self.assertEqual(buy.state, "confirmed")
        accountant = self.users["accountant"]
        wizard = self.env["account.move.reversal"].with_user(accountant).with_context(
            active_model="account.move", active_ids=buy.charge_move_id.ids, allowed_company_ids=self.company_a.ids,
        ).create({
            "date": self.day, "journal_id": buy.charge_move_id.journal_id.id,
            "l10n_latam_document_type_id": self.env.ref("l10n_ar.dc_a_nc").id,
            "l10n_latam_document_number": "00001-00000002",
        })
        credit = self.env["account.move"].browse(wizard.refund_moves()["res_id"])
        if credit.state == "draft":
            credit.action_post()
        self.assertEqual(buy.charge_move_id.payment_state, "reversed")
        buy.action_cancel()
        self.assertEqual(buy.state, "cancelled")
        self._assert_books()
