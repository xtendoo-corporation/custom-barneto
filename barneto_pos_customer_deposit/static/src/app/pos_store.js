import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { makeAwaitable } from "@point_of_sale/app/store/make_awaitable_dialog";
import { NumberPopup } from "@point_of_sale/app/utils/input_popups/number_popup";
import { SelectionPopup } from "@point_of_sale/app/utils/input_popups/selection_popup";
import { PartnerList } from "@point_of_sale/app/screens/partner_list/partner_list";
import { PosStore } from "@point_of_sale/app/store/pos_store";

patch(PosStore.prototype, {
    _parseBarnetoAmount(value) {
        if (typeof value === "number") {
            return value;
        }
        return this.env.utils.parseValidFloat(String(value || ""));
    },

    async barnetoGetCustomerDepositBalance(partner) {
        return await this.data.call("pos.order", "barneto_get_customer_deposit_balance", [
            partner.id,
        ]);
    },

    /**
     * "Entrega a cuenta": collect money from a customer without a sale ticket.
     * The amount is counted in the session under the chosen payment method and
     * is left in favour of the customer.
     */
    async barnetoRegisterCustomerDeposit() {
        if (this.barnetoDepositLock) {
            return;
        }
        this.barnetoDepositLock = true;
        try {
            await this._barnetoRegisterCustomerDeposit();
        } catch (error) {
            this.notification.add(
                error?.data?.message ||
                    error?.message ||
                    _t("Unable to register the customer deposit."),
                { type: "danger" }
            );
        } finally {
            this.barnetoDepositLock = false;
        }
    },

    async _barnetoRegisterCustomerDeposit() {
        // Use the customer of the current ticket, or ask for one without
        // changing the ticket.
        let partner = this.get_order()?.get_partner();
        if (!partner) {
            partner = await makeAwaitable(this.dialog, PartnerList, { partner: null });
        }
        if (!partner) {
            return;
        }

        const balance = await this.barnetoGetCustomerDepositBalance(partner);

        const paymentMethods = this.config.payment_method_ids.filter((method) =>
            ["cash", "bank"].includes(method.type)
        );
        if (!paymentMethods.length) {
            this.notification.add(_t("Select a cash or bank payment method."), {
                type: "warning",
            });
            return;
        }
        const paymentMethod =
            paymentMethods.length === 1
                ? paymentMethods[0]
                : await makeAwaitable(this.dialog, SelectionPopup, {
                      title: _t("Deposit of %s: payment method", partner.name),
                      list: paymentMethods.map((method) => ({
                          id: method.id,
                          label: method.name,
                          item: method,
                      })),
                  });
        if (!paymentMethod) {
            return;
        }

        const value = await makeAwaitable(this.dialog, NumberPopup, {
            title: _t("Deposit of %s (%s)", partner.name, paymentMethod.name),
            subtitle: _t(
                "Current balance in favour: %s",
                this.env.utils.formatCurrency(balance || 0)
            ),
            confirmButtonLabel: _t("Register deposit"),
            isValid: (buffer) => this._parseBarnetoAmount(buffer) > 0,
        });
        const amount = this._parseBarnetoAmount(value);
        if (!(amount > 0)) {
            return;
        }

        const result = await this.data.call("pos.order", "barneto_register_customer_deposit", [
            this.session.id,
            partner.id,
            paymentMethod.id,
            amount,
        ]);
        this.notification.add(
            _t(
                "Deposit of %s registered for %s. Balance in favour: %s",
                this.env.utils.formatCurrency(amount),
                partner.name,
                this.env.utils.formatCurrency(result?.balance || 0)
            ),
            { type: "success" }
        );
    },
});
