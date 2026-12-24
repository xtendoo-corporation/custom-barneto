import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";

patch(PaymentScreen.prototype, {
    _isBarnetoDepositMethod(paymentMethod) {
        return Boolean(paymentMethod?.barneto_use_customer_deposit);
    },

    _getBarnetoDepositLines() {
        return this.paymentLines.filter((line) =>
            this._isBarnetoDepositMethod(line.payment_method_id)
        );
    },

    _getBarnetoOtherPayLaterLines() {
        return this.paymentLines.filter(
            (line) =>
                line.payment_method_id.type === "pay_later" &&
                !this._isBarnetoDepositMethod(line.payment_method_id)
        );
    },

    async _getBarnetoDepositBalance(partner) {
        return await this.pos.data.call(
            "pos.order",
            "barneto_get_customer_deposit_balance",
            [partner.id]
        );
    },

    async addNewPaymentLine(paymentMethod) {
        if (paymentMethod.type === "pay_later" && !this._isBarnetoDepositMethod(paymentMethod)) {
            if (this._getBarnetoDepositLines().length) {
                this.notification.add(
                    _t(
                        "This ticket already uses the balance in favour. Do not combine it with another customer account method."
                    ),
                    { type: "warning" }
                );
                return false;
            }
            return super.addNewPaymentLine(...arguments);
        }
        if (!this._isBarnetoDepositMethod(paymentMethod)) {
            return super.addNewPaymentLine(...arguments);
        }

        const partner = this.currentOrder.get_partner();
        if (!partner) {
            this.notification.add(_t("Select the customer to use the balance in favour."), {
                type: "warning",
            });
            return false;
        }
        if (this._getBarnetoDepositLines().length) {
            this.notification.add(_t("The balance in favour is already applied."), {
                type: "warning",
            });
            return false;
        }
        if (this._getBarnetoOtherPayLaterLines().length) {
            this.notification.add(
                _t(
                    "Remove the other customer account payment before using the balance in favour."
                ),
                { type: "warning" }
            );
            return false;
        }

        let balance = 0;
        try {
            balance = await this._getBarnetoDepositBalance(partner);
        } catch {
            this.notification.add(
                _t("The balance in favour cannot be checked without connection."),
                { type: "danger" }
            );
            return false;
        }
        if (!(balance > 0)) {
            this.notification.add(_t("%s has no balance in favour.", partner.name), {
                type: "warning",
            });
            return false;
        }

        // The ticket is always invoiced: the invoice is paid with the deposits.
        // The standard method is not called because it warns that customer
        // account payments are not followed up, which is not the case here.
        this.currentOrder.set_to_invoice(true);
        const result = this.currentOrder.add_paymentline(paymentMethod);
        if (result) {
            this.numberBuffer.reset();
            const line = this.paymentLines.at(-1);
            if (
                line &&
                this._isBarnetoDepositMethod(line.payment_method_id) &&
                line.get_amount() > balance
            ) {
                line.set_amount(balance);
            }
            this.notification.add(
                _t(
                    "Balance in favour of %s: %s",
                    partner.name,
                    this.env.utils.formatCurrency(balance)
                ),
                { type: "info" }
            );
        }
        return Boolean(result);
    },

    async validateOrder(isForceValidate) {
        const depositLines = this._getBarnetoDepositLines();
        if (depositLines.length) {
            const partner = this.currentOrder.get_partner();
            if (!partner) {
                this.dialog.add(AlertDialog, {
                    title: _t("Customer required"),
                    body: _t("Select the customer to use the balance in favour."),
                });
                return;
            }
            if (this._getBarnetoOtherPayLaterLines().length) {
                this.dialog.add(AlertDialog, {
                    title: _t("Balance in favour"),
                    body: _t(
                        "Do not combine the balance in favour with another customer account method."
                    ),
                });
                return;
            }
            let balance = 0;
            try {
                balance = await this._getBarnetoDepositBalance(partner);
            } catch {
                this.dialog.add(AlertDialog, {
                    title: _t("Balance in favour"),
                    body: _t("The balance in favour cannot be checked without connection."),
                });
                return;
            }
            const used = depositLines.reduce((total, line) => total + line.get_amount(), 0);
            if (this.env.utils.roundCurrency(used - balance) > 0) {
                this.dialog.add(AlertDialog, {
                    title: _t("Balance in favour"),
                    body: _t(
                        "%s only has %s in favour. Reduce the amount paid with the balance in favour.",
                        partner.name,
                        this.env.utils.formatCurrency(balance)
                    ),
                });
                return;
            }
            this.currentOrder.set_to_invoice(true);
        }
        return super.validateOrder(...arguments);
    },
});
