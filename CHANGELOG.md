# Changelog

## 1.9.9-rev3 — 2027-01-02

### Internal flags and names on accounts

* **Administrators can put one or more internal flags on an account** ("Internal", "Friends", "To check"…) and write down **who the person is** ("Luca, from the school"), for example to recognise the people they know where anyone can sign up. The name works with or without flags. Only administrators see them, and they change nothing an account can do.
* **On a wiki:** **Admin → Internal flags** lists the flags (name, description, colour) and **Admin → Users → an account** sets them or adds a new one, and the internal name. The user list shows both, finds people by their internal name and filters by flag, or by accounts with neither; administrators also see them on the member's profile.
* **On the hosting portal:** the same for hosting accounts, under **Admin → Accounts**. The portal's flags and each wiki's are separate and never copied.
* The account is never told: its profile, its data export, the APIs and the apps do not mention any of it, and the logs say that a name changed, never the name. Merging two accounts joins their flags. See [Internal flags](docs/features.md#internal-flags).
* Wiki schema 33, portal schema 24.

### Deleting one's own hosting account

* **The page now says what happens to the accounts in wikis and apps.** It lists them and says that they stay, which it did not mention before.
* **Optional: delete them too**, all of them or one by one. Nothing changes for whoever does not choose it. A wiki that does not let suspended members delete their account keeps a suspended one. See [Deleting an account](docs/hosting.md#deleting-an-account).

## 1.9.9-rev2 — 2027-01-01

### Connected accounts, managed from the portal

* **An account's page on the portal (Admin → Accounts → an account) shows its connected accounts**: at most one in each app (BananaChat, BananaGit, …) and each wiki, with its username there.
* **Administrators create the account from there.** For an app they choose the username (the same, another one, or a similar one when it is taken); for a hosted wiki they also enter the wiki's address and a role. The account is created without a password and connected, and opens with SSO. Nobody hands over a temporary password any more.
* **Disconnect asks what happens to the account**: keep it without an owner, or delete it too. **Delete** removes it directly. What cannot be done (the last administrator, a BananaGit user who owns repositories) is said before and after.
* **Deleting a hosting account** offers **Choose for each one** beside *Keep them* and *Delete them too*. A scheduled deletion remembers the choices.
* Apps need both sides' permission: the portal's (**Admin → Apps → an app → Accounts managed from the portal**) and the app's own, which is off by default. They fetch what to do with their own client credentials, so no app opens a new address. See [Connected accounts](docs/hosting.md#connected-accounts).
* Portal schema 22, wiki schema 31.

### Security

* **Accounts created from the portal stay without a password.** Their holders cannot set one; an administrator of the wiki or app who does makes it an ordinary account. Wiki administrators keep the right to one, for the recovery page.
* **An account without a password no longer stays open when it loses its hosting account.** Disconnecting it, or deleting the hosting account and keeping it, now also ends the sessions and API tokens it had in a wiki, until an administrator gives it a password or connects it again.
* **Fixed: two open redirects.** A link to the wiki's or the portal's "signed out after inactivity" page could send the person who opened it on to another site.
* A session that was last used while the server's clock was wrong is signed out after inactivity like any other, instead of staying open until that date.

### One command updates everything

* **`sudo bananasuite update`** updates every BananaSuite program installed on the server: the hosting portal, wikis, BananaChat, BananaGit and BananaVibe, in that order. `sudo bananasuite check` shows what it would do and `sudo bananasuite list` what is installed.
* Everything is checked before anything changes. Each program still runs its own updater, with its own backup, health check, rollback and signature rules. `--only`, `--skip`, `--keep-going` and `--json` are there when you need them. See [Every program at once](docs/operations.md#every-program-at-once).
* **Stopping an update puts the installed release back.** Ctrl+C, systemd's time limit and a shutdown used to differ: the last two could leave the wiki switched off until the next run. The new release no longer counts as failed when its update was only interrupted.

### Fixed

* **Scheduled Google Drive backups could stop for good** after the server's clock had been wrong, or when the record of the last one was unreadable. Notification emails, rate limits, and the waits before a restart or another confirmation email had the same flaw.
* The clean-up jobs for attachments, chat files, page images, profile pictures, Kanban files, site exports and plugin database copies failed when a file disappeared while they ran.
* Kanban: `due:today` and `due:tomorrow` follow the site's time zone instead of UTC.
* Search: equal results keep their order, so paging no longer repeats or skips one.
* Canvas export: a long word or address goes on in the next line instead of being cut off.
* `BW_API_RATE_LIMIT` and the other operator limits: a value that is not a number falls back to the default instead of breaking every page.
* A favicon name the file system cannot hold answers 404 instead of an error page.
* The storage quota messages and several guides pointed at documentation that had been removed; the steps to move the wiki storage to XFS are back in [operations](docs/operations.md).
* Screen readers and voice control find the account menu and the search forms by the words on screen.
* The portal's API writes down a token's last use once a minute instead of at every request.

## 1.9.8 — 2026-12-30

### Sign in with SSO

* The sign-in with hosting accounts is called **SSO** instead of E-PEEL. The button reads **Sign in with SSO**, with "With your BananaWiki Hosting account" underneath.
* The name can be changed. `HOSTING_SIGNIN_NAME` sets it for the portal and its wikis, and **Admin → Site settings → Security → Name of the sign-in with hosting accounts** for a single wiki (wiki schema 30). E-PEEL is still possible.

### OAuth is called OAuth again

* The addresses, variables and language keys that 1.9.7 renamed to SSO have their earlier names back: `/oauth/…` on the portal, `/platform-oauth/…` on wikis, `BW_PLATFORM_OAUTH_*`, `HOSTING_OAUTH_CLIENT_RATE` and `auth.oauth.*`.
* What was set up with the names of 1.9.7 keeps working. `/sso/…` and `/platform-sso/…` still answer, and the `…_SSO_…` variables are read when the others are not set.

### Security

* **Signing out of the suite leaves nothing open.** A sign-out of the portal, a wiki or an app now also ends the sessions a connected account started with a wiki's own password, and it reaches a wiki in use within seconds instead of up to a minute.
* **Fixed: "Remove access" did not sign out of apps.** Removing BananaChat's or BananaGit's access under **Your account → Connected wikis and apps** left the account signed in there. Wikis did sign out.
* Signing out one device in the portal's list also ends what it opened on wikis and apps.
* Disconnecting an account in a wiki or an app withdraws the consent on the portal, and a wiki ends the sessions the portal opened on other devices. `/oauth/unlink` now takes an app's credentials too.

### Self-hosting

* The portal has no version date of its own for the terms any more. It recorded 2026-07-22, a date that came with the release, for operators who had not set `HOSTING_TERMS_VERSION`. Without the setting only the date of the acceptance is recorded, and `HOSTING_TERMS_REQUIRED_VERSION` alone counts as the version.

## 1.9.7 — 2026-12-28

### Upgrading

* **Start from 1.8.0** (or 1.7.6, which has the same schemas). This release upgrades wikis and portals running 1.8.0 or later. Wiki databases move from schema 19 to 29 and the hosting portal's from 11 to 21; 1.8.0 cannot open them afterwards, so back up first if you may want to go back. Read [UPGRADING.md](UPGRADING.md) first.
* New databases start from one schema file (`migrations/schema.sql`) instead of replaying every migration since 1.4.
* An update checks the databases before it stops anything (`banana preflight`): a server older than 1.8.0 is told to run 1.8.0 first, and on a hosting platform the wikis that stayed stopped while it ran 1.8.0 are named. Hosted wikis' databases are read from their file header, never opened.
* `sudo bananawiki update --release vX.Y.Z` deploys one named release instead of the newest, never an older one than runs now. A server older than 1.8.0 runs 1.8.0 this way (see [UPGRADING.md](UPGRADING.md#starting-from-a-release-before-180)).

### Removed

* **Badges** and the **contributor leaderboard**, with their tables. The built-in guide loses its Badges page.
* **BM mode**, the simpler interface, for the whole wiki and for single accounts, and the hosting portal's **easy mode** for new wikis. Everyone gets the same screens; on canvases the resize knob and the connect arrow are now there for everyone.
* The mascot plugin is now called **Easter eggs**. The sunglasses, the key-sequence eggs and the banana on "page not found" stay; the administrators' bulk actions on everyone's sunglasses are gone.
* Settings retired in earlier releases, and the tables of 1.4 plugins that were never carried over (step 29). `PUT /api/v1/settings` answers 400 for their names, which it now reports as unknown.
* Addresses kept from 1.4 (`/global-settings`, `/lockdown`, `/admin/tts-status` and the old appearance and favicon routes), importing a 1.4 JSON dump in **Site migration**, and `bananawiki prune-retired`.

### Simpler setup

* `bananawiki serve` prints the setup token when the wiki has no owner yet, so a first start needs no second command.
* The first owner may be called `admin`.
* **Set up this wiki** asks for the name, the language, the theme and the features. The user guide is one box, written in the wiki's language; accounts are created afterwards under **Admin → Users**.
* The read-aloud bar shows its speed choice only once there is audio, and does not show at all on a page without audio while nothing could make it (Piper not installed, no GPU server); **Admin → Read aloud** says why.
* `bananawiki serve` runs the read-aloud queue in the same process, so a wiki started that way with Piper installed (`pip install -e '.[tts]'`) reads pages aloud.
* The portal's "page not found" keeps the navigation of the account signed in.

### Confirming an email address is optional

* On the hosting portal nobody has to confirm an email address any more. **Account → Details** says whether the address is confirmed and has **Send confirmation link**: open the link now, later, or let it expire and ask for another one. The account works the same meanwhile.
* **Fixed: with "Require email verification" off, members had no way to confirm their address**, so password reset links could never reach them.
* The upgrade switches **Settings → Email → Require email verification** off once (portal schema 21). An administrator can switch it on again.

### OAuth is now called SSO

* The portal's sign-in for wikis and apps is called **single sign-on (SSO)** everywhere: in the portal and wiki settings (English, Italian, German), the documentation, the addresses, the environment variables and the code. E-PEEL stays the name on the button.
* The portal's endpoints move from `/oauth/…` to `/sso/…` and a wiki's sign-in pages from `/platform-oauth/…` to `/platform-sso/…`. The former addresses keep answering, with the same checks and limits, so BananaChat, BananaGit and other apps set up before keep working. The server metadata names the new ones.
* `BW_PLATFORM_SSO_*` and `HOSTING_SSO_CLIENT_RATE` replace `BW_PLATFORM_OAUTH_*` and `HOSTING_OAUTH_CLIENT_RATE`, which are still read when the new ones are not set. Uploaded language files keep their texts under the former keys.
* No database change: tables, columns and moderation-log entries keep their names, as does the standard metadata address `/.well-known/oauth-authorization-server`.

### Security

* **The portal requires PKCE (S256) from wikis too**, as it already did from other apps. Every wiki release since 1.6.0 sends it. A sign-in request without it is refused.
* `/sso/userinfo` no longer says whether an account administers the hosting platform (`is_admin`). No wiki or app used it.

### E-PEEL

* Signing in to a wiki or an app through the hosting portal now has a name: **E-PEEL**, short for Electronic Pass for Entry, Enrolment and Login. It is the authentication service behind the portal's OAuth 2.0 sign-in. It is optional, and it has no accounts of its own: it works with the hosting platform's accounts, passwords, two-step codes and database.
* The name appears only in that flow. A wiki's button reads **Sign in with E-PEEL**, with the long name underneath. The portal's sign-in, sign-up and permission pages show **E-PEEL** and the long name above their heading when a wiki or an app sent the person there, with a line saying whose account it uses. Messages about such sign-ins say E-PEEL (**Confirm with E-PEEL**, "Sign-in with E-PEEL was cancelled."), and **Settings → Security → Sign-in methods** lists it under that name.
* The portal keeps its name, BananaWiki Hosting (`HOSTING_SERVICE_NAME`), and so do its accounts ("your BananaWiki Hosting account"). A portal with a name of its own shows that name in the flow, as before, and no "E-PEEL".
* The portal's **Admin → Settings → Wiki sign-in with platform accounts** and a wiki's **Admin → Site settings → Security** say what E-PEEL is and whose accounts it uses.

### No passwords on a wiki that takes hosting accounts only

* **Fixed: a member could set a password on a wiki that only takes E-PEEL sign-ins.** In that mode members now have no password of their own: **Settings → Security** shows no password form, and an administrator or the API cannot give them one.
* **Passwords are removed** from members connected to the portal: when an administrator switches the wiki to hosting accounts only, and otherwise at the member's next sign-in. An account that is not connected yet keeps its password until it connects (connecting asks for it once). Administrators keep theirs: `/login/recovery` is their way in when the portal cannot be reached. API tokens and remembered devices keep working.
* **When the wiki takes passwords again**, those members are asked to set one at their next sign-in. With both ways open, signing in with E-PEEL opens **Settings → Security** with a note, once. With wiki accounts only, the sign-in page shows **No password yet? Set one with E-PEEL**: the person proves at the portal that the account is theirs and chooses a password. Before, such members were locked out until an administrator gave them a password.
* **Changeable**: **Admin → Site settings → Security → No passwords while only hosting accounts sign in**, on by default. Off keeps passwords and lets members set one, as before.

### One interface for the suite

* BananaWiki, BananaWiki Hosting and BananaChat share one design: a slim 40px top bar, 28px menu rows with the current one marked by a short yellow tick, monospace labels for groups, table headings, counts and keys, 3px corners on controls and 5px on panels, square initials for avatars.
* **The apps move to the top bar**, after **Pages** and before **Administration**, as BananaChat's sections do; the current one is underlined. Phones and windows too narrow for them keep them in the menu button's drawer.
* **The account menu** starts with the account itself (a link to the profile); Appearance stays a tab of Settings and Administration a section of the top bar, so neither is listed twice.
* **Page actions** is one flat list in groups: Export (PDF, Markdown) is a group of it instead of a menu inside the menu, and History is listed only when the line under the title, which links it, is missing.
* Fewer duplicates: no "Back to the wiki" in the administration menu (the top bar leads back), no "New category" in the sidebar (on **All pages**, next to the tree), no **Groups** button on Messages, no **Settings** button on one's own profile, no **View profile** on Settings.
* The sign-in page matches BananaChat's: full-width buttons, "or" between the password form and E-PEEL, "No account yet?" under the card.
* **One message at a time on the sign-in pages** of the wikis, the portal and BananaChat, at the top of the card and in the same words: what just happened ("Incorrect username or password.", "You are signed out.", a sign-out after inactivity), else why the page asks ("Sign in to continue."), never both. The portal now says so after signing out too.
* `/` focuses the page search, as it focuses the chat search in BananaChat.

### Keep me signed in, one sign-out for the suite

* **Keep me signed in** on the portal's sign-in page (30 days; without it the session ends with the browser and after 7 days). The token response and userinfo carry it as `keep_signed_in`, and wikis and apps signed in through the portal follow it: the wiki's own "Stay signed in" box is the same choice. Portal schema 18 adds `keep_signed_in` to sessions, codes and tokens (1 for those that exist).
* **Signing out after inactivity** (shared and public computers): a session without the box ends after 10 minutes nobody uses it, on the portal (`HOSTING_IDLE_MINUTES`) and the wikis (`BW_IDLE_MINUTES`), as on BananaChat and BananaGit; 0 switches it off. Opening pages, typing, clicking and scrolling count, requests pages make by themselves do not, and the open page then shows the sign-in page ("You were signed out after 10 minutes without activity"). The sign-in pages say so under the box.
* **One sign-out**: signing out of the portal, of a wiki or of an app signs the account out of all of them. Wikis and apps ask the portal with `POST /oauth/signout` (client credentials, `account_id`); the portal ends the account's portal sessions, drops its tokens and queues a sign-out for every wiki and app it used. Apps (BananaChat, BananaGit, …) now fetch their own sign-outs from `GET /oauth/signouts` with their credentials, as wikis do (portal schema 18: `hosting_oauth_app_signouts`).

### Deleting an account and its accounts in the wikis and apps

* **Delete** on a portal account asks only what concerns that account: the wikis it owns, when it owns any, and its accounts in the wikis and apps, when it has any, listed by name. An account with neither gets a plain confirmation instead of choices about wikis it does not have.
* **Keep them, unlinked** (the default) or **Delete them too**. Kept accounts lose their link within a minute and stay as ordinary accounts. Deleted ones go within a minute, except a wiki's or an app's last administrator and a BananaGit user who owns repositories, packages or belongs to an organization, which stay, unlinked. The sign-out event says which (`deleted` or the new `deleted_everywhere`); older wikis and apps only end the sessions. A scheduled deletion remembers the choice (portal schema 19), the bulk action has a box for it and `bananawiki hosting-admin account delete --linked delete` does it from the server. See [Deleting an account](docs/hosting.md#deleting-an-account).
* **Edits by a deleted account stay, credited to a deleted account**: a page's "Last edited by", its history and the administration dashboard show *Deleted account* instead of making them look like the wiki's own automatic edits (wiki schema 27). This holds for every deletion of a wiki account, not only those from the portal.

### Sign-in with E-PEEL (BananaSuite sign-in round 3)

* **Fresh sign-in on request** (portal): `/oauth/authorize` takes `prompt=login` and `max_age`; the token response and userinfo carry `auth_time` and `amr` (also listed in the OAuth metadata).
* **Confirm with E-PEEL** (wiki): every form that asks for the password before a change offers a fresh portal sign-in instead to connected accounts; it stands for the password for ten minutes. Accounts made through the portal have no password of their own (`users.password_set`) and see only this option until they set one.
* **Sign-in methods** (wiki): one section under **Settings → Security** for E-PEEL (connect, disconnect), the password (set or change), two-step codes and the email address. The first sign-in page keeps what was typed (its layout: see below).
* A sign-in through E-PEEL no longer asks for the wiki's two-step code; password sign-ins still do.
* **Acting as an account** (portal): needs the administrator's password or two-step code, ends by itself after `admin_act_minutes` (30), can email the account (`admin_act_notify`), never targets administrators, and is in the moderation log from start to end. With `admin_app_signin` (off) acting administrators also sign in to wikis and apps as the account (`act`, `act_expires_at`); wikis show a banner, end the session with the acting, name the administrator in the audit log and refuse changes to the password, two-step codes, email, sign-in methods, API keys and deleting the account (**Allow hosting administrators to sign in as users**, on, lets a wiki refuse).
* **Sign-up from a wiki or an app**: `/oauth/authorize` takes `prompt=create` and opens the portal's sign-up form (all its rules), naming the wiki or app, then continues; pages for confirming the address or waiting for approval link back to it. The OAuth metadata lists `create` while sign-up is not closed and says `signup` (`open`, `invite`, `closed`). A wiki that takes hosting accounts only starts it at `/platform-oauth/login?create=1` and creates the wiki account at once on the way back, under the wiki's sign-up policy (no page links to it: see below). The portal sign-in page hides its sign-up link while sign-up is closed.
* **Account lookup** (portal API): scope `accounts:lookup` for administrators' tokens, `GET/POST /api/v1/admin/accounts/lookup`.
* **Account links** (portal): **Admin → a wiki → Account links** lists the wiki's accounts and links them to hosting accounts, one at a time or in bulk (same user name, verified address, both, or a list), always after a preview that the link checks again; unlinking, an optional email to the people linked, and a switch to hosting-only sign-in refused while an administrator is unlinked. New tenant tasks `list_links`, `link_users`, `unlink_user`.
* Wiki schema 25, portal schema 15.

### Simpler first sign-in, acting without a reason

* **First sign-in with E-PEEL** (wiki): one page. The form that creates the account comes first (name suggested, invite code asked unless the wiki has open sign-up); the button **I already have an account here** opens the form that connects an existing account. It is open from the start when an unconnected account has the hosting account's name.
* The sign-in page of a wiki that offers E-PEEL has no "No account yet? Create an account": the first sign-in creates the account. Wikis with their own accounts only keep the link. `/platform-oauth/login?create=1` still works; the wiki no longer asks the portal whether it takes new accounts.
* **Acting as an account** (portal) no longer asks for a reason; the administrator's password or two-step code is still needed and every start and end stays in the moderation log.
* Acting administrators can sign in to the account's wikis and apps: `admin_app_signin` is on (portal schema 17 switches it on; it started off, which answered 403 to every such sign-in). It can be switched off under **Settings → Acting as an account**.

### Hosting portal fixes

* An account deleted on the portal, by its owner or by an administrator, is removed at once. Before, its emptied row stayed in the account list as `~deleted-<id>` until the next maintenance pass, up to five minutes later. The row is still kept while one of the account's terminated wikis has data in its grace period, so that wiki keeps an owner.
* `MAX_INSTANCES_PER_ACCOUNT=0` means no limit per account (it refused every customer's wiki); creating stays bounded to 20 wikis a day per account, and accounts on probation keep `HOSTING_NEW_ACCOUNT_MAX_INSTANCES`. The dashboard says "No limit".
* The address at sign-up has one default, not asked (`off`), which is what a new portal stores; the code's fallback said `optional`.
* The wiki-creation form (and the other "at least 20 characters" fields: sign-up reason, feature and domain requests) counts the text without the spaces at its ends before sending, as the server does; the browser's own `minlength` counted them.
* Wiki: **Admin → Site settings → Security** shows the sign-in recovery address again (it looked for a tab that no longer exists).

### Permissions

* One authority for who may do what: the permissions (base roles, custom roles, individual permissions). Pages, Kanban boards and canvases share the verbs view, create, edit own, delete own, share own, edit all and delete all (`bananawiki/wiki/permissions.py`, `docs/permissions.md`).
* Members may create pages and edit and delete their own (`pages.created_by`), keep drafts and upload files, and create, edit, delete and share their own boards and canvases. Editors also edit every page, board and canvas they can open. Category read and write limits apply to members too; unrestricted writing means writing wherever one may read.
* The defaults of the User and Editor roles can be changed per wiki under **Admin → Roles** (`base_role_permissions` keeps the differences).
* Boards and canvases have one sharing model (`bananawiki/wiki/sharing.py`, one set of controls `macros/sharing.html`): visibility *Only people it is shared with*, *All members* or *Everyone* (visitors too while the wiki is public), and shares with a person or a role at *Can view* or *Can edit*. New ones are private. Canvas "none" refusals are gone.
* Retired, translated by schema 23: the Kanban and canvas access, write-access, open-access and visitor settings, the canvas settings page and the Kanban settings dialog, the page builder's access setting (now `page.use_builder`), the chat switches (now the chat permissions with the new `chat.start_dm`), the REST API's second on/off switch, and **Editor access** (merged into **Permissions**).
* API: `visibility` is `private`, `members` or `public`, share levels `view`/`edit`; boards and canvases carry `can_delete`.
* A person's own permissions are changes to what their role gives (`user_permissions.granted`), so the rest keeps following the role's defaults or their custom role, which can now be combined with them; their own category list adds to a custom role's limits. Saving the **Permissions** page no longer freezes a copy of the role. Schema 26 keeps every existing account's access exactly as it was.
* **Asking for edit access** (off by default, **Admin → People → Access requests**): members who can read a page but not edit it ask to edit in its category, or other people's pages; administrators approve or decline from the attention list, the person is told, everything is audited. `GET /api/v1/access-requests`, `POST /api/v1/access-requests/<id>/approve` and `/decline`.
* Refusals say why: "You can read this page but not edit it." with the reason, on the editor and on new pages, and boards and canvases one may only view name who can share them. An account's admin page shows **What <name> can do**.

### Fewer settings

* The wiki's settings pages have about half the controls (328 to 153 on the rendered pages, permission forms aside). Settings few administrators changed have one value for every wiki (`settings.FIXED`), some with an operator override (`BW_TTS_LANGUAGES`, `BW_AUDIT_RETENTION_DAYS`, `BW_API_RATE_LIMIT`, `BW_API_ADMIN_RATE_LIMIT`, `BW_API_MAX_TOKENS_PER_USER`, `BW_API_WEBHOOK_MAX_FAILURES`); the ones folded into another are translated by schema 24. See UPGRADING.md for the list.
* Read aloud reads pages in the wiki's languages; chat cleanup is four numbers of days; Site settings have four tabs; the admin menu groups pages as People and permissions, Content, Features, Appearance and System.
* Invite codes keep their role under open sign-up.
* Hosting portal: a saved read-aloud GPU address is the GPU switch (schema 16 empties an address whose switch was off).
* Hosting portal: a wiki's storage limit and largest file are each one choice (platform default, no limit, custom); a refused easter-egg list comes back as typed; an account whose creation date cannot be read is no longer on probation for ever, and new accounts keep a share of at least one wiki on a very small platform.

### Easter eggs

* The customisable easter eggs of BananaWiki 1.4 are back, in the format the whole BananaSuite shares (`banana-eggs/v1`, `bananawiki/core/eggs.py` and `core/static/eggs/`). Administrators design up to ten key-sequence eggs under **Admin → Appearance**: the keys (recorded by pressing them), the emoji or the mascot that falls, how many, how fast, and what happens afterwards (the easter egg page, a message, or nothing), with a preview.
* The Konami code is now the default egg, and the mascot's **Konami code** switch became **Key sequences**, the switch for every egg. Everyone can find eggs, signed in or not; keys typed in a field, held down or pressed with Ctrl/Alt/Cmd never count, and reduced motion shows one still item instead of a shower.
* Finds of signed-in members are kept (`POST /easter-eggs/<id>/found`, 10 a minute per account) and listed on `/easter-egg`, the address 1.4 used. They are in the personal data export, and administrators can remove an account's finds under **Admin → Users**. Visitors' finds stay in their browser.
* A wiki that came from 1.4 gets its eggs back (the list, or the older single-egg settings) as `legacy-1`, `legacy-2`, … and every account that had found the egg keeps a find.
* The hosting portal has the same eggs under **Settings → Easter eggs**, with its own easter egg page that also lists what a visitor found in this browser.

### Hosting portal: Go to

* The portal's top bar has a **Go to** menu listing the platform's main wikis that are online, and BananaChat and BananaGit once an administrator gives their https addresses under **Settings → Other apps**. The BananaGit entry says that signing in works only for accounts an administrator gave access. The menu works without scripts and with the keyboard (Escape closes it), and is hidden when it would be empty.
* The menu sits in the blue header, just before "Signed in as" (at the same place when signed out), and its list opens under the header, right-aligned to the button, with an opaque background in both themes (it was transparent).

### One Save per page

* Every page that edits settings, a profile or a configuration has one Save, at the top right of its header, which stays in view while the page scrolls (also on phones). The Saves at the bottom of pages, per section and per row are gone from the pages, not hidden: the stylesheet rule that hid a second Save (`.form-save`) and the sticky Save bar at the bottom of editors (`.form-actions--sticky`) are removed. Actions keep their own buttons and are named for what they do.
* Wiki: **Admin → Appearance** saves the colours, the easter egg switches and the key-sequence eggs with one Save (the switches no longer apply on click; a refused egg list stores nothing and keeps what was typed). Features adding settings there use the new `admin.appearance.save` interceptor. **Admin → Profile fields** saves every field's label and type at once, and an account's profile page its tags with the profile. A canvas's settings save its visibility with its title. The page editor and the proposal editor keep Save and Cancel in their sticky header only. On Admin → Users → one account, the role and username buttons are now **Change role** and **Change username**, and BM mode's switch there applies on change; the quota on a proposal under review is set with **Set quota**.
* Hosting portal: an instance's sign-in mode, storage limit and upload policy are one form (**Sign-in and limits**), saved together and restarting the wiki once; an empty storage limit there means the platform's default. Each banner is edited on its own page, and a wiki's collaborators are saved together. **Set expiry** and **Take snapshot** are no longer labelled Save.

### Fewer, clearer settings

* Hosting portal: **Settings → Sign-ups** asks who may sign up (*Open*, *Invite code*, *Closed*) and, separately, whether new accounts wait for administrator approval, which works with either of the first two. The old mode *Administrator approval* is gone; platforms that used it get *Open* with approval on (schema 14). Asking for the intended use and deleting denied accounts sit under the approval box, as they apply only with it. `hosting-admin settings signup-mode` gains `--approval on|off`.
* Hosting portal: **Settings → Wiki features** has one choice per feature (public wikis, page builder) instead of "only administrators" plus "approve automatically". Each mode of the administrators' notifications shows the one number it uses, and the GPU timeout, the verification email interval and the flagged-address rule are under **Advanced**. Apps and their per-account limit sit under platform sign-in, which they need.
* Wiki: the site icon has no separate on/off switch any more (schema 22); the selected icon is used. The tour settings have their own tab under **Admin → Site settings**, and rarely needed fields (approval time limits, daily upload quotas) are under **Advanced**. Options that apply only with another one show only while it is on: chat cleanup periods, file limits and "may start conversations"; Kanban and canvas roles (hidden under open access); BM mode self-service (hidden while the whole wiki is in BM mode). Read-aloud voice quality set by `BW_TTS_PERFORMANCE_MODE` is shown instead of offered.

### Plainer look

* Hosting portal: the portal has the wiki's look, as BananaChat does: the wiki's default colours in both themes, system fonts, 32px buttons and fields, 6px corners and flat surfaces. The top bar and the navigation strip span the window and the page sits in a centred column. Cards have a plain title over a rule in place of the blue title bars, tables are ruled without alternating rows, the side menus are plain lists, and collapsible sections show a chevron. The page a stopped wiki shows at its own address follows. No template structure or class name changed (`hosting.css`, `wiki_status.html`).
* On a page with a Save in its header, that Save is the only primary (yellow) button: Approve, Restore, Start, Download, Add, Create, Back up now and the like are ordinary buttons there. `tests/save_controls.py` checks it on every settings page of the wiki and the portal.

### Sign-in

* Wikis with sign-in through the hosting portal choose how members sign in: with wiki accounts only, with hosting accounts only, or with both (the default, as before). The choice is under **Admin → Site settings → Sign-in**.
* With hosting accounts only, the sign-in page shows only the hosting portal's button. Passwords are refused at `/login`, `/admin/sign-in` and the "signed in somewhere else" page, and `/signup` leads to the portal, keeping the invite code of the link. New members get their account the first time they sign in, under the wiki's sign-up rules, and existing members connect their account once with its password and two-step code. API tokens are not affected.
* An administrator can only switch to hosting accounts only after linking their own account to a hosting account.
* With hosting accounts only, administrators can still sign in with their wiki password (and two-step code) at `/login/recovery`. The page is not linked from the sign-in page, allows 10 attempts per hour from one network, and records every attempt in the audit log, even while the audit log is switched off. Other accounts get the same answer as for a wrong password.
* Hosting providers can set the mode with `BW_PLATFORM_SIGNIN_MODE` (`local`, `both` or `platform`). It then wins over the wiki's setting, which is shown as set by the hosting provider.
* `bananawiki signin-mode [local|both|platform]` shows or sets the mode from the server, for example to let everyone use passwords again after a lock-out.
* Account merges: a locked source account now loses its hosting-portal link too, and the portal is asked to drop it. Its hosting account can then connect another account on its next sign-in, instead of only ever reaching the locked account. The link still never moves to the target.

### Hosting platform

* Any hosting account can register an app (BananaChat, BananaGit, your own) that signs people in with their hosting account: **Your account → Developer apps**. New apps wait for an administrator (**Admin → Apps**); until then only their owner and administrators can use them. The OAuth provider gets PKCE-only apps, an `email` scope (verified addresses only), server metadata at `/.well-known/oauth-authorization-server` and a `bananawiki hosting-admin app` command group. Apps never see whether an account is an administrator and cannot use the wiki endpoints.
* **Your account → Wiki sign-ins** is now **Connected wikis and apps**: it also lists the apps you allowed, what each one receives, and takes their access away.
* A portal administrator can decide how members sign in to a wiki (wiki accounts, hosting accounts or both), over the wiki's own setting: **Admin → Wikis → the wiki**, or `hosting-admin instance signin-mode`. Hosting accounts only is refused until somebody has linked their account on that wiki.
* Signing in to a wiki or an app through the portal now always takes a click on the portal, like other "sign in with" buttons: after the first consent, a short **Continue as *name*** page replaces the silent redirect (also on the owner's own wikis), so people see which account they are signing in with. **Use another account** signs out of the portal and comes back to the sign-in afterwards. The portal no longer issues sign-in codes without a click, so the limit of 20 such codes a minute is gone.
* Schema 12 adds the apps, the consent given to each, the scopes of a sign-in code and the sign-in mode of a wiki.

### Managed servers

* `updates enable --keep-backups` accepts 1 (it was 2 to 30): only the package of the last update is kept, which is what `rollback` restores. Meant for servers that are backed up elsewhere. Changing the count now prunes the packages beyond it at once instead of at the next update or backup. Releases before this one refuse a count of 1, so set it to 2 before a `rollback` to one of them.

### Consistency with BananaChat and BananaGit

* **"Sign in with E-PEEL"**: the sign-in button and the messages about portal sign-in call it E-PEEL, as BananaChat and BananaGit do, instead of "the hosting portal". A portal renamed with `HOSTING_SERVICE_NAME` passes its name to its wikis (`BW_PLATFORM_SERVICE_NAME`), and they use that name instead of E-PEEL; a wiki shows it after its next restart.
* `bananawiki signin-mode hosting` and `bananawiki hosting-admin instance signin-mode WIKI hosting` take `hosting`, the name BananaChat and BananaGit use, for hosting accounts only (stored as `platform`, which still works).
* **Copy** on every code block of a page, as on answers in BananaChat (on hover and keyboard focus; always on touch screens; not printed).
* "Listen to this page" is a small label again: the rule for headings in cards had made it 15px.
* The portal's top bar leaves the same 6px between the banana and the name as the wikis and BananaChat (they touched).
* The licence is named the same way everywhere: "AGPL-3.0" in the wikis' footer, as in BananaChat, and "Source code (AGPL-3.0)" on the portal.
* The documentation calls the sign-in box by its label, **Stay signed in**.

### Dependencies

* The locked dependencies with published advisories move to fixed releases: filelock 4.2.1 to 4.6.2 (30 advisories, fixed by 4.3.0), dnspython 2.9.0 to 2.9.2 and opentelemetry-api 1.45.1 to 1.45.3. `pip-audit` reports nothing for the three lock files again. The minimum versions follow: filelock 4.3.0, dnspython 2.9.2.

### Checks

* New `scripts/check_browser.py` and a CI job: a temporary wiki and portal opened in Chromium on a desktop and a phone, every section of their menus, failing on JavaScript errors, Content-Security-Policy violations, server errors, pages wider than a phone, enlarged labels, code blocks without a working Copy button, a theme switch that does not switch and a banana touching the name. See [CONTRIBUTING](CONTRIBUTING.md#browser-check).
* `.env.example` lists `BW_IDLE_MINUTES` and `HOSTING_IDLE_MINUTES` (the test that compares it with the configuration reference failed), the two templates no page used any more (editor access, canvas settings) are removed (the test for texts named by templates failed on them), and the import order ruff asked for is fixed. Five tests follow this release's own changes: the 1.4 upgrade test boots with `BW_IDLE_MINUTES=0` (its old session would be signed out for inactivity, as UPGRADING.md says), the custom domain and canvas tests look for the current wording, and the OW1-1 security tests check what remains to protect now that an E-PEEL sign-in skips the wiki's two-step code: the old owner's platform session ends at the next sign-outs run after a change of owner. Lint and the test suite pass.

## 1.8.0 — 2026-11-09

### Upgrading

* There are no database changes, so 1.7.6 can still open the wiki and portal databases. Some pages have moved and some labels have changed, as described in UPGRADING.md of 1.8.0.

### Interface

* The interface has a quieter style. Yellow is now only used for primary buttons, the current menu item and links in page text. Avatars and badges are neutral, and page titles are smaller.
* The top bar only has the theme switch and the account menu. Settings, **Appearance** (previously *Customise*) and Sign out are now in the account menu.
* Settings are split into tabs: Account, Security, Notifications, Appearance, Profile and Privacy. The new URLs are `/settings/security`, `/settings/notifications` and `/settings/privacy`, and `/settings/sessions` redirects to Security.
* Every admin page has a sidebar menu grouped into People, Wiki, Content and System. The overview page, the breadcrumb and the *Jump to* list are gone, and `/admin` now opens the dashboard.
* Site settings are split into tabs: General, Access, Security, Sign-in, Uploads and Content. Each tab has one form with one Save button, and dependent fields only appear when their switch is on.
* A settings page has one Save button, at the top right of the page, and it stays in view while the page scrolls. This applies to Site settings, the Appearance, Notifications and Profile tabs of your own settings, and the admin pages for Appearance, BM mode, Notifications, Chats, Canvas, Page builder, Page governance, Sessions and the REST API. **Admin → Notifications** saves the notification choices and the mail server together.
* A single switch applies as soon as you change it, without a Save button: your language, **Use BM mode** and the Easter eggs.
* Buttons and form fields are a little smaller (32 pixels high instead of 36).
* On touch screens, buttons and form fields are 40 pixels high and small buttons 34, instead of every button growing to 44. The account button in the top bar is as high as the buttons next to it, and **New page** in the sidebar no longer grows in a narrow window on a desktop.
* **My drafts** in your settings is on the Account tab instead of Privacy.
* In the administration menu, Announcements and Assessments come first under Content, and the bulk tools stay last.
* Site settings → Content showed a raw text key instead of the link to Plugins. The link is back.
* Interface text in English, Italian and German is shorter. Page introductions and hints that only described the interface have been removed.

### Hosting platform

* The portal has its own stylesheet with a late-2000s forum look: a centred board with rounded corners and a soft shadow, glossy header and title bars, tabbed navigation, ruled tables and two-tone buttons. It comes in light and midnight-blue themes.
* New visitors get the midnight-blue theme by default. The top bar switches to light.
* Every admin page has a menu with Overview, Accounts, Wikis, Settings, Banners, Account merges and Activity log. The account and wiki tables have moved to **Accounts** (`/admin/accounts`) and **Wikis** (`/admin/wikis`), and **Import a wiki** is now a button on **Wikis**.
* *Your wikis* is now a table with bulk actions for the selected wikis.
* **Settings** is one form with one Save button at the top right, instead of a Save in each of its 20 sections. Saving restarts the running wikis only when the upload policy really changed. If a section refuses its values, that section opens with the error and the sections before it are saved. Backups are below the form, because they are not settings.
* The portal's own account page is called **Your account**, so it is no longer confused with **Accounts** in the administration (in Italian both were *Account*).
* The administration menu lists Account merges next to Accounts and puts Settings last. Links to the settings open `/admin/settings`; `/global-settings` still works.
* On a wiki's page, **Reset or close the wiki** is the last section.
* The notification switch on **Your account** applies as soon as you change it.
* Buttons only grow to finger size on touch screens, not in a narrow window on a desktop.

### Dependencies

* Updated pyasn1 to 0.6.5 to fix four known vulnerabilities.

## 1.7.6 — 2026-10-30

### Upgrading

* Wiki databases move to schema 19 (an index for the canvas lists, the list of built-in documentation pages, a list of the page slugs canvases link, amounts in the rate-limit counters); 1.7.3 cannot open them afterwards, so back up first if you may want to go back. Read UPGRADING.md of 1.7.6 first.

### Changes

* Canvases: double-clicking an element (or double-tapping it on a touch screen) opens it for editing again
  instead of offering a new note; double-clicking a line edits the line, the empty canvas adds a note.
* Read aloud: the player has its own controls (play and pause, previous and next paragraph, a seek bar and
  the time) instead of the browser's audio bar, and the admin page keeps the long list of languages folded.
* Administration: the side menu is gone. **Administration** (`/admin`, the account menu) is now an overview
  that lists every admin page by group, with a filter box; each page shows a breadcrumb and a "Jump to" list.

### Security

* Fixes from a security audit, each with a regression test under
  `tests/security/`.
  Highlights: syntax highlighting is bounded in time whatever the language;
  request bodies are bounded before CSRF reads them and refused requests count
  against the global limit; plain administrators can no longer switch
  third-party plugins on through the onboarding wizard, change superusers
  through custom roles or pause their own temporary promotion; sign-in limits
  key on the account, not the spelling typed; API tokens follow the required
  two-step step; page renames, category deletions, reverts and approvals
  respect protections, check-outs and permissions; group-chat moderation by
  administrators is audited; kanban boards, PDF and attachment exports and chat
  polls are bounded; hosted wikis cannot be moved out of moderation by a
  transfer; platform backups have no size ceiling (`BWBACKUP2`); backup and
  rollback packages survive hard links.

### BM mode

* Canvases in BM mode get three new simplifications:
  * **Bigger canvas tools**: every tool shows its name under its icon, the buttons are bigger and tinted by what they do (adding, changing the selection, undo and redo; deleting in red), a round knob resizes the selected element, and the element dialog offers shapes and colours as pictures with their names instead of lists.
  * **Arrow to connect elements**: an arrow under the selected element connects it to another element when dragged there, and adds a matching note below, already connected, when clicked (Shift+Enter from the keyboard).
  * **New canvases start with a note**: the create form starts from the new template **A note to start with** (also offered outside BM mode) instead of an empty canvas.
* With fewer canvas tools, saving the canvas as a picture stays: one **Save as image** button downloads a PNG, in place of the image menu (the canvas file export stays hidden).
* Like the other simplifications they are on by default, so wikis and accounts already in BM mode get them after the update; **Admin → BM mode** switches each off.

### Fixes

* Canvases: an image, video or link without a title no longer shows its address in a title bar; the bar shows only a title written in the element dialog (wiki pages and code blocks keep theirs). The address still names the element to screen readers, in connections and in the text outline.
* Managed servers: failed updates no longer fill the disk. An update now checks that its pre-update snapshot will still fit once the new release is prepared (counting about as much room as the running release and its tenant image take) before it prepares anything; before, each new commit of a followed branch built a release and, on hosting servers, a tenant image (about 1.2 GB together) only to be refused for want of space, and only a successful update pruned them. An update that fails at any stage removes the release and tenant image it prepared (`discarded` in its result, `cleanup_warning` for what Docker kept), never the running release or the one `rollback` returns to.

## 1.7.3 — 2026-10-24

### Upgrading

* Wiki databases move to schema 15 and the hosting portal's database to schema 11; neither can be opened by 1.7.2 afterwards. Several settings moved and a few behaviours changed. Read [UPGRADING.md](UPGRADING.md) first.

### Cross-wiki sign-in (hosting platforms)

* Signing in to a hosted wiki with the platform account asks for consent once per wiki and remembers it. A wiki's owner is not asked; collaborators are, since they are added without accepting.
* The first sign-in on a wiki opens a connect page: create a new wiki account, or connect an existing one of any name with its password (and two-step code). When the platform user name belongs to someone else on that wiki, the page says so and suggests a free name. A wiki account already linked to another platform account is never taken over.
* **Account → Wiki sign-ins** lists the wikis an account signs in to, with **Sign out** and **Remove access**.
* Single sign-out: signing out everywhere, changing the password, suspension, deletion, scheduled deletion, a merge or removing a wiki's access ends that account's platform sessions on every wiki within about a minute (job `auth.platform_signouts`, portal endpoint `/oauth/signouts`, `BW_PLATFORM_OAUTH_SIGNOUTS_URL`). Sessions signed in with a wiki password are not touched.

### BM mode

* BM mode, the easy mode of a wiki, replaces the "easy wiki" setting. **Admin → BM mode** turns it on or off and adjusts it item by item: which features stay (Kanban and canvases now stay, in a simpler form) and what gets simpler (a shorter editor toolbar, fewer page actions, a short admin menu, simpler Kanban boards, tickets and canvas tools, a "Getting started" list). It applies to the whole wiki or, while that is off, to single accounts: people switch it for themselves under **Customise** when allowed, and administrators switch any account, every account at once, or have new accounts start in it.
* BM mode also simplifies the sidebar (only pages, Kanban boards and canvases), the page view (no history link or difficulty tags, which also leave the page actions and the editor) and Settings (profile, user name, password, language, email address and **Customise**; the rest is behind **All settings**, and the whole page shows while something is waiting for the person). Each can be switched off under **Admin → BM mode**.
* The hosting portal calls its choice **Easy mode (BM mode)**, the mode a wiki starts in.

### Email (hosting platforms)

* **Settings → Email**: an address at sign-up can be required, optional or not asked; accounts without one can be made to add one, asked once, or left alone; one address can serve one account or several; email verification can be switched off.
* **Pause all email** stops every message at once and counts what it held back; administration pages show a banner while it is on. Also `bananawiki hosting-admin settings email-pause on|off`.
* Each notice to account holders can be switched off. New notices: a wiki back online after a suspension, being added as a collaborator, a wiki offered to you, a changed password and a changed address. Administrators choose which pending-action queues email them.
* A user-name reminder to an address shared by several accounts lists all of them.

### Custom domains (hosting platforms)

* **Settings → Custom domains** chooses who may use them: only administrators (the default), administrators and the accounts you allow (**Admin → the account → Custom domains**), or everyone; a wiki can still be allowed on its own. Owners who may not can ask for one on the wiki's **Custom domain** page; requests wait in *Needs your attention* like the other wiki features. The settings page says whether the server is ready.
* The **Custom domain** page guides the setup: it shows the exact records for a subdomain (CNAME) or a root domain (A/AAAA, with the platform's addresses looked up when `HOSTING_CUSTOM_DOMAIN_IPS` is empty) with Copy buttons and provider tips, checks DNS every 30 seconds while open, shows what each record currently returns, and turns the domain on by itself once both records are right.

### Main wikis (hosting platforms)

* Administrators mark any wiki as a **main wiki** of the platform (several are allowed): it never expires, cannot be terminated or reset, is not deleted with its owner's account, is not suspended for storage automatically, and starts first after an update. Main wikis are highlighted on the admin pages only (as *Platform wiki* when an administrator owns them). Also `bananawiki hosting-admin instance main WIKI on|off`.

### Easter eggs

* The mascot's sunglasses, the Konami code's banana shower and the mascot's peek into "page not found" can each be switched off: per wiki under **Admin → Appearance → Easter eggs**, and for the portal under **Settings → Easter eggs**.

### Editing, files and reading

* Files are added in the editor: a **File** button, files dropped or pasted into the text become attachments with a link at the cursor, **Insert link** next to each file, and **Create the page and add files** on a new page. A page without files no longer shows an "Add files" box under its text.
* Every upload shows a progress bar with Cancel. Files that are empty, too large or of a refused type are turned away before they are sent; a connection lost before the file was sent is retried. Upload temporary files left by a killed worker are removed after a day.
* Phones: the editor toolbar is one row that scrolls sideways, search options fold into one line, search results no longer overflow, and small links have bigger tap areas.
* Read aloud: headings, list items and table rows are read as separate sentences, web addresses as the site's name, and embeds and `[TOC]` are skipped. The highlight follows the voice from the title on and no longer pulls the page back while the reader scrolls. **Remove audio** stops playback, and a busy queue no longer leaves the panel without a button.
* Read aloud, continued: previous/next paragraph buttons (J/L, K to play or pause, and a phone's lock-screen controls); once you are listening, click or tap a word to read from there; a small player at the bottom of the screen while you scroll; each page continues where you stopped (**Start over** to begin again). Queued pages show their place and say when no worker is running, failed audio can be retried from the page, and long pages say that the audio reads their first part. **Admin → Read aloud** warns when pages are queued and no worker has checked in, and shows the last check-in and when running jobs started.

### Cleaner administration

* Wiki: the page builder is switched only under **Admin → Plugins** (and locked there by `BW_FORBID_PAGE_BUILDER`); "Delete guide pages immediately" lives only on **Admin → Pending deletions**; federation and the REST API show their real state in Plugins; BM mode sits with the wiki settings in the admin menu; the "Bulk delete" link is for administrators only.
* Wiki: "Last edited by" links only to profiles the reader may open; the empty "About" card is gone (now "Profile fields", shown when there is something to show); the language is set on the **Account** tab only, and the display page is called **Customise** everywhere; Admin → Documentation suggests the wiki's default language; Messages, Groups and People keep a fixed order in the sidebar.
* Portal: sign-up mode and approval are one setting and no longer undo each other; settings moved to the sections they belong to; *Needs your attention* is one card on the Overview (`/admin/attention` leads there).
* Portal: approving a requested feature from the wiki's admin page closes the request; an administrator opening a customer's wiki is pointed to Admin tools; **Move now** (administrators) and transfer offers (owners) are told apart; the collaborator "download" permission, which never worked, is no longer offered; never-expiring wikis show "Never"; collaborators allowed to start a wiki see **Start** in their list.

### Security and stability

* Portal: an unverified or lapsed custom-domain claim no longer keeps the real owner of a domain out; no wiki can take the portal's own address.
* Portal: a verification link is only issued for the address it is mailed to; keeping the current session after a password change never revives a revoked one, and the browser that changed the password stays signed in.
* Portal: per-wiki limits on analytics and account lists; ids too large for the database answer 400; suspending an account republishes routes at once; decision and attention emails are claimed before sending, so two maintenance runs never send one twice; the theme toggle no longer changes the customer's account while impersonating.
* Portal: sign-in codes are refused for a `redirect_uri` with control characters or over 2,048 characters, and auto-issued codes are limited to 20 a minute per account.
* Wiki: actions taken while impersonating are attributed to the administrator, and an administrator cannot act on their own account or start a merge while impersonating.
* Wiki: passwords are hashed before the write transaction starts (sign-in changes, forced changes, resets, the REST API), so a slow hash never holds the database lock.
* Wiki: canvas, Kanban, bulk export and plugin archives check that the member may read what they reference; out-of-range ids are refused; the Markdown import's title scan runs in linear time.
* Wiki: SMTP errors caused by unusual addresses are reported instead of raised; savepoints and migrations roll back only when a transaction is open.
* Jobs: a lease lasts the job's interval (15 to 60 minutes) and only its holder releases it; `bananawiki jobs run` runs only the jobs that are due, `jobs run NAME` that one at once; the desktop app waits up to two minutes for a running job when it closes. Sessions that ended more than 90 days ago are pruned.

## 1.7.2 — 2026-10-20

### Changes

* Image options in the page editor: clicking an image in the preview, or pressing **Image** with the cursor on one, opens a dialog for its alternative text, width, spacing, alignment and a crop. The dialog rewrites only that image in the Markdown, as an `<img>` tag the allow-list already keeps. A crop is uploaded as a new image through the usual upload, so the original is never changed. On screens up to 600 px wide, left- and right-aligned images sit above the text.

### Fixes

* Canvas: the edit dialog of an element resized by hand, to a width or height such as 264, can be saved again. Its size fields now take any whole pixel.

### Hosting

* A new wiki's certificate no longer fails for its first visitor. Caddy orders it during the first TLS handshake, which used to be cut after 10 seconds; the limit is now 60 seconds, and the portal makes that first handshake itself right after a wiki or a custom domain is set up, retrying with growing pauses.
* Hosting platforms never use the TLS-ALPN challenge, which Cloudflare's proxy cannot pass and Caddy picks at random. Certificates now come from Let's Encrypt alone (no ZeroSSL fallback), over HTTP-01. Run `sudo bananawiki update` to write the new Caddyfile.
* Caddy's certificate check no longer shares the portal's request limit, so scanner traffic cannot make it refuse a wiki's certificate. Refused names are logged.
* `bananawiki proxy` detects a Cloudflare-proxied domain from DNS and, in `acme` mode, recommends `--tls cloudflare-dns` or an origin certificate.
* The portal warns when it wrote new routes but Caddy did not reload.
* The maintenance service starts again running wikis whose container is gone or stuck, on every pass, not only after an update or a reboot.
* A wiki name that would make its address longer than a DNS label (63 characters, with the instance suffix) is refused.
* CI runs the Caddy tests against a pinned, checksum-verified Caddy.

## 1.7.1 — 2026-10-18

### Upgrading

* Wiki databases move to schema 12, which 1.7.0 cannot open, and desktop installations stop loading third-party plugins until allowed. Read [UPGRADING.md](UPGRADING.md) first.

### Security

* A HEAD request runs as GET in the wiki and the hosting portal, so it can no longer submit a form without a CSRF token.
* Servers that require signed updates accept only SSH signatures from the allowed signers file.
* Maintenance run as root does not follow links planted in the data folder when it sets file modes.
* Downloads made by a signed-in account (exports, chat transcripts, kanban, canvas and attachment archives) are marked private and never cached.
* Administrators cannot remove a temporary-role or scheduled-deletion entry from their own account, or from another administrator's unless they are an owner or superuser.
* Administrators change their own password in Settings, which asks for the current one. The admin user page no longer sets it.
* Replaying the onboarding wizard waits until a required two-step setup or forced password change is done.
* An editor cannot reserve a page someone else protects, or protect a page someone else has reserved.
* Page builder page lists are left out of the page's Markdown version, so search, history and exports do not show pages a reader may not open.
* Kanban: reverting a board, transferring it or changing its access through the REST API unassigns people who lost access.
* The API audit log hides the IP addresses of accounts the viewer may not manage.
* A saved GPU speech token is removed when the server's scheme, host or port changes, and a saved SMTP password when the SMTP server name changes.
* The page-not-found page no longer shows the wiki's navigation to suspended, pending or refused accounts, or to non-administrators during maintenance.
* Desktop: third-party plugins stay off unless allowed with `"allow_plugins": true` in `desktop.json` or `serve --allow-plugins`. Restoring a backup does not install or enable plugin code.
* Desktop: restore refuses encrypted, bzip2 and LZMA ZIP members before reading them.
* Minimum dependency versions include their published security fixes: Flask 3.1.3, Werkzeug 3.1.9, Jinja2 3.1.6, waitress 3.0.1, filelock 3.20.3, Markdown 3.8.1, Pygments 2.20.

### Changes

* The mascot shows for every signed-in account while its plugin is on and can no longer be hidden per account. Turning the plugin off in **Admin → Plugins** removes it.
* Hosting portal: the mascot replaces the logo in the top bar; its sunglasses are kept in the browser.
* New default colours, yellow on charcoal as in BananaChat, for the wiki, the hosting portal, emails and PDF exports. Database schema 12 gives them to themes that still have all six old defaults and adds an index for the admin dashboard's recent edits.
* Faster page rendering with custom languages.
* Faster saves and sign-ins on large wikis with automatic badges.
* The leaderboard is cached, and category pages run fewer queries.
* Docker image builds fetch the ACL stage's packages from a fixed snapshot.debian.org date. Build hosts need to reach it.
* Desktop builds install hash-pinned dependencies from `requirements-desktop.lock`.
* `.env.example` lists the hosting portal's domain and tenant limit settings.
* Locked dependencies and CI actions updated. The desktop app is built on macOS 15 and still targets macOS 14.

### Fixes

* A heading whose anchor matched one of the interface's own element ids could break the buttons and dialogs around it in pages, kanban, canvas and announcements. The interface no longer finds its elements by those ids, and headings called Main, Sidebar or Attachments get `_1` in their anchor.
* REST API POST requests with an `Idempotency-Key` work on wikis first set up on 1.6.0.
* `[[video]]` embeds YouTube playlist links and share links with a start time.
* Markdown export and import keep titles ending in `#` (such as "C#") and the full category path.
* A revoked automatic badge stays revoked. Deleting the award lets it be earned again.
* Signing out or losing the session during impersonation closes the impersonation log entry.
* Webhooks, federation peers and the remote speech server can use `http://localhost`, including `::1`, when local-network addresses are allowed.
* Federation: shares that together exceed the 8 MiB sync limit no longer stop all sharing with that wiki.
* The GPU speech server reads long pages in pieces of at most 500 characters.
* Restarting from Admin works in the official Docker image, and is not offered where it cannot work.
* A damaged site export or plugin archive is refused with a message instead of an error page.
* Importing a site from a wiki without SQLite full-text search keeps page editing working.
* `bananawiki import` works into a new or empty instance directory without `SECRET_KEY` and keeps the exported `.secret_key`.
* Error pages, pop-up errors and edit summaries the wiki writes itself appear in the reader's language. In-app JSON endpoints put the machine code in a separate `code` field.
* A new wiki's home page is created in the language chosen during setup.
* Counts use the singular for one item in English, Italian and German.
* Italian always calls the editor role "Editor", the review button "Esamina" and kanban cards "schede".
* Links in announcements are underlined, and labels wrap with the largest text settings on phones.
* Copy buttons work over plain HTTP and say when copying is not possible.
* Desktop: backups save to FAT32 and exFAT drives and network shares, a backup too old for this version is refused before anything is replaced, and the log follows a changed data folder.
* Encrypted Git backups check free staging space before uploading.
* `backups configure` keeps the stored key unless given `--replace-key`.
* Branch names that are not UTF-8 no longer break backup commands.
* Leftover files from killed backup commands are removed.
* `remote-` and `before-restore-` packages are pruned to the newest `--keep-backups`, like other packages.
* Managed servers: rolling back a failed update no longer needs room for a second copy of every wiki's files, and restores move data into place instead of copying it.
* Managed servers that still follow the retired default repository get the exact `source set --repo` command when an update fails.

### Hosting

* Wikis suspended with a timed account suspension reopen when it ends. Reactivating an account restarts only the wikis suspended with it.
* Changing or disabling the instance URL suffix is refused while two wikis would share an address or a wiki would lose its own. With the suffix disabled, apex wikis are reachable again.
* Importing or duplicating a wiki turns off two-step verification set up under the source wiki's key, and the portal and CLI name those accounts.
* Platform restores prepare storage quotas as a first start would, keep plugin quarantine, and remove the wikis they installed when they fail.
* Duplicates are held to the new wiki's storage limit. A full disk during a duplicate or download shows a message instead of an error page.
* A creation, duplicate or import that fails unexpectedly is cleaned up instead of staying "being created".
* Terminated wikis with names of 43 characters or more can be downloaded, deleted and purged.
* A rename that cannot move the wiki's folder starts the wiki again under its old name.
* Restoring an administrator's wiki without a day count keeps it without expiry, and `account set-admin --no-admin` moves apex wikis to hosting addresses.
* Wiki lists ask the wikis for their health in parallel.
* A collaborator allowed to start and stop a wiki can renew it, as its owner can.

## 1.7.0 — 2026-10-11

Upgrades a 1.6 installation in place: the wiki database moves to schema 11 after an automatic copy, the hosting database to version 7. Read [UPGRADING.md](UPGRADING.md) first.

### Upgrading

* New managed installations follow signed `vX.Y.Z` release tags. Existing servers keep their branch until switched with `source set --track tags`.
* `updates enable` needs `--require-signatures` or `--allow-unsigned`.
* Releases, Docker images and CI install hash-pinned `requirements.lock` and `requirements-build.lock`. A 1.7 release without them is refused unless `--allow-unpinned`.
* Restores onto a new server ask for `--trust-source REVISION`.
* Third-party plugins are off on new installations (`BW_ALLOW_EXTERNAL_PLUGINS=1` allows them). Upgraded installations that already have plugins keep them and log a warning.
* Hosted wikis' own Python plugins are off unless `HOSTING_ALLOW_TENANT_PLUGINS=1`, which is refused in port and onion mode.
* Session cookies use the `__Host-` prefix over HTTPS. Portal users sign in once more.
* Hosting requires Linux x86_64. XFS quotas are optional (`BW_HOSTING_TENANT_QUOTAS`).

### Security

* Sign-in, password-protected actions, administrator changes and impersonation recheck credentials and authority inside their transaction.
* Only owners and superusers change administrators, everywhere: REST API, temporary accounts, token revocation, profile moderation, mass sign-out, sessions and audit pages.
* Delegated invite codes grant at most what the inviter holds, checked again at sign-up.
* Whole-site export and import, and installing or enabling third-party plugins, are limited to owners and superusers.
* Strangers cannot lock an account out: browsers that signed in before get their own failure budget, and IPv6 clients count as their /64.
* Two-step codes are limited per browser and per account. Device cookies are retired when the password or two-step setting changes.
* Unknown user names take as long as a real password check. Older password hashes are upgraded at sign-in.
* Linking a portal account to a wiki account needs the wiki account's two-step code.
* REST API: changing your own password needs `current_password`, issued tokens cannot carry the `tokens` or `userbot` scope, `/userbot/*` answers only in automation mode, and no call creates owners or superusers.
* Markdown, code highlighting, diffs and images have bounded cost per request. Style attributes accept only bounded lengths. nh3 0.3.7 or later is required.
* JSON limits apply before parsing. The REST API refuses non-finite numbers, unpaired surrogates and deep nesting.
* Imports and restores accept only stored or deflated ZIP members and refuse path collisions.
* Outbound HTTP deadlines cover DNS, connection, TLS and reads. Cloud metadata and Teredo addresses are always refused.
* Backups and updates copy hosted wikis' databases as bytes and check each copy against its snapshot. Restores keep the server's own update source and signers. Remote backups are authenticated.
* With signatures required, only annotated tags SSH-signed by an allowed key count as releases. Higher tags that do not verify are skipped and reported.
* Hosted wikis get operating system and Python security updates with every platform update.
* Hosting: per-wiki GPU speech tokens. Webhooks and federation from hosted wikis cannot reach private networks.
* Hosting: limits for new self-service accounts (`HOSTING_NEW_ACCOUNT_*`, `HOSTING_SIGNUPS_PER_IP_PER_DAY`) and email budgets shared by all workers (`HOSTING_EMAIL_ACCOUNT_DAILY_LIMIT`).
* Hosting: accepting a transfer drops the previous owner's full access. Administrators who must use two-step verification have no rights until they set it up.
* Hosting: the host firewall allows DNS only to the host's own resolvers.
* The personal data export is an allowlist. Canvas page nodes and PDF exports do not reveal pages or images the reader may not see.
* Chat moderation views hide the IP addresses of accounts the administrator may not manage. Reading a private group's feed is audited.
* The audit log records many more administrative actions. Only owners and superusers can switch it off or change its retention.
* Clients that stop reading a download are disconnected after `BW_WRITE_TIMEOUT` or `HOSTING_WRITE_TIMEOUT` seconds (default 300).
* Logged form values and file names cannot add forged lines to the log.
* The desktop launcher's port cannot be shared or taken over on Windows.

### New

* Two-step verification for wiki accounts with an authenticator app and ten recovery codes. Owners can require it of administrators and reset it (`bananawiki reset-two-step NAME`).
* Chat: members can block other members and report messages (Admin → Chats → Reports). Clearing a direct conversation hides it only for you.
* Password policy: new passwords may not contain the user name or email name, or be one of the 10,000 most common passwords.
* German interface for the wiki, the hosting portal and its help centre, the desktop launcher and the built-in guide.
* A pixel-art banana mascot in the top bar for signed-in people (built-in plugin, on by default). All icons are drawn from it by `scripts/make_icons.py`.
* Kanban done columns: their tickets are never shown as overdue.
* Remote backups: `backups configure --append-only` and `backups prune`.
* The API tokens page shows which token issued which. The personal data export includes two-step status and chat blocks.
* Hosting: a host firewall ruleset (`deploy/nftables/bananawiki-tenants.nft`, loaded with `bananawiki firewall`).
* Hosting: expiry warning emails, renewal in a wiki's last 7 days, and `INSTANCE_DURATION_DAYS=0` to disable expiry.
* Hosting: `HOSTING_TERMS_REQUIRED_VERSION` asks accounts to accept new terms. `HOSTING_TERMS_VERSION` sets the version recorded.
* Hosting: the operator's own name and legal pages (`HOSTING_SERVICE_NAME`, `HOSTING_TERMS_URL`, `HOSTING_PRIVACY_URL`, with `_IT` and `_DE` variants).
* Hosting: `HOSTING_EVENT_RETENTION_DAYS` (default 3650) prunes the moderation log.

### Changes

* Refreshed interface for the wiki and the hosting portal: one shared stylesheet, compact navigation, page actions in one menu, New page in the sidebar.
* Accessibility: WCAG 2.1 AA contrast in both themes, keyboard access to the phone menu and scroll areas, tables that become cards on narrow screens.
* Category deletion with pages is all or nothing and follows each page's rules. The API's `page_action=delete` needs the `pages` write scope.
* Renaming or deleting an account does not edit pages. Former names stay reserved, and members rename themselves at most 3 times a day.
* Deleting an account hands its kanban boards and tickets over instead of deleting them.
* Contribution approvals refuse a proposal or page changed since the review.
* A direct message can be deleted for both participants only within 15 minutes.
* A kanban ticket holds at most 300 comments.
* Bulk delete needs a typed confirmation word and is audited.
* The daily automatic sign-out ends only the sessions of users and editors.
* Read aloud: Piper runs in its own process per job (`BW_TTS_MAX_JOB_SECONDS`, `BW_TTS_PIPER_MEMORY_MB`), and jobs that keep failing are marked failed.
* API token expiries are at most 10 years ahead. Profile pictures are limited to 4 megapixels.
* `Accept-Language: *` gets the wiki's default language.
* Italian uses "la wiki" and the wiki's own terms everywhere.
* REST API version 2.3.0.
* Container images use Debian 13 and leave Python package installers out of the runtime image.
* CI also tests Python 3.14. The contrib GPU speech server is released with BananaWiki.

### Fixes

* "Remember me" sessions last 30 idle days.
* Upgrades from 1.4 remove chains of orphaned rows instead of rolling back on every start.
* Importing a site from a wiki with another secret key turns off the two-step setups it cannot read instead of locking those accounts out.
* Uploads keep file names in any script, and downloads send an RFC 5987 `filename*`.
* Uploads named like databases no longer fail backups.
* Headings named like interface controls no longer break dialogs, ticket saves or the skip link.
* Renaming a page updates links inside builder documents.
* Changing only a page's title does not overwrite a concurrent save.
* Bulk Markdown import in update mode respects protections and reservations.
* A value with an unbalanced quote in `config/app.env` is reported with its file, line and setting.
* Platform sign-in and account linking work in Chromium and Edge.
* Re-hashing a password at sign-in keeps the account's API tokens.
* Malformed URLs, tokens and nonces get a 4xx answer instead of a server error.
* The editor keeps its unsaved-work warning after an invalid Ctrl+S, and keyboard users can tab out of it.
* The top bar theme switch saves the chosen theme.
* Hosting: accounts in several blocking states no longer bounce between pages.
* Hosting: a lapsed custom domain moves only after the new claimant verifies it.
* Hosting: a failed create, duplicate or import leaves existing data folders alone.
* Hosting: denied accounts wait one day before deletion, as documented.
* Hosting: the two-step page's "Back to sign in" ends the pending sign-in.

### Hosting

* `BW_HOSTING_TENANT_QUOTAS` is `auto` (default), `required` or `off`. Without hard quotas each wiki is held to its plan by the application. See `config get|set tenant-quotas` and `install --tenant-quotas`.
* Updates run the new release's `banana preflight` and check Docker BuildKit before anything stops. Failures are recorded with their stage and reason and are not retried every interval.
* A few wikis failing under a new release no longer roll back the update: their plugins are quarantined or the wikis isolated. `BANANA_UPDATE_UNREADY_WIKIS=rollback` rolls back instead.
* Updates rebuild the tenant image on a freshly pulled base and fall back to the cached base with `image_warnings`.
* Storage capacity is checked when a wiki is admitted or its limit raised. A wiki suspended for storage reopens by itself once it fits.
* Wikis that 1.6 left above their plan start under 1.7 and shrink back to their plan.
* Platform backups continue past a wiki that cannot be copied in full and report it.
* New reservations stay pending until provisioning completes, and interrupted provisioning can be cancelled.
* "Pause deletion countdown" pauses the purge. Deleted accounts become `~deleted-<id>`.
* Only a wiki's owner or an administrator can renew it.
* Password-reset and reminder emails have their own budget and per-address limits.
* Opening a hosted wiki never shows the portal: the portal proxies the wiki or shows a status page.
* Cloudflare proxied records work (`bananawiki proxy --tls acme|cloudflare-dns|origin-cert`, see docs/deployment.md).
* `BW_HOSTING_RECOVERY_MAX_WORKERS` also limits how many wikis restart at once after an update.
* Expired wikis show an Expired badge and the help centre matches the current labels.

## 1.6.0 — 2026-09-30

A rewrite of the whole code base. Upgrades a 1.4 installation in place, with the same database, files, secret key, environment variables and URLs. See [UPGRADING.md](UPGRADING.md).

### Security

* Sign-up approval is enforced. Pending and denied accounts reach only their status page.
* Whole-site import cannot overwrite `config.py`, the secret key or the live database.
* The guided tour's role preview does not grant administrator views.
* Every session is stored on the server and can be revoked.
* Sign-in limits per address and per account name, shared by all workers.
* Every permission of the catalogue is enforced. Category actions need write access to the categories involved.
* Only owners and superusers change administrators.
* Translations are escaped, and Markdown is sanitised with nh3 against a strict allow-list.
* `X-Forwarded-Prefix` is never trusted.
* Upload deletion is for administrators only. Images are re-encoded to drop EXIF and GPS metadata.
* The page builder requires edit rights on the page.
* Platform sign-in follows the wiki's sign-up policy, links accounts by a stable id and uses PKCE.
* Custom pages with HTML, CSS or JavaScript run in a sandboxed document.
* Deleted chat messages are erased with their attachments.
* Bot protection tokens are single-use.
* The hosting portal has no Docker access. A small root runtime agent runs tenant containers, and tenant secrets never appear on a command line.
* Federation keys and the GPU speech token are encrypted at rest.
* Outbound HTTP pins DNS answers and refuses internal addresses.
* `setup_wizard.py` and the debugger on non-loopback addresses are removed.

### New

* `bananawiki` command: `serve`, `setup-token`, `migrate`, `db`, `create-admin`, `reset-password`, `jobs`, `config check`, `export`, `import`.
* `Dockerfile` and `compose.yaml` for a single wiki behind Caddy.
* Edit-conflict detection for pages (`expected_revision` in the API).
* BananaWiki Desktop replaces the Easy Deployment App.
* Needs your attention: every approval queue counted per person, on the account menu, the admin dashboard and `/attention`.
* Notification emails, immediately, as a digest or daily, with unsubscribe links (SMTP, Brevo or Resend).
* Canvas: templates, snap to grid, alignment, groups, locks, new shapes and connections, PNG and SVG download, and a text outline for screen readers.
* Kanban: filters, checklists, work-in-progress limits, My tickets, swimlanes, and archiving of tickets and boards.
* Page builder: new blocks, starter layouts, undo and redo, device previews, accessibility checks and reusable sections. Custom pages can use the builder.
* REST API: kanban, canvas and attachment endpoints, outgoing webhooks, `Idempotency-Key`, `ETag` and `If-Match`, rate-limit headers, an OpenAPI description, and a Python client (`bananawiki.sdk.client`).

### Architecture

* One Python package, `bananawiki` (`core`, `wiki`, `hosting`, `ops`, `desktop`, `sdk`), with `pyproject.toml`. The root keeps only the entry points existing servers run.
* An application factory with a documented request pipeline. Views are private by default.
* Every feature is a package declaring a `Feature` with one on/off switch that routes, menus, jobs and permissions respect.
* One database session per request, explicit transactions, versioned migrations (schema 3 to 4) and an automatic database copy before a schema upgrade.
* One scheduler for background jobs with leases in the database. `bananawiki jobs run` for cron.
* Events are emitted by the services after commit.
* A typed configuration read once from `BW_*` variables. Invalid values stop the start with a clear message.
* No inline scripts. Static JavaScript modules under a nonce-based Content Security Policy.
* Third-party plugins use the same `Feature` API. 1.4 plugins run through an adapter.
* The `banana` lifecycle controller uses only the standard library and reads 1.4 configuration and packages unchanged.
* A new test suite, including one that boots 1.6 on a real 1.4 instance.

### Performance

* One SQLite connection per request instead of 20 to 30. Permissions are resolved once per request.
* Full-text search (FTS5) with visibility applied in SQL.
* Attachments are stored on disk once and streamed.
* Chats fetch only new messages. Kanban and canvas sync incrementally.
* Indexes on the foreign keys used on hot paths.
* Updates snapshot the data online, so downtime does not grow with the data. Old packages, releases and images are pruned.

### Removed

* Obsidian sync, Banana Mode, joke audio conversion, the BananaChat installation modes, `setup_wizard.py`, the `legacy_redirect` daemon, the portal's Arabic mirror mode and demo wiki spawning. Other behaviour changes are listed in [UPGRADING.md](UPGRADING.md).
