import { ClosePosPopup } from "@point_of_sale/app/navbar/closing_popup/closing_popup";

// The closing data returned by pos.session.get_closing_control_data() now
// includes the customer deposits of the session.
ClosePosPopup.props = [...ClosePosPopup.props, "barneto_deposits?"];
