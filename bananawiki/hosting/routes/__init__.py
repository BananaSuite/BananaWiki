"""Blueprints of the hosting portal. URLs are those of 1.4."""

from __future__ import annotations

from flask import Flask


def register(app: Flask) -> None:
    from . import (  # noqa: F401 - admin_connected, admin_flags and admin_links add views to admin
        account,
        admin,
        admin_connected,
        admin_flags,
        admin_links,
        api,
        auth,
        dashboard,
        oauth,
        public,
    )

    for module in (public, auth, account, dashboard, admin, api, oauth):
        app.register_blueprint(module.bp)
