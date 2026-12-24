from odoo import models


class PosSession(models.Model):
    _inherit = "pos.session"

    def get_closing_control_data(self):
        data = super().get_closing_control_data()
        deposit_payments = (
            self._get_closed_orders()
            .filtered("barneto_is_customer_deposit")
            .payment_ids.sorted("payment_date")
        )
        data["barneto_deposits"] = {
            "total_amount": sum(deposit_payments.mapped("amount")),
            "transactions": [
                {
                    "id": payment.id,
                    "name": "%s (%s)"
                    % (
                        payment.pos_order_id.partner_id.display_name,
                        payment.payment_method_id.name,
                    ),
                    "amount": payment.amount,
                }
                for payment in deposit_payments
            ],
        }
        return data
