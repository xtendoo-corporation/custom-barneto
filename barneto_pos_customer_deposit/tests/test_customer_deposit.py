import odoo
from odoo.exceptions import UserError, ValidationError

from odoo.addons.point_of_sale.tests.common import TestPoSCommon


@odoo.tests.tagged("post_install", "-at_install")
class TestBarnetoCustomerDeposit(TestPoSCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.config = cls.basic_config
        cls.product = cls.create_product("Barneto suit", cls.categ_basic, 100, 50)
        cls.deposit_pm = cls.env["pos.payment.method"].create(
            {
                "name": "Saldo a favor",
                "split_transactions": True,
                "barneto_use_customer_deposit": True,
            }
        )
        cls.config.write(
            {
                "payment_method_ids": [
                    (
                        6,
                        0,
                        (
                            cls.cash_pm1
                            | cls.bank_pm1
                            | cls.pay_later_pm
                            | cls.deposit_pm
                        ).ids,
                    )
                ]
            }
        )

    # Helpers ----------------------------------------------------------------

    def _balance(self, partner=None):
        return self.env["pos.order"].barneto_get_customer_deposit_balance(
            (partner or self.customer).id
        )

    def _register_deposit(self, amount, payment_method=None, partner=None):
        session = self.config.current_session_id
        return self.env["pos.order"].barneto_register_customer_deposit(
            session.id,
            (partner or self.customer).id,
            (payment_method or self.cash_pm1).id,
            amount,
        )

    def _sell(self, payments, customer=None):
        return self._create_orders(
            [
                {
                    "pos_order_lines_ui_args": [(self.product, 1)],
                    "payments": payments,
                    "customer": customer or self.customer,
                    "is_invoiced": False,
                    "uuid": self.create_random_uid(),
                }
            ]
        ).popitem()[1]

    def _close_current_session(self):
        session = self.config.current_session_id
        cash_amount = sum(
            session.order_ids.payment_ids.filtered(
                lambda payment: payment.payment_method_id.is_cash_count
            ).mapped("amount")
        )
        session.post_closing_cash_details(cash_amount)
        session.close_session_from_ui()
        return session

    def _assert_amount(self, value, expected):
        self.assertTrue(
            self.env.company.currency_id.is_zero(value - expected),
            "%s != %s" % (value, expected),
        )

    # Tests --------------------------------------------------------------------

    def test_cash_deposit_is_counted_and_left_in_favour(self):
        self.open_new_session()
        session = self.config.current_session_id

        result = self._register_deposit(300)

        order = self.env["pos.order"].browse(result["order_id"])
        self.assertTrue(order.barneto_is_customer_deposit)
        self.assertTrue(order.is_invoiced)
        self.assertEqual(order.state, "done")
        self.assertEqual(order.session_id, session)
        self.assertFalse(order.lines)
        self.assertEqual(order.payment_ids.payment_method_id, self.cash_pm1)
        self._assert_amount(result["balance"], 300)
        self._assert_amount(self._balance(), 300)

        closing_data = session.get_closing_control_data()
        self._assert_amount(
            closing_data["default_cash_details"]["payment_amount"], 300
        )
        self._assert_amount(closing_data["barneto_deposits"]["total_amount"], 300)
        self.assertEqual(len(closing_data["barneto_deposits"]["transactions"]), 1)

        self._close_current_session()

        self.assertEqual(session.state, "closed")
        deposit_move = order.payment_ids.account_move_id
        pos_receivable = deposit_move.line_ids.filtered(
            lambda line: line.account_id
            == self.env.company.account_default_pos_receivable_account_id
        )
        self.assertTrue(pos_receivable.reconciled)
        # No sale or tax is booked for the deposit.
        self.assertFalse(
            session.move_id.line_ids.filtered(
                lambda line: line.account_id == self.sales_account
            )
        )
        # The money stays as a credit of the customer after the closing.
        self._assert_amount(self._balance(), 300)

    def test_card_deposit_is_counted_in_its_payment_method(self):
        self.open_new_session()
        session = self.config.current_session_id

        self._register_deposit(150, payment_method=self.bank_pm1)

        closing_data = session.get_closing_control_data()
        bank_data = next(
            method
            for method in closing_data["non_cash_payment_methods"]
            if method["id"] == self.bank_pm1.id
        )
        self._assert_amount(bank_data["amount"], 150)
        self._assert_amount(self._balance(), 150)
        self._close_current_session()
        self.assertEqual(session.state, "closed")

    def test_deposit_pays_a_later_ticket(self):
        self.open_new_session()
        self._register_deposit(300)

        order = self._sell([(self.deposit_pm, 100)])

        self.assertTrue(order.account_move)
        self.assertEqual(order.account_move.payment_state, "paid")
        self._assert_amount(self._balance(), 200)

        session = self._close_current_session()
        self.assertEqual(session.state, "closed")
        self._assert_amount(self._balance(), 200)

    def test_deposit_and_cash_pay_a_ticket_in_another_session(self):
        self.open_new_session()
        self._register_deposit(60, payment_method=self.bank_pm1)
        self._close_current_session()

        self.open_new_session()
        order = self._sell([(self.deposit_pm, 60), (self.cash_pm1, 40)])

        self.assertEqual(order.account_move.payment_state, "paid")
        self._assert_amount(self._balance(), 0)
        session = self._close_current_session()
        self.assertEqual(session.state, "closed")

    def test_deposit_is_an_outstanding_credit_on_backend_invoices(self):
        self.open_new_session()
        result = self._register_deposit(80)
        self._close_current_session()

        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.customer.id,
                "invoice_line_ids": [
                    (0, 0, {"product_id": self.product.id, "price_unit": 100})
                ],
            }
        )
        invoice.action_post()
        deposit_line = self.env["account.move"].browse(
            result["move_id"]
        ).line_ids.filtered(lambda line: line.partner_id and line.credit)
        invoice.js_assign_outstanding_line(deposit_line.id)

        self.assertEqual(invoice.payment_state, "partial")
        self._assert_amount(self._balance(), 0)

    def test_deposit_balance_is_per_customer(self):
        self.open_new_session()
        self._register_deposit(50)
        self._assert_amount(self._balance(self.other_customer), 0)

    def test_invalid_deposits_are_rejected(self):
        self.open_new_session()
        with self.assertRaises(UserError):
            self._register_deposit(0)
        with self.assertRaises(UserError):
            self._register_deposit(10, payment_method=self.pay_later_pm)
        with self.assertRaises(ValidationError):
            self.env["pos.payment.method"].create(
                {
                    "name": "Wrong deposit method",
                    "journal_id": self.company_data["default_journal_bank"].id,
                    "barneto_use_customer_deposit": True,
                }
            )
