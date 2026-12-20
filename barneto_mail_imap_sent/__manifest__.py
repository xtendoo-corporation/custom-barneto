{
    "name": "Barneto Mail IMAP Sent Copy",
    "version": "18.0.1.0.0",
    "category": "Productivity/Discuss",
    "summary": "Store a copy of outgoing customer emails in the IMAP Sent folder",
    "author": "Xtendoo",
    "website": "https://www.xtendoo.es",
    "license": "LGPL-3",
    "depends": ["mail"],
    "data": [
        "security/ir.model.access.csv",
        "data/ir_cron.xml",
        "views/ir_mail_server_views.xml",
        "views/mail_imap_sent_queue_views.xml",
    ],
    "installable": True,
    "auto_install": False,
}
