"""E-PEEL: what signing in through the hosting portal is called.

E-PEEL (Electronic Pass for Entry, Enrolment and Login) is the portal's single sign-on (SSO) service: "Sign in
with E-PEEL" on a wiki or an app. Underneath it speaks OAuth 2.0. It is optional (the portal offers it while its
administrators leave platform sign-in on, and each wiki or app chooses to use it) and it has no accounts of
its own: it works with the hosting platform's accounts, passwords, two-step codes and database.

The name belongs to the sign-in flows only. The portal keeps its own name (``HOSTING_SERVICE_NAME``,
"BananaWiki Hosting" unless the operator changes it), and a portal whose operator renamed it shows that name in
its sign-in flows too, without the long name: E-PEEL is the default, not a brand forced on other operators.
"""

from __future__ import annotations

NAME = "E-PEEL"
# Never translated: its capitals spell the name.
LONG_NAME = "Electronic Pass for Entry, Enrolment and Login"
# What the portal is called out of the box (HOSTING_SERVICE_NAME; a wiki learns it as BW_PLATFORM_SERVICE_NAME).
PORTAL_NAME = "BananaWiki Hosting"


def signin_name(portal_name: str | None) -> str:
    """What sign-in through a portal called *portal_name* is called: E-PEEL, or a renamed portal's own name."""
    return NAME if not portal_name or portal_name == PORTAL_NAME else portal_name


def signin_long_name(portal_name: str | None) -> str:
    """The long name shown under "E-PEEL"; empty for a renamed portal, which shows only its own name."""
    return LONG_NAME if signin_name(portal_name) == NAME else ""
