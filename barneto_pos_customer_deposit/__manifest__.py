{
    "name": "Barneto POS Customer Deposit",
    "version": "18.0.1.0.0",
    "category": "Point of Sale",
    "summary": "Register customer deposits from the POS and use them later",
    "author": "Xtendoo Software SLU",
    "website": "https://www.xtendoo.es",
    "license": "LGPL-3",
    "depends": ["barneto_pos_invoice"],
    "data": [
        "data/pos_payment_method_data.xml",
        "views/pos_payment_method_views.xml",
        "views/pos_order_views.xml",
    ],
    "assets": {
        "point_of_sale._assets_pos": [
            "barneto_pos_customer_deposit/static/src/app/**/*",
        ],
    },
    "installable": True,
    "auto_install": False,
}
