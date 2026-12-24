from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class PosPaymentMethod(models.Model):
    _inherit = "pos.payment.method"

    barneto_use_customer_deposit = fields.Boolean(
        string="Use customer deposits",
        help="Payments with this method are covered by the customer's "
        "deposits registered from the POS (Entrega a cuenta).",
    )

    @api.constrains("barneto_use_customer_deposit", "journal_id", "split_transactions")
    def _check_barneto_use_customer_deposit(self):
        for method in self.filtered("barneto_use_customer_deposit"):
            if method.type != "pay_later" or not method.split_transactions:
                raise ValidationError(
                    _(
                        "A payment method that uses customer deposits must be a "
                        "customer account method that identifies the customer."
                    )
                )

    @api.model
    def _load_pos_data_fields(self, config_id):
        fields_list = super()._load_pos_data_fields(config_id)
        if fields_list:
            fields_list.append("barneto_use_customer_deposit")
        return fields_list
