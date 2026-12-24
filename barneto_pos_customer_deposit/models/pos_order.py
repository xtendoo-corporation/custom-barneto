from uuid import uuid4

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class PosOrder(models.Model):
    _inherit = "pos.order"

    barneto_is_customer_deposit = fields.Boolean(
        string="Customer deposit",
        readonly=True,
        copy=False,
        help="Money collected from the customer in the POS without a sale "
        "(Entrega a cuenta). It is kept as a credit in the customer account.",
    )

    @api.depends("barneto_is_customer_deposit")
    def _compute_is_invoiced(self):
        # A deposit order has no sale lines: its payment is balanced at the
        # session closing like an invoice payment, so it must be treated as
        # invoiced (no sales or taxes in the closing entry).
        super()._compute_is_invoiced()
        for order in self:
            if order.barneto_is_customer_deposit:
                order.is_invoiced = True

    # -------------------------------------------------------------------------
    # Deposit balance
    # -------------------------------------------------------------------------

    @api.model
    def _barneto_get_customer_deposit_lines(self, partner, company=None):
        """Open receivable credit lines of the deposits of ``partner``."""
        company = company or self.env.company
        commercial_partner = self.env["res.partner"]._find_accounting_partner(
            partner
        )
        receivable_account = commercial_partner.with_company(
            company
        ).property_account_receivable_id
        payments = (
            self.env["pos.payment"]
            .sudo()
            .search(
                [
                    ("pos_order_id.barneto_is_customer_deposit", "=", True),
                    ("pos_order_id.company_id", "=", company.id),
                    (
                        "pos_order_id.partner_id",
                        "child_of",
                        commercial_partner.id,
                    ),
                    ("account_move_id", "!=", False),
                ]
            )
        )
        return payments.account_move_id.line_ids.filtered(
            lambda line: line.parent_state == "posted"
            and line.account_id == receivable_account
            and line.partner_id == commercial_partner
            and not line.reconciled
            and line.company_currency_id.compare_amounts(line.amount_residual, 0)
            < 0
        ).sorted(lambda line: (line.date, line.id))

    @api.model
    def barneto_get_customer_deposit_balance(self, partner_id):
        """Available deposit balance of a customer, called from the POS."""
        partner = self.env["res.partner"].browse(partner_id).exists()
        if not partner:
            return 0.0
        lines = self._barneto_get_customer_deposit_lines(partner)
        return self.env.company.currency_id.round(
            -sum(lines.mapped("amount_residual"))
        )

    # -------------------------------------------------------------------------
    # Deposit registration
    # -------------------------------------------------------------------------

    @api.model
    def barneto_register_customer_deposit(
        self, session_id, partner_id, payment_method_id, amount
    ):
        """Collect a customer deposit in an open POS session.

        A POS order without lines is created in the session with one payment.
        The payment is counted in the session closing, and a journal entry
        moves the amount from the POS receivable account to the customer's
        receivable account, where it stays as a credit until it is used.
        """
        session = self.env["pos.session"].browse(session_id).exists()
        if not session or session.state != "opened":
            raise UserError(_("Open a POS session before registering a deposit."))

        partner = self.env["res.partner"].browse(partner_id).exists()
        if not partner:
            raise UserError(_("Select the customer who makes the deposit."))

        payment_method = (
            self.env["pos.payment.method"].browse(payment_method_id).exists()
        )
        if (
            not payment_method
            or payment_method not in session.config_id.payment_method_ids
            or payment_method.type not in ("cash", "bank")
        ):
            raise UserError(_("Select a cash or bank payment method."))

        currency = session.currency_id
        amount = currency.round(float(amount or 0.0))
        if currency.compare_amounts(amount, 0) <= 0:
            raise UserError(_("The deposit amount must be greater than zero."))

        reference = _("Customer deposit - %s", partner.display_name)
        now = fields.Datetime.now()
        deposit_order = self.create(
            {
                "name": reference,
                "pos_reference": reference,
                "uuid": str(uuid4()),
                "date_order": now,
                "user_id": self.env.uid,
                "amount_tax": 0.0,
                "amount_total": 0.0,
                "amount_paid": 0.0,
                "amount_return": 0.0,
                "company_id": session.company_id.id,
                "pricelist_id": session.config_id.pricelist_id.id,
                "session_id": session.id,
                "partner_id": partner.id,
                "state": "draft",
                "barneto_is_customer_deposit": True,
            }
        )
        payment = self.env["pos.payment"].create(
            {
                "pos_order_id": deposit_order.id,
                "amount": amount,
                "payment_method_id": payment_method.id,
                "payment_date": now,
            }
        )
        deposit_move = deposit_order._barneto_create_customer_deposit_move(payment)
        payment.write({"account_move_id": deposit_move.id})
        deposit_order.write({"amount_paid": amount, "state": "done"})

        return {
            "order_id": deposit_order.id,
            "move_id": deposit_move.id,
            "balance": self.with_company(
                session.company_id
            ).barneto_get_customer_deposit_balance(partner.id),
        }

    def _barneto_create_customer_deposit_move(self, payment):
        self.ensure_one()
        session = self.session_id
        company = session.company_id
        commercial_partner = self.env["res.partner"]._find_accounting_partner(
            self.partner_id
        )
        amounts = session._update_amounts(
            {"amount": 0.0, "amount_converted": 0.0},
            {"amount": payment.amount},
            payment.payment_date,
        )
        move = (
            self.env["account.move"]
            .sudo()
            .with_company(company)
            .with_context(default_journal_id=session.config_id.journal_id.id)
            .create(
                {
                    "journal_id": session.config_id.journal_id.id,
                    "date": fields.Date.context_today(self),
                    "partner_id": commercial_partner.id,
                    "ref": _(
                        "Customer deposit of %(partner)s using %(method)s (%(session)s)",
                        partner=commercial_partner.display_name,
                        method=payment.payment_method_id.name,
                        session=session.name,
                    ),
                }
            )
        )
        credit_line = session._credit_amounts(
            {
                "account_id": commercial_partner.with_company(
                    company
                ).property_account_receivable_id.id,
                "partner_id": commercial_partner.id,
                "name": _("Customer deposit"),
                "move_id": move.id,
            },
            amounts["amount"],
            amounts["amount_converted"],
        )
        debit_line = session._debit_amounts(
            {
                "account_id": company.account_default_pos_receivable_account_id.id,
                "name": _("Customer deposit"),
                "move_id": move.id,
            },
            amounts["amount"],
            amounts["amount_converted"],
        )
        self.env["account.move.line"].sudo().with_company(company).create(
            [credit_line, debit_line]
        )
        move.action_post()
        return move

    # -------------------------------------------------------------------------
    # Deposit use
    # -------------------------------------------------------------------------

    def _barneto_get_deposit_payment_amount(self):
        self.ensure_one()
        return sum(
            self.payment_ids.filtered(
                lambda payment: payment.payment_method_id.barneto_use_customer_deposit
            ).mapped("amount")
        )

    def _apply_invoice_payments(self, is_reverse=False):
        payment_moves = super()._apply_invoice_payments(is_reverse=is_reverse)
        for order in self:
            order._barneto_reconcile_customer_deposits()
        return payment_moves

    def _barneto_reconcile_customer_deposits(self):
        """Pay the order invoice with the customer's open deposits.

        Only the part of the ticket paid with a "use customer deposits"
        payment method is left open on the invoice by the standard flow
        (pay later payments create no payment entry), so reconciling the
        invoice with the deposits settles exactly that part.
        """
        self.ensure_one()
        if not self.account_move or not self.partner_id:
            return
        if self.currency_id.compare_amounts(
            self._barneto_get_deposit_payment_amount(), 0
        ) <= 0:
            return
        commercial_partner = self.env["res.partner"]._find_accounting_partner(
            self.partner_id
        )
        receivable_account = commercial_partner.with_company(
            self.company_id
        ).property_account_receivable_id
        invoice_lines = self.account_move.line_ids.filtered(
            lambda line: line.account_id == receivable_account
            and not line.reconciled
            and line.company_currency_id.compare_amounts(line.amount_residual, 0)
            > 0
        )
        deposit_lines = self._barneto_get_customer_deposit_lines(
            self.partner_id, self.company_id
        )
        if invoice_lines and deposit_lines:
            (invoice_lines | deposit_lines).sudo().with_company(
                self.company_id
            ).reconcile()
