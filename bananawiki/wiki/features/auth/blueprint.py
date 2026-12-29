"""The sign-in blueprint (always on). Endpoints are named ``auth.*``."""

from collections.abc import Callable

from flask import Blueprint

bp = Blueprint(
    "auth",
    __name__,
    template_folder="templates",
    static_folder="static",
    static_url_path="/static/auth",
)

# Gates every sign-in page must pass through (the pages resolve those states).
ALL_GATES = ("setup", "maintenance", "account_steps", "approval")
# Pages reachable while signing in: after setup, during maintenance (so
# administrators can get in), and while the account owes a step or approval.
SIGN_IN_GATES = ("maintenance", "account_steps", "approval")

# Where sign-in through the hosting portal happens, and where it did before the rename to SSO.
SSO_PATH = "/platform-sso"
LEGACY_SSO_PATH = "/platform-oauth"


def sso_route(path: str, *, methods: list[str]) -> Callable:
    """Serve a view at ``/platform-sso<path>`` and at ``/platform-oauth<path>``, its address before the rename
    (bookmarks and a portal on an earlier release still lead there). ``url_for`` gives the new one."""

    def decorate(view: Callable) -> Callable:
        for prefix in (SSO_PATH, LEGACY_SSO_PATH):
            bp.add_url_rule(f"{prefix}{path}", view_func=view, methods=methods)
        return view

    return decorate
