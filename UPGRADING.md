# Upgrading BananaWiki

Updates keep the database, files, secret key and addresses. This page lists
what needs a decision or an action; the [changelog](CHANGELOG.md) lists every
change.

## Upgrading from 1.9.9-rev2 to 1.9.9-rev3

Nothing has to be changed by hand.

* The wiki database moves from schema 31 to 33 and the portal's from 22 to 24
  (three new tables each, for internal flags and names). 1.9.9-rev2 cannot open
  them afterwards, so back up first if you may want to go back.
* On a hosting platform, update the wikis together with the portal. People who
  delete their own hosting account can now delete their accounts in the wikis
  too, and only a wiki on this release keeps the account of a member it
  suspended.

## Upgrading from 1.9.8 to 1.9.9-rev2

On a hosting platform, in this order:

1. **The runtime agent and the portal.** The portal creates and deletes wiki
   accounts with two new tenant tasks (`create_linked_user`,
   `delete_linked_user`). The agent is updated with the release (`banana
   update`); until it runs the new code, the page says the runtime is
   unavailable.
2. **The wikis**, as usual.
3. **BananaChat and BananaGit.** Each then needs its own switch before the
   portal can manage its accounts:
   * BananaChat: **Admin → Settings → Sign-in → Let hosting administrators
     manage accounts here**;
   * BananaGit: `PORTAL_MANAGES_ACCOUNTS = true` under `[bananagit]` in
     `app.ini`, then restart.

What changes without doing anything:

* The portal's own switch (**Admin → Apps → an app → Accounts managed from the
  portal**) starts on for approved apps an administrator registered and off for
  every other. Until the app's switch is on too, nothing happens.
* A wiki account **without a password** that is disconnected from its hosting
  account, or kept when the hosting account is deleted, also loses its sessions
  and API tokens. Give it a password or connect it again to reopen it.
  Accounts with a password are not affected.
* The wiki database moves from schema 30 to 31 (`users.sso_only`) and the
  portal's from 21 to 22. 1.9.8 cannot open them afterwards, so back up first
  if you may want to go back.

A wiki on its own, without a hosting portal, needs nothing.

From the next update on, `sudo bananasuite update` updates every BananaSuite
program of the server at once ([how](docs/operations.md#every-program-at-once)).
Right after this one, run `sudo bananawiki suite update` once: it installs the
command.

## Upgrading from 1.9.7 to 1.9.8

On a hosting portal, check `HOSTING_TERMS_VERSION` (below); nothing else has to
be changed by hand. Update the portal first, then BananaChat and BananaGit.

* **"Sign in with E-PEEL" is now "Sign in with SSO".** To keep the old name or
  use another one, set `HOSTING_SIGNIN_NAME` on the portal, or for a single
  wiki **Admin → Site settings → Security → Name of the sign-in with hosting
  accounts**.
* **The addresses and settings that 1.9.7 renamed to SSO are OAuth again:**
  `/oauth/…`, `/platform-oauth/…`, `BW_PLATFORM_OAUTH_*` and
  `HOSTING_OAUTH_CLIENT_RATE`. If you set anything up under the names of
  1.9.7, it keeps working: `/sso/…` and `/platform-sso/…` still answer, and
  `BW_PLATFORM_SSO_*` and `HOSTING_SSO_CLIENT_RATE` are read when the others
  are not set.
* **One sign-out ends password sessions too.** Somebody whose wiki account is
  connected to the portal and who signs out of the portal, another wiki or an
  app is signed out of the wiki, also when they signed in with the wiki's
  password. Accounts that are not connected are not affected.
* **Set `HOSTING_TERMS_VERSION` on the portal** to the version date printed on
  your terms, if it is not set. The portal used to record a date of its own
  (2026-07-22) for new accounts; without the setting it now records only when
  they accepted the terms. Accounts that exist keep what was recorded.
* The wiki database moves from schema 29 to 30 (one new setting). 1.9.7 cannot
  open it afterwards.

## Upgrading from 1.8.0 to 1.9.9-rev3

**Start from 1.8.0** (or 1.7.6, which has the same database schema). Started
on an older database this release stops with a message saying so, and
changes nothing. See [Starting from a release before
1.8.0](#starting-from-a-release-before-180).

The first start migrates the wiki database from schema 19 to 33 and the
hosting portal's from 11 to 24 (the steps are listed in
`bananawiki/wiki/migrations/__init__.py` and
`bananawiki/hosting/migrations/__init__.py`). Afterwards 1.8.0 cannot open
them, so back up first (`sudo bananawiki backup` on a managed server) if you
may want to go back.

**Removed** (step 29 deletes their data; nothing else a wiki shows changes):

* **Badges** and the **contributor leaderboard**. Awarded badges and the
  leaderboard's cache are deleted. The built-in guide has no Badges page; a
  guide created before keeps its page until you recreate the guide.
* **BM mode**, for the whole wiki and for single accounts. Everyone sees the
  full interface. On the hosting portal, new wikis no longer have an
  **Easy mode** box (portal schema 20 drops `instances.easy_wiki`).
* The **Mascot** plugin is now **Easter eggs**. Its switch, its audit entries
  and everyone's sunglasses are kept.
* Settings retired since 1.4, the tables of 1.4 plugins that were never
  carried over, and the columns of 1.4's single easter egg (imported by step
  21). `bananawiki prune-retired` is gone: the upgrade does what it did.
* Addresses kept from 1.4: `/global-settings`, `/lockdown`,
  `/admin/tts-status` and the old appearance and favicon routes. Update
  bookmarks and monitoring that use them.
* **Site migration** no longer imports 1.4 JSON dumps. Import one with 1.8.0,
  then upgrade.
* `PUT /api/v1/settings` answers 400 for the removed setting names.
* **Plugin authors:** `Simplification`, `Feature(simplifications=…,
  easy_wiki=…)`, `NavItem(bm_hide=…)`, `bananawiki.wiki.bm` and the
  templates' `bm_simplified()` are gone. A plugin that still uses them is not
  loaded (**Admin → Plugins** says why; the wiki keeps running) until they are
  removed from it.

Behaviour that changes:

* **Hosting portal:** set `HOSTING_TERMS_VERSION`, as described for 1.9.7
  above.
* **Hosting portal, schema 20 to 21** (portal operators). Confirming an email
  address becomes optional: the first start switches **Admin → Settings →
  Email → Require email verification** off, and accounts waiting at **Confirm
  your email** can go on. Members confirm from their account page when they
  like. If your platform relies on confirmed addresses, switch it on again
  after the upgrade.
* **Sign-in modes.** Nothing changes until an administrator (or the hosting
  provider, with `BW_PLATFORM_SIGNIN_MODE`) picks another mode under
  **Admin → Site settings → Sign-in**. With hosting accounts only, password
  sign-in, `/admin/sign-in` and `/signup` close and administrators keep
  `/login/recovery`; `bananawiki signin-mode both` undoes it from the server.
* **Account merges.** A locked source account no longer keeps its
  hosting-portal link.
* **Hosting portal, schema 11 to 12** (portal operators). The first start adds
  the tables for apps and the consent given to each, the scopes of a sign-in
  code, the sign-in mode of a wiki (`instances.platform_signin_mode`, empty:
  the wiki's administrators decide) and two settings (`oauth_apps_enabled`,
  `oauth_apps_per_account`). Accounts can register apps as soon as platform
  sign-in is on; switch that off under **Admin → Settings → Platform sign-in**
  if you do not want it. New apps wait for an administrator. Afterwards 1.8.0
  cannot open the portal database, so back it up first.
* **Account → Wiki sign-ins** is now **Connected wikis and apps**, and its
  address `/account/wikis` is unchanged.
* **Easter eggs.** The Konami code now drops ten mascots (a banana for
  visitors, who now find eggs too) and nothing more; the mascot's switch for it
  is now **Key sequences** and covers every egg designed under
  **Admin → Appearance**. A wiki that came from 1.4 gets its old eggs back as
  `legacy-1`, … (they open `/easter-egg` again, switched off if the 1.4
  `easter_egg` plugin was) and each account that had found the egg keeps a
  find of `legacy-1`.
* **Hosting portal, schema 12 to 13** (portal operators). The first start adds
  the portal's easter egg list (`hosting_settings.easter_egg_configs`), the
  finds of accounts (`account_egg_finds`) and the addresses of the platform's
  BananaChat and BananaGit for the new **Go to** menu
  (`goto_chat_url`, `goto_git_url`, empty). Set them under
  **Admin → Settings → Other apps**; until then the menu lists only the main
  wikis that are online (and is hidden when there are none).
* **Hosting portal, schema 13 to 14** (portal operators). Administrator
  approval is no longer also a sign-up mode: **Settings → Sign-ups** has the
  mode (*Open*, *Invite code*, *Closed*) and one box, **New accounts wait for
  administrator approval**, that works with *Open* and *Invite code*. A
  platform in the old mode *Administrator approval* becomes *Open* with the
  box ticked, which is what that mode did. `POST /admin/signup-mode`,
  `bananawiki hosting-admin settings signup-mode` and
  `HOSTING_DEFAULT_SIGNUP_MODE` still accept `approval` with that meaning;
  the command also takes `--approval on|off`. Settings → Wiki features asks
  one question per feature (every owner, owners who ask and get it at once,
  owners who ask and wait for an administrator) instead of two boxes; the
  stored values are the same.
* **Hosting portal, schema 15 to 16** (portal operators). **Settings → Read-aloud
  server** no longer has a "Use a remote GPU server" box: hosted wikis use
  the GPU server whenever its address is saved. Where the box was off, the
  stored address is emptied, so nothing changes.
* **Hosting portal, schema 16 to 17** (portal operators). Administrators acting
  as an account can sign in to its wikis and apps: **Settings → Acting as an
  account → Administrators may sign in to wikis and apps while acting as an
  account** is switched on by the upgrade (it started off, which refused
  every such sign-in). Untick it to go back. Acting no longer asks for a
  reason.
* **Hosting portal, schema 17 to 18** (portal operators). Sessions, sign-in
  codes and tokens get `keep_signed_in` (1 for those that exist, which were
  all kept) and apps get their own list of sign-outs
  (`hosting_oauth_app_signouts`). From now on a portal session ends with the
  browser unless **Stay signed in for 30 days** is ticked, and signing out of
  the portal, a wiki or an app signs the account out of all of them: tell
  your users.
* **Hosting portal, schema 18 to 19, and wiki schema 27** (portal operators).
  Deleting an account asks what happens to its accounts in the wikis and apps
  when it has any: kept, unlinked (the default, and what a scheduled deletion
  from before the upgrade does), or deleted too (see
  [Deleting an account](docs/hosting.md#deleting-an-account)). Until now they
  stayed linked to the deleted portal account. Wikis and apps learn this from
  the sign-out events: update BananaChat and BananaGit with the portal, since
  older releases only end the sessions. Wiki schema 27 adds
  `page_history.author_deleted` and `pages.last_editor_deleted`, so edits by a
  deleted account show *Deleted account* instead of looking like the wiki's
  own; edits by accounts deleted before the upgrade keep showing as before.
* **Signing out after inactivity** (wikis and portal). A session without
  **Stay signed in** / **Keep me signed in** now ends after 10 minutes nobody
  uses it (`BW_IDLE_MINUTES`, `HOSTING_IDLE_MINUTES`; 0 switches it off).
  Sessions from before the upgrade on the portal count as kept; on a wiki,
  those signed in without the box end at their first request after ten quiet
  minutes.
* **One design for the suite.** The apps move from the bottom of the sidebar
  to the top bar (the drawer keeps them on phones), the account menu starts
  with the account itself, and Page actions is one flat list.
* **Site icon** (wiki schema 22). **Admin → Appearance → Site icon** no
  longer has a separate on/off switch: the icon selected is the one browsers
  show. A wiki where the switch was off showed the yellow banana, so that
  icon is now selected. `favicon_enabled` is refused by `PUT /api/v1/settings`
  as retired; select `favicon_type` instead.
* **Permissions** (wiki schema 23). Who may do what is decided by the
  permissions alone (see [permissions](docs/permissions.md)). Pages, boards
  and canvases have the same verbs: view, create, edit own, delete own, share
  own (boards and canvases), edit all, delete all.
  * **New for members:** accounts on the default permissions of the User role
    may now create pages (in the categories they may write to) and edit and
    delete the pages they create, save drafts and upload files, and create,
    edit, delete and share their own boards and canvases. Pages created before
    the upgrade have no recorded creator, so nobody gains rights over them.
    To keep members from creating, untick the permissions under **Admin →
    Roles → User**. Custom roles and individual permissions keep exactly what
    they allowed (tick the new permissions there if wanted).
  * **The defaults of User and Editor** can now be changed per wiki
    (**Admin → Roles**); the upgrade stores what reproduces your old
    settings, see the list below.
  * **Retired settings and how they were translated**
    (`bananawiki/wiki/migrations/v23_permissions.py` has the details):

    | Old setting | Now |
    |---|---|
    | `kanban_write_access` (and `kanban_open_access`) | `kanban.edit_all` for the roles it reached, in the role defaults and in custom roles and individual sets that could open boards; taken from editors where it was `admin` |
    | `kanban_access` (and open access) | each board's visibility: a `public` board seen by every member becomes `members`; one seen by editors only becomes `private` and is shared with the editor role; one seen by administrators only becomes `private`. Role shares for roles the setting did not reach are deleted (they did nothing) |
    | `kanban_public_access_enabled` | a `public` board stays `public` where visitors could already read it (or every member saw it); otherwise it is lowered as above |
    | `canvas_access`, `canvas_public_access_enabled` | as for boards |
    | `canvas_open_access` | `canvas.edit_all` for both roles, and canvases neither public nor archived become `members` |
    | `canvas_write_access` | nothing to keep: members may create canvases now; `canvas.create` in custom roles and individual sets stays as chosen |
    | `page_builder_access` | `page.use_builder` for the roles it reached |
    | chat switches: direct messages, starting conversations, group chats, creating groups, files | `chat.dm` (and `chat.start_dm`), `chat.start_dm`, `chat.group` (and `chat.create_group`), `chat.create_group`, `chat.upload` taken from members and editors where a switch was off |
    | `api_service_enabled` | the REST API plugin is switched off where it was off |
    | `page.delete` (stored permission) | `page.delete_all` |
    | Kanban `write` shares, `shared` visibility | `edit` shares, `private` visibility (it meant the same) |
    | canvas `none` refusals | dropped; where one kept someone out, the canvas becomes `private` and is shared with exactly the accounts that could open it, at their level |

  * Editors whose reading was limited to some categories but whose writing
    was not read every category (writing implied reading); their read limit
    is lifted. Writing without a limit now means writing wherever one may
    read, for members and editors.
  * New boards and canvases are private to their creator until shared.
  * **Admin → Users → Editor access** is gone: limit where someone writes on
    their **Permissions** page. The canvas settings page, the Kanban settings
    dialog and the page builder's settings page are gone too.
  * Boards and canvases ordered under open access keep that order for members
    until they arrange their own.
  * API: board and canvas `visibility` takes `private`, `members` or
    `public`; share levels are `view` and `edit` (Kanban accepts `write` as
    `edit`); payloads gain `can_delete`. The retired settings are refused by
    `PUT /api/v1/settings`.
* **Fewer settings** (wiki schema 24). Settings few administrators changed are
  no longer offered; most have a fixed value, the stored one is kept unused:

  | Setting | Now |
  |---|---|
  | `tts_enabled_languages` | the wiki's interface languages, or `BW_TTS_LANGUAGES` |
  | `tts_performance_mode`, `tts_gpu_timeout` | `auto`, 120 s, or `BW_TTS_PERFORMANCE_MODE`, `BW_TTS_REMOTE_GPU_TIMEOUT` |
  | `tts_gpu_enabled` | a saved GPU address is the switch; where it was off the address is emptied |
  | chat cleanup switches, schedule, 1.4 single policy | four numbers of days (0 keeps), daily at 03:00; the period that applied is kept |
  | `chat_max_message_length` | 5000 |
  | `profile_group_badges_enabled` | members choose per group |
  | `public_mode_show_message` | the notice shows when there is one; where it was off the notice is emptied |
  | `approval_pending_timeout_hours`, `approval_denied_timeout_hours` | never, 24 hours |
  | `onboarding_replay_disabled`, `intro_role_switching_enabled`, `intro_role_switching_roles` | replay allowed, every role previewed |
  | `markdown_export_enabled`, `profile_contribution_chart_enabled` | on |
  | `quota_request_cooldown_hours`, `reservation_quota_auto_approve_max`, `contribution_quota_auto_approve_max`, `page_reservation_cooldown_hours` | no wait, every request reviewed, a day |
  | `auto_logout_hour` | midnight (the daily sign-out stays a switch) |
  | `interface_language_fallback` | English |
  | `attention_email_interval_minutes`, `attention_email_daily_hour` | hourly digests, daily at 08:00 |
  | `audit_log_retention_days` | 365, or `BW_AUDIT_RETENTION_DAYS` |
  | `api_service_rate_limit`, `api_service_admin_rate_limit`, `api_service_max_tokens_per_user`, `api_service_webhook_max_failures` | 60, 120, 5, 20, or `BW_API_RATE_LIMIT`, `BW_API_ADMIN_RATE_LIMIT`, `BW_API_MAX_TOKENS_PER_USER`, `BW_API_WEBHOOK_MAX_FAILURES` |
  | appearance: secondary, accent, text, sidebar and background colours | kept as stored; changed with a theme file |

  `PUT /api/v1/settings` refuses these keys as retired.
* **Invite codes** keep their role under open sign-up; the code is optional
  there and a wrong one is refused.
* **Admin menu** groups: People and permissions, Content, Features,
  Appearance, System. Site settings have four tabs (General, Access,
  Security, Uploads); the daily sign-out moved there from Sessions.
* **Passwords with hosting accounts only** (wiki schema 28). A wiki that
  already takes hosting accounts only starts removing its members' passwords:
  each connected member loses theirs at their next sign-in, and none can be
  set. Administrators keep theirs. To keep passwords as they were, turn off
  **Admin → Site settings → Security → No passwords while only hosting
  accounts sign in** (`site_settings.platform_removes_passwords`). When such
  a wiki later takes passwords again, those members set one at their next
  sign-in (see [security](docs/security.md#sign-in-modes)).
* **SSO.** Signing in to a wiki or an app through the portal is now called
  SSO in that flow: on the sign-in button, on the portal's pages of the flow
  and in the messages about it. There is nothing to do: no address changes,
  and the portal and its accounts keep their name. `HOSTING_SIGNIN_NAME` and
  each wiki's site settings can give it another name. A portal that sets
  `HOSTING_SERVICE_NAME` shows its own name in the flow instead.
* **Sign-in with SSO** (wiki schema 25, portal schema 15; the
  BananaSuite sign-in round 3, see [hosting](docs/hosting.md#platform-sign-in)):
  * Wiki accounts made through the portal's sign-in get `password_set = 0`;
    existing ones are found once (linked within a minute of being created,
    never signed in with a password, never given one). They confirm sensitive
    changes with the portal and can set a password under **Settings →
    Security → Sign-in methods**, which now holds the portal connection, the
    password, two-step codes and the email address in one section
    (`/settings/link-platform-account` leads there).
  * **A sign-in through the portal no longer asks for the wiki's two-step
    code**, nor makes administrators set one up: the portal asks for its own.
    Password sign-ins ask as before. Turn on the portal's
    **Require two-step verification for administrators** if wiki
    administrators must always pass a second factor.
  * Every form that asks for the password before a change also offers
    **Confirm with SSO** to connected accounts. It needs a
    portal that sends `auth_time` (this release): an older portal never
    confirms, and the password keeps working.
  * **Acting administrators** (portal operators). Starting to act as an
    account (**Admin → an account → Act as this user**) now needs your
    password (or a two-step code) and a reason, ends by itself after
    `admin_act_minutes` (30), and is in the moderation log from start to end.
    Acting that was going on during the update ends at the first request.
    Signing in to wikis and apps while acting stays off until you tick
    **Settings → Acting as an account → Administrators may sign in to wikis
    and apps while acting as an account**; each wiki can still refuse it
    (**Admin → Site settings → Security → Allow hosting administrators to
    sign in as users**, on by default). Scripts that `POST
    /admin/accounts/<id>/impersonate` must send `current_password` (or
    `code`) and `reason`.
  * The runtime agent allows three new tenant tasks (`list_links`,
    `link_users`, `unlink_user`) for **Admin → a wiki → Account links**: it
    is updated with the release (`banana update`); until the agent runs the
    new code the page says the runtime is unavailable.
  * API tokens of administrators can carry the new scope `accounts:lookup`
    (`/api/v1/admin/accounts/lookup`, for the linking tools of BananaChat and
    BananaGit).
* **A person's own permissions** (wiki schema 26). An account's own
  permissions (**Admin → Users → (account) → Permissions**) are now changes to
  what its role gives, and the rest keeps following the role's defaults or
  custom role; custom role holders can have them too. Until now, saving that
  page made a full copy that no longer followed the role. The upgrade keeps
  every such account's access exactly as it was (each permission is stored as
  its own change); to let one follow its role again, open its page and click
  **Remove their own changes**, or save it with the boxes you want. Scripts
  that wrote `user_permissions` rows directly must set `granted` (1 adds, 0
  takes away) and no longer need `user_category_access` rows to make them
  count.
* **Asking for edit access** (wiki schema 26) is new and off: tick **Let
  people ask for edit access** under **Admin → People → Access requests**
  to offer it (see [permissions](docs/permissions.md#asking-for-edit-access)).
* **Hosting portal fixes.** `MAX_INSTANCES_PER_ACCOUNT=0` now means no limit
  per account (it refused every customer's wiki; to keep customers from
  creating wikis, close sign-ups or lower the platform's wiki limit). The address at
  sign-up defaults to *not asked* everywhere, as new portals already stored.

## Starting from a release before 1.8.0

Run 1.8.0 once, then update again. Its notes (`UPGRADING.md` at the `v1.8.0`
tag) cover the way there from 1.4 on.

**Managed server.** Its update checks first and stops nothing: it reports
that the server needs 1.8.0 first. The updater of a release before this one
can only take the newest release, so run this release's updater from a
checkout once, to deploy 1.8.0, and then update as usual:

```sh
git clone --depth 1 https://github.com/BananaSuite/BananaWiki.git /tmp/bananawiki-new
sudo /tmp/bananawiki-new/banana --root /opt/bananawiki update --release v1.8.0
sudo bananawiki update
```

(Use your installation directory if it is not `/opt/bananawiki`.) On a
hosting platform the check also names the wikis that stayed stopped while the
server ran 1.8.0: their databases are older too. Start each once (stop it
again afterwards if you like), then update. The data kept for deleted wikis is
only warned about; restore any you still need before updating.

**Docker Compose.** Check out the `v1.8.0` tag, `docker compose up -d --build`,
wait until the wiki answers, then check out the newest release and run the
same command again.

**From source** (`pip install`). Install 1.8.0 (`git checkout v1.8.0`,
`pip install .`), start `bananawiki serve` once and stop it, then install the
newest release.
