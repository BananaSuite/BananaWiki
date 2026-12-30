"""What signing in through the hosting portal is called: "Sign in with SSO" on a wiki or an app.

SSO is the portal's sign-in service, OAuth 2.0 underneath. It is optional (the portal offers it while its
administrators leave platform sign-in on, and each wiki or app chooses to use it) and it has no accounts of
its own: it works with the hosting platform's accounts, passwords, two-step codes and database.

"SSO" is only the default. The portal's operator can choose another name (``HOSTING_SIGNIN_NAME``), and so can
the administrators of a wiki (**Admin → Site settings → Security**). A portal whose operator renamed it
(``HOSTING_SERVICE_NAME``) and chose no other name shows its own.
"""

from __future__ import annotations

NAME = "SSO"
LONG_NAME = "Single Sign-On"
MAX_LENGTH = 40
# What the portal is called out of the box (HOSTING_SERVICE_NAME; a wiki learns it as BW_PLATFORM_SERVICE_NAME).
PORTAL_NAME = "BananaWiki Hosting"


def signin_name(portal_name: str | None, chosen: str = "") -> str:
    """What sign-in through a portal called *portal_name* is called; *chosen* is the name somebody gave it."""
    if chosen:
        return chosen
    return NAME if not portal_name or portal_name == PORTAL_NAME else portal_name


def signin_long_name(portal_name: str | None, chosen: str = "") -> str:
    """What kind of thing the name stands for; empty when it is the portal's own, which needs no explanation."""
    return "" if signin_name(portal_name, chosen) == portal_name else LONG_NAME
