# Upgrading BananaWiki

* [Upgrading from 1.8.0 to unreleased](#upgrading-from-180-to-unreleased)
* [Upgrading from 1.7.6 to 1.8.0](#upgrading-from-176-to-180)
* [Upgrading from 1.7.3 to 1.7.6](#upgrading-from-173-to-176)
* [Upgrading from 1.7.2 to 1.7.3](#upgrading-from-172-to-173)
* [Upgrading from 1.7.1 to 1.7.2](#upgrading-from-171-to-172)
* [Upgrading from 1.7.0 to 1.7.1](#upgrading-from-170-to-171)
* [Upgrading from 1.6 to 1.7](#upgrading-from-16-to-17)
* [Upgrading from 1.4](#upgrading-from-14)

Read every section between the release you run and the one you install. A
1.6 installation that updates straight to 1.8.0 follows the 1.6 to 1.7
section, then the 1.7.0 to 1.7.1, 1.7.1 to 1.7.2, 1.7.2 to 1.7.3, 1.7.3 to
1.7.6 and 1.7.6 to 1.8.0 sections. A 1.4 installation follows all of them.

## Upgrading from 1.8.0 to unreleased

The first start migrates the wiki database from schema 19 to 28 (and the hosting
portal's from 11 to 19, see below): how members
sign in (`site_settings.signin_mode`, `both` on every existing wiki, which is
the behaviour of 1.8.0), then the easter eggs (`site_settings.easter_egg_configs`
and `easter_egg_finds`), then the site icon switch (retired). Afterwards 1.8.0 cannot open the database, so back up
first (`sudo bananawiki backup` on a managed server) if you may want to go back.
Behaviour that changes:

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
  find of `legacy-1`. The 1.4 values stay in `site_settings`. Badges that 1.4
  awarded with its `easter_egg` trigger became manual badges in 1.6 and stay
  so; pick the trigger again under **Admin → Badges** to count eggs found.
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
  with the account itself, and Page actions is one flat list. Wikis in BM mode
  show the History link again.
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
  | BM mode's per-feature and per-simplification choices | features follow Admin → Plugins; every simplification applies |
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
* **E-PEEL.** Signing in to a wiki or an app through the portal is now called
  E-PEEL (Electronic Pass for Entry, Enrolment and Login) in that flow: on the
  sign-in button, on the portal's pages of the flow and in the messages about
  it. There is nothing to do: no setting, address or database changes, and the
  portal and its accounts keep their name. A portal that sets
  `HOSTING_SERVICE_NAME` shows its own name in the flow instead.
* **Sign-in with E-PEEL** (wiki schema 25, portal schema 15; the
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
    **Confirm with E-PEEL** to connected accounts. It needs a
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

## Upgrading from 1.7.6 to 1.8.0

Interface release. No database migration: 1.7.6 can still open the wiki and portal databases.

* **Moved pages and renamed labels.** Update your own guides and screenshots.
  * *Customise* is now **Appearance** (Italian *Aspetto*, German *Darstellung*), in the account menu.
    The top bar no longer has Customise, Settings or Sign out.
  * Settings tabs: Account, Security, Notifications, Appearance, Profile, Privacy. Sessions are on
    Security (`/settings/sessions` redirects). Blocked people and the data download are on Privacy; the drafts are on Account.
  * Administration opens on the dashboard. The sidebar lists every admin page. The overview page is gone;
    `/admin/home` opens the dashboard.
  * Site settings tabs: `/admin/settings?section=access`, `security`, `signin`, `uploads`, `content`.
  * Settings pages have one Save button, at the top right. A single switch (your language, BM mode, the
    Easter eggs) applies when you change it.
  * Hosting portal: **Settings** is one form with one Save (`action=save_all`); the old per-section
    actions (`save_signups`, `save_email`, …) are still accepted. *Account* in the top bar is now
    **Your account**, and Settings is the last entry of the administration menu.
    Links to anchors of the old single page open the General tab.
* **Uploaded interface languages.** New texts show in English until translated. Removed keys are ignored.
  Many English texts are shorter, so compare older translations with the English file
  (**Administration → Languages**).
* **Hosting platform.** New look and own stylesheet; the portal no longer loads `/static/css/bananawiki.css`
  (still served for wikis). New visitors get the light theme. Account and wiki tables are under
  **Administration → Accounts** and **Wikis**. **Import a wiki** is a button on **Wikis**.

## Upgrading from 1.7.3 to 1.7.6

This release carries the fixes of a security audit (see `AUDIT.md`). The
first start migrates the wiki database from schema 15 to 19: a new index on
canvases in the order of their lists (16), a list of the built-in
documentation pages (17, see *Deletion slowdown* below), and a list of the page
slugs that canvases' wiki-page nodes store (18), built by reading every canvas
once, which takes about a second per gigabyte of canvases, and amounts in the
shared rate-limit counters (19, for the daily Kanban and canvas budgets below).
Afterwards 1.7.3 cannot open the database, so back up first
(`sudo bananawiki backup` on a managed server) if you may want to go back.
Behaviour that changes:

* **Request bodies.** Requests other than uploads are now limited to
  `BW_MAX_CONTENT_LENGTH_BYTES` (16 MiB by default); only upload views take the
  larger upload limits, and only from a signed-in session or a valid API token.
  The proxy may keep allowing 500 MiB bodies for site imports.
* **Sign-in names** that cannot be user names (`[A-Za-z0-9_-]`, at most 50
  characters) are refused before any account is looked up.
* **Successful sign-ins** are limited to 30 per account and 200 per client
  address (IPv6: /64) in 15 minutes; further sign-ins answer 429 until the
  window moves on. Failed attempts keep their own limits.
* **Setup token.** In production `/setup` refuses a `BW_SETUP_TOKEN` shorter
  than 20 characters and allows 10 wrong tokens per network in 15 minutes.
* **Two-step verification required for administrators** now also applies to
  their API tokens: until the administrator turns it on, their tokens answer
  403 `two_step_required`.
* **Maintenance mode** now also sends anonymous visitors of a wiki in public
  mode to the maintenance page (JSON requests: 503 `maintenance`), as the
  documentation promised; sign-in pages, published custom pages and the API
  guide stay open, but non-administrators see the latter as on a private
  wiki: no page tree and no pages in a builder page's page lists.
* **Custom group invite codes.** Each custom code an owner tries counts as one
  join attempt (10 per account and 30 per network in 15 minutes), because a
  taken code tells that another group uses it; random new codes are not limited
  this way.
* **Administrators' hierarchy.** A custom role held by an account a plain
  administrator may not change (an owner, a superuser, another administrator)
  can be edited or deleted only by an owner or superuser; only they can switch
  temporary items off while a schedule waits on such an account.
* **Pages.** Deleting a category with *move* or *uncategorize* is refused when
  it holds pages hidden from or blocked for the editor; protections count
  against the editor's reservation quota; a revert by a non-administrator
  leaves a page-builder page non-public; a page pending deletion cannot become
  the home page. A rename writes at most 4 M characters of history for the
  pages it re-links (later pages get the new link without a history version).
* **Categories** nest at most 32 levels deep and a wiki holds at most 10,000;
  creating or moving a category past either bound is refused
  (`category_too_deep`, `category_too_many` in the REST API). A deeper tree is
  kept, and the navigation shows its deeper categories at the 32nd level.
  Category paths in pickers and lookups (including `category_name` from
  `/api/pages/search` and `/api/sidebar/search`) are shortened to about 160
  characters ("… / Parent / Child"). Creating the built-in guide (Admin →
  Documentation, or the onboarding wizard) on a wiki already at 10,000
  categories is refused with the same message before the current guide is
  removed; replacing an existing guide still works.
* **Replacing the built-in guide** (Admin → Documentation, or the onboarding
  wizard) no longer deletes every page of its category: it is refused, naming
  the pages, while the category holds pages the guide did not write or pages
  that are protected, checked out or pending deletion. Move those to another
  category first (the ordinary paths apply their rules).
* **Quota requests.** An account files at most 10 contribution quota requests
  and 10 reservation quota requests in 24 hours, cancelled ones included,
  whatever `quota_request_cooldown_hours` says.
* **Proposed edits.** Withdrawing a proposal drops its text and reason (the
  row stays in *My contributions* and in the account's data export, without
  them; a reviewer who opens it sees that it was withdrawn and no changes). Opening the proposal form, proposing and withdrawing are limited to
  30 times a minute per account (429 past that).
* **Account merges.** An account files at most 10 merge requests in 24
  hours, cancelled ones included; the merge page in Settings lists the 50
  newest closed requests.
* **Group chats.** An account creates at most 20 groups in 24 hours (429
  past it), groups it has since transferred or deleted included;
  `/groups` lists 100 groups a page, most recent activity first.
* **Kanban text.** Ticket and board titles, descriptions and checklist items
  drop control characters other than tabs and line breaks (when saved,
  imported or restored); board history stores snapshots as UTF-8, so the first
  change after the update adds a version even when nothing else changed.
  Any edit that grows a ticket's title, description, labels or checklist
  items in UTF-8 bytes (wider characters at the same length included), and
  any edit that adds an assignee, now counts against the 8 MB board cap.
* **Page builder.** Publishing is limited to 30 times a minute per account
  (429 `Too many saves`), as saving in the Markdown editor already was.
* **Page-builder rendering.** The Markdown blocks (text, columns, questions)
  and code blocks of one builder page together get the limits of one
  Markdown page (1,000 headings, 16 MB of HTML, 200 embedded players and
  boards, the parse work, the code highlighting allowance). The 16 MB holds
  the highlighted code and the blocks shown as source too: room for every
  block to be shown as source is set aside first, and a Markdown block that
  no longer fits is shown as escaped source (as an over-limit Markdown page
  is), a code block as plain code. The rendering of all these blocks is then
  kept in the render cache as one entry, so a builder page is not rendered
  again on every view, however short its blocks; page lists and embeds are
  still worked out for each reader.
* **Refused accounts.** Pending, denied and suspended accounts see published
  custom pages and `/api-docs` as anonymous visitors do: no page tree in the
  sidebar and no pages in a builder page's page lists.
* **Page history.** A version can be opened 30 times a minute per account,
  and a page's history list 30 times a minute;
  versions whose rendering is over 1 M characters show the source diff in
  place of the rendered diff.
* **Rendering.** A page whose HTML is over 16 MB as UTF-8 is shown as escaped
  source, as pages over 16 M characters already were; only pages that are
  mostly characters outside ASCII and expand a lot are affected. The render
  cache keeps renderings UTF-8 encoded, so every rendering fits in it.
* **Sidebar search, link picker and `GET /api/v1/search`** find nothing for a
  query without a letter or digit, as `/search` already did. Where SQLite
  lacks FTS5 they match the first 32 characters of the query, and `/search`
  the first 32 characters of each word, phrase or exclusion.
* **Kanban** boards hold at most 5,000 tickets and 8 MB of ticket text
  (assignees included); boards already larger keep working, but changes that
  would grow them are refused. A ticket has at most 20 assignees: tickets with
  more keep them until their assignees are changed, and an import or a restored
  version keeps the first 20.
* **Daily upload quota.** Kanban ticket attachments (in the browser and
  through the REST API) and the files of a board import now count against the
  per-user daily upload quota, as page attachments and canvas uploads do; past
  it, uploads answer 429 and imports are refused.
* **Assessments** keep each person's latest 20 attempts at a quiz and their
  best one; submitting again removes older attempts (points, which come from
  the best attempt, do not change). The results page lists 100 attempts a page.
* **Canvases.** The canvas list (`/canvas`) shows 100 canvases a page; only
  the first page can be reordered, and a saved order keeps at most 5000
  canvases (the first 5000 of a longer one, on its next save; the others
  follow, most recently changed first). `POST /api/v1/canvas` now draws from the
  browser's budget of 10 creations a minute per account (429 `rate_limited`,
  `Retry-After: 60`) instead of only the API's global limit.
* **Search.** A repeated word counts once and a query counts 24 words in all
  (quoted phrases included); excerpts show the first match within the first
  20,000 characters of a page, and a search still running after 5 seconds
  answers 503 with a message.
* **Page attachments.** A page holds at most 500 attachments; further uploads
  are refused with a message (the REST API answers 400 `upload_refused`) until
  some are deleted. A page that already has more keeps them all and still
  offers them in *Download all*, but its page view and editor list only the
  first 500.
* **Exports.** *Download all attachments* streams an uncompressed ZIP (at most
  two at once per process); PDF exports embed images at print resolution, up
  to 160 MP decoded and 32 MB per PDF. A PDF stops with a note after 500
  pages or 8 seconds of layout (also inside one long code block or table; a PDF cut by time is laid out again after 5 minutes), and its links point to the wiki's public
  address (`BW_BASE_URL` or **Admin → Notifications**) when one is set,
  otherwise to the address the request came to, as before.
* **REST API.** `GET /categories/<id>` pages its `pages` (`limit`, default 500,
  `offset`, `next_offset`); small categories answer as before.
* **REST API rate limit.** Calls refused for the token's scope, the account
  or a switched-off feature now count against the per-account limit, so a
  script that keeps calling outside its scope gets 429. Past the limit, the
  API call log keeps only the first 429 of each token in a minute.
* **REST API tokens.** An account may create 20 tokens in 24 hours (or its
  token limit, if higher), revoked ones and userbot keys included; past it the
  token page, `POST /tokens` (429 `too_many_tokens_today`) and issuing a new
  userbot key refuse until the day moves on. Rows of tokens revoked (and
  created) or expired more than 90 days ago are deleted by the hourly prune.
* **Password re-entry in the plugin manager and the site migration** now
  counts against the account's shared budget (10 wrong passwords in 15
  minutes, with renames and password changes); once it is spent they refuse
  even the right password until the window moves on.
* **Audit log.** The addresses of deleted accounts' entries are shown only to
  owners and superusers. An administrator impersonating someone is recorded
  downloading their data (`user.data_exported`), reading or exporting their
  conversations and groups (`chat.dm_read`, `chat.dm_exported`,
  `chat.group_read`, ...) and taking any chat action in their name
  (`chat.impersonated_action`), and changing pages in their name
  (`page.impersonated_action`, also proposed edits, contribution quota
  requests and federation sharing), Kanban boards and canvases
  (`kanban.impersonated_action`, `canvas.impersonated_action`) or their
  account and public profile (`user.impersonated_action`); impersonating a
  page's controller no longer lets an administrator edit the page or lift its protection, nor protect
  pages in the account's name. While impersonating, the conversation and
  group lists show no message previews.
* **Deletion slowdown.** With `docs_bypass_deletion_slowdown`, only the pages
  the documentation installer wrote skip the grace period; a page is no longer
  taken for one because of its history. The migration lists the pages of the
  guide already installed.
* **Hosting platforms.**
  * Platform backups use the new `BWBACKUP2` format (encrypted in
    authenticated 1 MiB segments, no size ceiling). 1.7.3 and earlier cannot
    restore them; `BWBACKUP1` backups still restore. Keep a backup made before
    the update if you may go back.
  * The admin dashboard warns while the tenant host firewall table is missing
    or not checked since the server started (`sudo bananawiki status` checks it).
  * Successful portal sign-ins are limited to 30 per account and 200 per
    client address (IPv6: /64) in 15 minutes, as on the wiki; further sign-ins
    answer 429 until the window moves on.
  * A wiki files at most 10 requests per feature, an account at most 10 merge
    requests and a wiki at most 10 ownership offers in 24 hours, cancelled
    ones included. The wiki pages list the latest 20 feature requests (and
    every waiting one).
  * Of the 15 emails one address receives in 24 hours, at most 5 may be
    notices other accounts caused (being added to a wiki, being offered one);
    further ones are not sent, though the addition or offer still happens.
    Password resets, user-name reminders and the *password changed* and
    *address changed* notices no longer count towards the 15 and are never
    held back by other mail; they keep their own caps (3 resets and 3
    reminders, 5 of each notice).
  * *Sign out other devices* also ends this device's platform sign-in sessions
    on wikis; the owner of a suspended wiki can no longer transfer it, change
    collaborators or domains; transfers are refused or cancelled around
    suspension and deletion.
  * Platform sign-in is no longer limited per wiki address: a wiki's code
    exchanges are never refused while its credentials are right (only wrong
    credentials, unknown tokens and refused codes are counted), and its other
    sign-in calls share a ceiling of `HOSTING_OAUTH_CLIENT_RATE` (600 a
    minute). Malformed requests to these endpoints count like wrong
    credentials (30 a minute per network), and their bodies are limited to
    64 KiB. Wikis of earlier releases need no change.
  * While platform sign-in is off, its server-to-server endpoints count
    against the portal's global per-network limit. A wiki that unlinks and
    links the same account again is logged once a day per account and wiki.
  * An account creates at most 20 portal API tokens in 24 hours (revoked ones
    included); rows of tokens revoked or expired over 90 days ago are deleted.
    One wiki is paused, resumed or restarted by non-administrators at most 6
    times a minute and 100 times a day (API: 429; pages: an error message);
    resuming is limited per minute only, and a factory reset (which stops and
    starts the wiki) or switching a running wiki between easy (BM) and full
    mode (which restarts it) counts as one change. Switching a paused wiki's
    mode counts too, and resetting a wiki's administrator password is limited
    to 3 times a minute and 20 times a day per wiki (administrators exempt;
    the owner has that budget to themselves, collaborators share another).
  * **Admin → the wiki → Download** is a button (a POST with the form's CSRF
    token) and is counted, at most 10 a minute; a link or a bookmark to
    `/admin/instances/<id>/download` now opens the wiki's page instead of
    building an archive.
  * Portal request bodies are limited to 2 MiB, except the administrator's
    own archive import and platform restore uploads (32 MiB, or the chunk
    size plus 1 MiB when larger).
  * A wiki changing owner (a transfer, **Move now**) signs the previous owner
    out of it and disconnects their portal account from the wiki account they
    connected, and resetting a wiki's administrator password disconnects that
    account from platform sign-in: whoever had connected it connects again
    with the wiki password.
  * Accepting an ownership offer removes the wiki's other collaborators,
    except those the recipient ticks on the offer (each named with their
    access); a recipient who wants to keep the team ticks them, or adds them
    again afterwards. A client that posts the accept form itself keeps
    collaborators only by sending their `keep` values.
  * A custom domain's **Verify** counts against the wiki's 6 DNS checks a
    minute, with **Check DNS now** and the page's own checks, and the lookups
    of one verification share a 6-second deadline (a slow nameserver now gives
    "DNS not ready yet" instead of a long wait).
  * A wiki its owner terminated keeps one of the owner's
    `MAX_INSTANCES_PER_ACCOUNT` places while its data is kept for the grace
    period (not while an administrator pauses the countdown). The owner frees
    it at once with **Delete data now** on the wiki's page, shown whether or
    not owners may download terminated wikis; the wiki can then no longer be
    restored. The kept data also counts towards the platform's storage limit,
    and an account may create at most twice as many wikis in 24 hours as it
    may hold (administrators exempt), counting the wikis it created and then
    gave to another account. Such wikis, and those of a deleted account while
    their data is kept, also count towards the platform's *Maximum wikis* and
    the new accounts' share: a platform near its limit may refuse new wikis
    until the grace period of those ends or an administrator deletes them.
    `instance terminate` on the command line now records an administrator's
    termination (reason `admin`, "Terminated by an administrator"), as the
    administration pages do, so it frees the owner's place.
  * When the portal proxies a wiki itself (a wiki host without its own
    route), a request that finds no free slot waits only in one of four
    waiting places per worker (three per wiki), each with a thread of its own
    (`hosting/gunicorn.conf.py` now runs `HOSTING_THREADS` + 8 threads);
    beyond that it gets the "busy" page at once. These requests are limited
    to 600 a minute per client network and worker (429 past that). A worker
    that Gunicorn retires (`max_requests`, a restart) cuts off the wiki
    requests it is proxying instead of waiting for them.
  * In port and onion mode the wikis of an account that is suspended,
    denied or scheduled for deletion (and expired wikis) now have their
    containers stopped, as subdomain mode already took them offline through
    routing; their status stays *running* and the next maintenance pass
    starts them once the account may be served again (meanwhile restarting
    such a wiki is refused). A paused (or so held)
    wiki's account list and analytics share a budget of 100 a day per wiki. A wiki
    adds collaborators or widens their access at most 100 times and claims
    at most 20 custom domains in 24 hours; removals are never refused.
* **GPU speech server (contrib).** A client must send a whole request within
  `TTS_REQUEST_TIMEOUT` (10 s), and one address may hold at most
  `TTS_MAX_CONNECTIONS_PER_CLIENT` (8) connections; raise it when many wikis
  reach the server through one address. One hosted wiki's token may have
  `TTS_MAX_BUSY_PER_TENANT` (2) requests in progress (further ones get 429,
  which the wiki postpones), waiting wikis take turns on the GPU, and request
  log lines now carry `tenant=<wiki id>` (or `operator`, `-`) after the
  address: adjust log parsers.
* **Backups and rollback packages** store hard-linked files as separate copies;
  packages written by earlier releases still restore.
* **Large responses** (files, exports, bodies over 64 KiB) have their own
  threads: each Gunicorn worker now runs `BW_THREADS` plus
  `BW_DOWNLOAD_THREADS` (8) threads, writes at most `BW_DOWNLOAD_THREADS`
  large responses at once and one account or network at most a quarter of
  them (two by default); further ones are answered 503 or 429 with
  `Retry-After: 5`, exports before they are built. The hosting portal's
  workers run four more threads for its downloads, one per account; hosted
  wikis run eight (`BW_DOWNLOAD_THREADS=8`, 12 threads with their own 4); the
  desktop launcher serves with 12 threads, 8 of them for downloads.
* **Keep-alive.** The wiki's and the portal's Gunicorn settings (and the
  desktop launcher's) answer one request per connection (`keepalive = 0`,
  previously 2) and close connections without waiting for the client. A
  service command or `GUNICORN_CMD_ARGS` that sets `--keep-alive` brings the
  old behaviour back; remove it.
* **Desktop launcher.** With the gunicorn backend the wiki process no longer
  starts in the data folder and no longer reads a `gunicorn.conf.py` there;
  settings belong on the `serve` command line.
* **Logs.** Text logs and the warnings of `sudo bananawiki` write control
  characters in messages escaped (`\x1b`, `\x07`, `\u202e`): a tool that
  matched them raw must match the escaped text. A line feed in a text log
  message is written as `\n` (a traceback keeps its lines), and JSON logs
  escape C1 controls and Unicode bidirectional overrides as `\u009b`, `\u202e`.
* **Kanban history** is coarser for boards between about 35 KB and 1 MB of
  ticket text: such a board gets a new history entry at most once in a time
  proportional to its size (half a minute at 512 KB, a minute at 1 MB); the
  changes in between are part of the next entry.
* **Daily Kanban budget.** Each account adds at most 128 MB of Kanban board
  history and imported board text in 24 hours, on all its boards together,
  counted to the byte (a board whose history is full costs about nothing more).
  Past that, an import is refused with a message; changes are still made and
  recorded, but the history of the board they change no longer grows: its
  oldest versions make room for the new one.
* **Daily canvas budget.** Each account adds at most 128 MB to canvases and
  their history in 24 hours, counted to the byte: content a canvas is created
  with (imports, templates, `POST /api/v1/canvas` with `data`), what edits,
  saves and restores add, and what new history entries add to a canvas's
  history. Past that, a change that makes a canvas larger is refused with a
  message and the REST API answers 429 `daily_limit`; other changes are made,
  and the canvas's oldest versions make room for their history entry.
* **Error log.** Plain administrators see network addresses in
  **Admin → Server → Error log** as `[address]`; owners and superusers still
  see them.
* **Audit log.** An administrator's changes to a member's public profile
  from the administration pages are recorded as `user.profile_moderated`.

## Upgrading from 1.7.2 to 1.7.3

### Databases

The first start migrates the wiki database from schema 12 to 15 and the
hosting portal's database from schema 7 to 11. Both migrations only add
tables, columns and indexes and take well under a second. Afterwards 1.7.2
cannot open the databases, so back up first (`sudo bananawiki backup` on a
managed server) if you may want to go back.

* Wiki 13: `platform_oauth_state` (where the wiki is in the portal's sign-out
  events). Wiki 14: `site_settings.bm_mode`, `bm_mode_env`, `bm_choices`,
  `bm_self_service` and `bm_new_accounts`, and `users.bm_mode` and `bm_self`
  (BM mode for single accounts; nobody is in it after the upgrade).
  Wiki 15: `site_settings.easter_eggs`.
* Portal 8: `hosting_oauth_grants` (remembered consent per account and wiki)
  and `hosting_oauth_signouts` (sign-out events, kept 30 days).
* Portal 9: the new email, notice and easter egg settings in
  `hosting_settings`. The current email choices carry over: *address at
  sign-up* and *accounts without an address* are worked out from
  `ask_email_new_signup`, `ask_email_existing_users` and `email_required`,
  which are still written for a downgrade but no longer read. The unique index
  `ix_accounts_active_email` becomes the plain index `ix_accounts_email`: one
  account per address is now enforced by the portal, and stays the default.
* Portal 10: `instances.is_main` and `main_since` (main wikis; none after the
  upgrade).
* Portal 11: `hosting_settings.custom_domains_policy` (`admins` by default),
  `accounts.custom_domains_allowed`, and `instance_feature_requests` rebuilt
  so owners can ask for a custom domain (rows and ids kept).

### Easy wiki becomes BM mode

`BW_EASY_WIKI=1` now starts a wiki in BM mode. Kanban boards and canvases,
which the easy wiki hid, stay available in a simpler form; the other
advanced features stay hidden until an administrator ticks them under
**Admin → BM mode** or switches them on under **Admin → Plugins**. A choice
made there holds until the operator changes `BW_EASY_WIKI` again.

### Wiki settings that moved

* The page builder is switched under **Admin → Plugins** only; its Site
  settings checkbox is gone (`page_builder_enabled` is unchanged).
  `BW_FORBID_PAGE_BUILDER` now locks it there.
* *Delete guide pages immediately* (`docs_bypass_deletion_slowdown`) is set
  under **Admin → Pending deletions**; Admin → Documentation links there.
* Signed-in people choose their language on the **Account** tab of Settings;
  the display page (**Customise**) keeps it only for visitors.

### Hosting platforms

* **Custom domains**: who may use them is a platform setting, *only
  administrators* by default; wikis an administrator allowed before keep
  their permission, and administrators' wikis always may. A custom domain is
  served only while its wiki may use one (narrowing the policy stops routing
  at once and keeps the records), and taking a wiki's own permission away
  keeps its domain when the policy or its owner's account still allows it.
* **Platform sign-in**: the first sign-in on a wiki no longer creates or links
  an account by itself. It opens a page to create a new wiki account or
  connect an existing one. The portal remembers consent per wiki and does not
  ask a wiki's owner at all.
* **Single sign-out**: hosted wikis read sign-out events from
  `<portal>/oauth/signouts`. The portal passes `BW_PLATFORM_OAUTH_SIGNOUTS_URL`
  the next time it writes a wiki's settings; until then the wiki derives the
  address from `BW_PLATFORM_OAUTH_PORTAL_BASE`, so nothing needs to be done.
* **Sign-ups**: the mode and the approval switch are one setting under
  **Settings → Sign-ups**. `POST /admin/signup-mode` and the `signup-mode`
  command change the mode only: they no longer clear the approval switch or
  approve waiting accounts. Leaving approval mode from the settings page asks
  what to do with waiting accounts.
* **Settings forms**: scripts that post the settings page directly must use
  the new section names: `save_account_communications` became `save_email` and
  `save_wiki_features`, `save_grace_period` became `save_lifetime`;
  `save_activation` became `save_signups` (the old name is still accepted).
* `/admin/attention` redirects to the *Needs your attention* card on the
  Overview; links in earlier emails keep working.
* The collaborator permission *download* is no longer offered (it never had
  an effect); stored permissions stay valid.

### Cron and `bananawiki jobs run`

`bananawiki jobs run` without a name now runs only the jobs that are due,
respecting their intervals and leases, instead of every job. Installations
with `BW_BACKGROUND_JOBS=0` should call it every minute rather than every five,
so the one-minute jobs keep their pace. `bananawiki jobs run NAME` still runs
that job at once.

## Upgrading from 1.7.1 to 1.7.2

There is no database migration. Only hosting platforms need to act:

### Hosting platforms: certificates

`sudo bananawiki update` rewrites the Caddyfile: the header timeout becomes 60
seconds and certificates come from Let's Encrypt only, without the TLS-ALPN
challenge. Port 80 must reach Caddy. Behind Cloudflare, either use
`sudo bananawiki proxy --tls cloudflare-dns` (one wildcard certificate, no
issuance when a wiki is created) or keep `acme` mode with "Always Use HTTPS"
off, or a rule that skips `/.well-known/acme-challenge/`. A DNS-only setup
needs a wildcard A or AAAA record for the platform's domain. If a new wiki
still has no certificate, `journalctl -u caddy` shows why (`rateLimited`,
a failed challenge) and the portal log says which names were refused.

## Upgrading from 1.7.0 to 1.7.1

1.7.1 updates a 1.7.0 installation in place. The first start migrates the
wiki database from schema 11 to 12 (a new index on page history, a repair of
stored idempotency tokens and the new default colours). The time grows with
the page history: a wiki with 55,000 revisions takes about half a second.

### Before updating to 1.7.1

1. Back up. On a managed server run `sudo bananawiki backup` (the update also
   writes its own package). Otherwise stop the wiki and copy the instance
   directory, the upload folders and the secret key. You need this copy to go
   back to 1.7.0.
2. Managed servers: every backup and update now prunes `remote-*` packages
   (kept after a failed encrypted Git backup) and `before-restore-*` packages,
   keeping the newest `--keep-backups` of each (3 by default). Copy the ones
   you want to keep elsewhere, or rename them (for example to `manual-...`).
3. Managed servers: check free space. The pre-update snapshot now reserves
   room for a second copy of every database, each hosted wiki's included,
   because a rollback copies databases back. Uploads are linked and need no
   extra room. A nearly full server can refuse an update that 1.7.0 would
   have started.
4. Image builds (the Docker images and the hosting tenant image) need HTTPS
   access to `snapshot.debian.org` as well as `deb.debian.org`.

Then update the usual way (`sudo bananawiki update` on a managed server).

### Changes to check in 1.7.1

Wikis:

* The default colours are now yellow on charcoal. A theme (dark or light)
  whose six colours were all still the old blue defaults takes the new ones;
  a theme with any colour chosen in **Admin → Appearance** keeps all of its
  colours.
* Administrators change their own password in **Settings**, which asks for
  the current password; **Admin → Users** links there for their own account.
* The in-app JSON endpoints (not `/api/v1`) return a readable sentence in
  `error` when maintenance or the account's state refuses a request. The
  machine token is in a new `code` field (`maintenance`, `suspended`,
  `pending`, `denied`, `account_step_required`): scripts must read `code`.
* An automatic badge that an administrator revoked is not awarded again. To
  let members earn it again, revoke it with **Delete the award instead of
  marking it revoked**.
* The REST API audit log returns `ip_address: null` and `ip_hidden: true`
  for accounts the caller may not manage.
* Changing the read-aloud GPU server's scheme, host or port clears its saved
  token, and changing the SMTP server name clears the SMTP password: enter
  them again in the same form.
* GPU speech server (`contrib/tts-gpu-server`): copy the new `server.py` to
  the GPU machine and restart `bananawiki-tts-gpu`. No configuration changes.
* `bananawiki import` into a new or empty instance directory uses the
  export's `.secret_key` when `SECRET_KEY` is unset. A `SECRET_KEY` you set
  must match the old server's, or two-step verification and API tokens stop
  working.

Desktop app:

* Third-party plugins (for example from a 1.4 installation) stay installed
  but do not load until you add `"allow_plugins": true` to the launcher's
  `desktop.json` (in `%APPDATA%\BananaWiki`,
  `~/Library/Application Support/BananaWiki` or `~/.config/bananawiki`) or
  run `BananaWiki serve --data-dir DIR --allow-plugins`.
* Backups no longer include `plugins/`. Restoring an older archive skips its
  `plugins/` folder, switches off the third-party plugins the restored
  database had enabled, and moves the plugins installed before the restore
  to `previous/<time>/`.
* Building the app installs from the hash-checked locks; see
  [docs/desktop.md](docs/desktop.md).

Managed servers:

* `backups configure` with a different recovery key than the one the server
  holds needs `--replace-key`; scripts that rotate keys must add it.
  `--key-file` is optional when the server already holds the key.
* `backups restore` holds the backup lock throughout, so a scheduled
  `backups run` that starts meanwhile fails and keeps its local package.
* `backups run` needs four times the package size plus 144 MiB free in
  `config/remote-backup` and checks this before uploading.

Hosting platforms:

* Lifting an account suspension with its wikis (**Reactivate**, or
  `hosting-admin account unsuspend --also-instances`) restarts only the
  wikis whose latest suspension came from the account. Wikis suspended by
  the 1.7.0 command `account suspend --also-instances` carry the duration
  (for example `24h`) as their label instead of `account`, so they stay
  suspended: reactivate them on their own pages.
* Wikis that a timed account suspension took offline under 1.7.0 were
  suspended with no end date. If the account suspension has ended or was
  lifted and those wikis are still suspended, reactivate each one from its
  own page. From 1.7.1 such wikis come back when the account suspension ends
  or is lifted, unless they are offline because of storage.
* Saving or disabling the instance URL suffix is refused while a wiki would
  lose its address: rename the listed wikis first. Where the suffix is
  already disabled and an apex wiki and a hosted wiki share a name, the apex
  wiki answers at that address; rename one of the two.
* Platform backups include each wiki's plugin quarantine
  (`platform_state/<instance id>/plugin_quarantine`). Restoring with 1.7.0 or
  earlier ignores it.
* Under hard quotas, a restore requests the agent's ceiling for
  administrators', apex and unlimited wikis, as a normal start does, so on a
  small XFS volume it can be refused for lack of capacity.
* With `SUBDOMAIN_MAX_LENGTH` above 42, restoring a wiki terminated from now
  on brings it back under the first 42 characters of its name.
* New JSON output fields: `storage_held` in `account unsuspend
  --also-instances`, `two_step_off` in `instance duplicate` and
  `instance import-archive`. Third-party runtime implementations must return
  the list of names from `import_archive` and `duplicate`.

### Going back to 1.7.0

1.7.0 refuses a schema-12 database, so going back means restoring the data
from before the update. Changes made after the update are lost. 1.7.0 also
refuses whole-site archives exported from 1.7.1.

* Managed: `sudo bananawiki rollback` restores the package written before the
  update.
* Checkout: stop the wiki, `git checkout v1.7.0`, reinstall
  `requirements.lock`, replace `bananawiki.db` with the newest
  `<instance>/backups/pre-upgrade-v11-<time>.db`, delete `bananawiki.db-wal`
  and `bananawiki.db-shm`, then start the wiki.
* Docker and desktop: restore the backup from step 1.

## Upgrading from 1.6 to 1.7

1.7 upgrades a 1.6 installation in place: same database, files, secret key,
environment variables and URLs. Accounts, passwords, sessions, API tokens and
content survive. The first start migrates the databases.

### Before you update

1. Managed servers: check the update source with
   `sudo bananawiki source show`. Servers installed with the old default
   follow `https://github.com/OverloadedTech/BananaWiki.git`, which no longer
   exists, and every update fails with "Git ls-remote failed. Check
   repository access, credentials and the branch." Switch first (the 1.6
   controller accepts this):

   ```sh
   sudo bananawiki source set --repo https://github.com/BananaSuite/BananaWiki.git --branch main
   ```

   The next update also points the wiki's source link (`BW_SOURCE_URL`) at
   the new repository, unless you changed that link by hand.
2. Back up data and secret key: `sudo bananawiki backup` on a managed server;
   otherwise stop the wiki and copy the instance directory, the upload
   folders and the secret key. The first start also writes
   `<instance>/backups/pre-upgrade-v<old>-<time>.db` before migrating (hosted
   wikis do not; the platform's update package covers them).
3. Keep the secret key. Two-step verification secrets are derived from it:
   with a different key, accounts that use two-step verification cannot pass
   the code step until reset with `bananawiki reset-two-step NAME`.
4. If the wiki runs plugins you uploaded, set `BW_ALLOW_EXTERNAL_PLUGINS=1`
   to keep them (see [Accounts, content and plugins](#accounts-content-and-plugins)).
5. Upgrade the read-aloud worker together with the web application: a worker
   of an earlier release cannot open the new database. Upgrade the contrib
   GPU speech server too.
6. Managed servers with more than about 76,000 files in `data/`: 1.6
   controllers fail every backup and update of such an installation, so run
   this one update with the 1.7 controller from a checkout (see
   [Updating with a controller from before 1.7](#updating-with-a-controller-from-before-17)).
   Packages now hold up to `BANANA_PACKAGE_MAX_FILES` files (default
   1,000,000).
7. Hosting platforms:
   * Check which controller will run the update: `sudo bananawiki preflight`
     prints a line of JSON from a 1.7 controller and "invalid choice:
     'preflight'" from an earlier one. An earlier controller stops the wikis
     before anything can refuse the update: read
     [Updating with a controller from before 1.7](#updating-with-a-controller-from-before-17)
     first.
   * Install Docker's BuildKit component: `docker buildx version` must
     answer. Install `docker-buildx` (Debian or Ubuntu `docker.io`) or
     `docker-buildx-plugin` (Docker CE). Without it a 1.7 controller refuses
     the update; an earlier one fails while building the image ("the --mount
     option requires BuildKit"), records the commit as failed and leaves the
     wikis running.
   * Wiki storage: nothing has to change. Any storage works; on XFS mounted
     with `prjquota` every wiki also gets hard limits (see
     [Wiki storage and hard quotas](#wiki-storage-and-hard-quotas)). Without
     hard quotas, wikis without a plan (the apex wiki, administrators' wikis)
     are now held to `HOSTING_AGENT_MAX_STORAGE_BYTES` (10 GiB), and one
     already above it accepts no more uploads. Check their size with
     `sudo du -sh /opt/bananawiki/data/instances/*` and raise the variable in
     `config/app.env` if needed.
   * Do not update an arm64 hosting server: hosting runs only on Linux
     x86_64, and the update would be rolled back.
   * In port or onion mode (no domain, or `BASE_DOMAIN` empty, an IP address
     or `localhost`), remove `HOSTING_ALLOW_TENANT_PLUGINS=1` from
     `config/app.env` or set it to `0`. Otherwise the portal refuses to
     start: a 1.7 controller refuses the update, an earlier one rolls it back
     and records the commit as failed (fix the setting, then run
     `update --retry-failed`).
   * The kernel must have IPv6: `ls /proc/sys/net/ipv6` must list files. Wiki
     containers set IPv6 sysctls that Docker cannot set on a host booted with
     `ipv6.disable=1`, so no wiki would start. Remove that option and reboot;
     to keep IPv6 off on the host, set `net.ipv6.conf.all.disable_ipv6=1`
     instead.
   * Under hard quotas, a wiki above its plan, the 10 GiB ceiling or 100,000
     files still starts: it is held at what it holds plus 64 MiB and 1,024
     files, and its owner is emailed. Raise its plan or have the owner delete
     files. A wiki with more than 200,000 files needs
     `HOSTING_AGENT_MAX_INODES` raised before the update. If the plans add up
     to more than the volume holds, see [docs/hosting.md](docs/hosting.md).
   * Wikis suspended by the automatic storage protection reopen at the first
     maintenance pass if they fit within their limit. Suspend again, with a
     reason of your own, any that must stay closed.
   * The Docker registry, the Debian mirror and PyPI must be reachable:
     every update rebuilds the tenant image.

### After you update

* Managed servers: switch to release tags and signed updates once the
  version you want is tagged:
  `sudo bananawiki source set --track tags --require-signatures ALLOWED_SIGNERS`
  (`source check` shows what an update would deploy). See
  [signed releases](docs/operations.md#signed-releases).
* Hosting: load the host firewall with
  `sudo bananawiki firewall | sudo nft -f -`, and make it persistent from a
  saved copy of that output, not from the shipped
  `deploy/nftables/bananawiki-tenants.nft` (its resolver set is empty, so
  wikis on a host with a LAN resolver would get no DNS). Tenant bridges are
  now named `bwt…`: review hand-written rules that matched `br+`.
* Hosting: check `tenant_storage` in `sudo bananawiki status`. Right after an
  update by an older controller it reads false until this release's units are
  installed (`units_current: true`). If `hard_quotas` is false, decide whether
  the portal's storage checks are enough or move the storage to XFS. To have
  wikis refused rather than run without hard quotas, run
  `sudo bananawiki config set tenant-quotas required`.
* Hosting: the portal restarts `BW_HOSTING_RECOVERY_MAX_WORKERS` wikis at once
  (default 2; 1.6 used 4). Set it to 4 in `config/app.env` to keep the 1.6
  speed.
* Hosting: wikis still expire after `INSTANCE_DURATION_DAYS` (14). For
  production wikis turn on **Owners may renew their wikis** (Admin →
  Settings) or set `INSTANCE_DURATION_DAYS=0`.
* Two-step verification is off for everyone. Once your administrators have
  set it up (**Settings → Two-step verification**), an owner or superuser who
  uses it can turn on **Admin → Site settings → Security → Require two-step
  verification for administrators**.

### Updating with a controller from before 1.7

`sudo bananawiki update` runs the controller of the installed release. A 1.6
controller does not check BuildKit, does not run 1.7's preflight and may not
check the wiki storage. It stops the wikis, switches to 1.7, writes its own
older systemd units and waits up to its readiness timeout
(`waves × (2 × INSTANCE_STARTUP_TIMEOUT_SECONDS + 120)` seconds, 360 s for
two wikis) before it rolls everything back.

With BuildKit installed and `BW_HOSTING_TENANT_QUOTAS` unset, `auto` or
`off`, 1.7 starts under such a controller on any storage, without hard
quotas. Then:

1. Run `sudo bananawiki update` again (or `sudo bananawiki restart`). The 1.7
   controller installs its own units, and on XFS with `prjquota` the
   maintenance service restarts each wiki once to put it under quota.
2. If the services do not become ready under those units, the previous units
   are put back, `status` shows `failed_convergence` and automatic updates do
   not retry. Read the services' journal, fix the cause, and run `update` or
   `restart` again.

A release installed by the older controller keeps the dependencies it
installed from `requirements.txt`, without hash checks, until the next
release.

For production, and always with `BW_HOSTING_TENANT_QUOTAS=required`, run this
one update with the 1.7 controller from a checkout instead. It checks Docker,
BuildKit and the storage and runs the preflight before it stops anything:

```sh
git clone --branch BRANCH_OR_TAG SOURCE_URL /root/bananawiki-update   # a 1.7 checkout of your update source
sudo /root/bananawiki-update/banana --root /opt/bananawiki preflight   # one line of JSON, "ok": true
sudo /root/bananawiki-update/banana --root /opt/bananawiki update
```

It deploys what the installed configuration selects (`source show`), not the
checkout, so switch the update source first (step 1 of
[Before you update](#before-you-update)). Later updates use the installed
controller.

If an older controller already tried and rolled back:

* The commit is recorded in `config/failed-revision.json`. Automatic runs
  skip it but try every newer commit, stopping the wikis each time. Keep
  automatic updates off (`sudo bananawiki updates disable`) until an update
  succeeds. A manual `update` retries the failed commit at once, so fix the
  cause first.
* With large wikis, raise `INSTANCE_STARTUP_TIMEOUT_SECONDS` (30-600) in
  `config/app.env` first: each wiki migrates its database at its first 1.7
  start, and an older controller rolls the whole platform back when one wiki
  is late.
* The other items of [Before you update](#before-you-update) still apply.

### Wiki storage and hard quotas

XFS is not required. With the wiki storage (`INSTANCES_DIR`, by default
`/opt/bananawiki/data/instances`) on XFS mounted with `prjquota`, the kernel
also holds every wiki to its plan, capped at `HOSTING_AGENT_MAX_STORAGE_BYTES`
(10 GiB) and `HOSTING_AGENT_MAX_INODES` files, so no wiki can fill the disk.
Without hard quotas the application checks each wiki's uploads and the
portal suspends a wiki above 110% of its plan every 5 minutes; that is enough
where every wiki belongs to the same people. Do not combine it with
`HOSTING_ALLOW_TENANT_PLUGINS=1`. The `auto`, `required` and `off` modes of
`BW_HOSTING_TENANT_QUOTAS` are described in
[hard storage quotas](docs/operations.md#hard-storage-quotas-hosting).

```sh
findmnt -no SOURCE,FSTYPE,OPTIONS --target /opt/bananawiki/data/instances   # xfs ... prjquota
sudo bananawiki status                           # tenant_storage
sudo bananawiki config get tenant-quotas
sudo bananawiki config set tenant-quotas auto    # or required, off
```

#### Moving the wiki storage to XFS on an attached block volume

Project quotas are enabled at mount time, so the root filesystem usually
cannot provide them. Put the whole installation directory on a dedicated XFS
filesystem: the managed restore renames `data/`, so mount the installation
directory itself, not `data/` or `data/instances/`. A block volume, a spare
disk or an unused partition all work.

1. Check the space used with `sudo du -sh /opt/bananawiki`. Provide a device
   of at least twice that size plus room to grow (update snapshots are staged
   on it). If your provider attaches a block volume, do not let it mount the
   volume automatically.
2. Find the device with `lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS` (below
   `DEVICE`, such as `/dev/sdb`). Unless it already holds an empty XFS
   filesystem, run `sudo mkfs.xfs DEVICE`. This erases the device: check the
   name twice. Note its UUID with `sudo blkid -s UUID -o value DEVICE`.
3. Mount it and check:
   `sudo mkdir -m 700 /mnt/bananawiki-xfs && sudo mount -o prjquota DEVICE /mnt/bananawiki-xfs`,
   then `findmnt -no FSTYPE,OPTIONS /mnt/bananawiki-xfs` shows `xfs` and
   `prjquota`.
4. Stop the platform: `sudo bananawiki updates disable`,
   `sudo bananawiki backup` (keep a copy of the package off the server), then
   `sudo bananawiki stop`.
5. Copy everything: `sudo rsync -aHAX --numeric-ids /opt/bananawiki/ /mnt/bananawiki-xfs/`.
6. Swap: `sudo umount /mnt/bananawiki-xfs`,
   `sudo mv /opt/bananawiki /opt/bananawiki.before-xfs`,
   `sudo mkdir /opt/bananawiki`, then add
   `UUID=UUID /opt/bananawiki xfs defaults,prjquota,nofail 0 0` to
   `/etc/fstab`, run `sudo systemctl daemon-reload && sudo mount /opt/bananawiki`
   and check `findmnt -no FSTYPE,OPTIONS /opt/bananawiki` shows `prjquota`
   (a `remount` cannot add it).
7. `sudo bananawiki config get tenant-quotas` shows `hard_quotas: true` (if
   the agent still runs under an older controller's units, run
   `sudo bananawiki restart` first). Optionally run
   `sudo bananawiki config set tenant-quotas required`. Then
   `sudo bananawiki start`. Each wiki is put under quota as it starts; raise
   `HOSTING_AGENT_MAX_INODES` first for wikis with more than 200,000 files.
8. Re-enable automatic updates if you use them, and delete
   `/opt/bananawiki.before-xfs` once everything works.

To undo the move while `/opt/bananawiki.before-xfs` still exists:

1. `sudo bananawiki stop`, `sudo umount /opt/bananawiki`, and remove the line
   from `/etc/fstab`.
2. `sudo rmdir /opt/bananawiki && sudo mv /opt/bananawiki.before-xfs /opt/bananawiki`,
   then `sudo systemctl daemon-reload` and `sudo bananawiki start`.
3. The wikis start without hard quotas and the platform warns that they are
   no longer available. Run `sudo bananawiki config set tenant-quotas off` to
   turn the warning into a notice.
4. Re-enable automatic updates (`sudo bananawiki updates enable` with your
   usual options).

Changes made to the wikis after step 5 stay on the XFS filesystem.

A custom `INSTANCES_DIR` outside the installation also needs a reviewed
`ReadWritePaths` override for the agent unit (see
[docs/hosting.md](docs/hosting.md)).

### What changes in the databases

Each migration runs once, in its own transaction. If one fails, nothing is
changed, the application does not start and the log names the problem.

* Wiki database, schema 4 (1.6.0) to 11. Schema 6 grants `page.view_all` and
  `category.view_all` to every saved permission set, because both are now
  enforced. The other steps add tables and columns that start empty or off.
* Hosting database, version 3 to 7. A new wiki stays "Creating" until
  provisioning finishes; a failed creation is never started, so terminate it
  and create it again. A stored denied-account deletion delay of 0 becomes
  one day; to delete denied accounts at once, save 0 days, 0 hours and 0
  minutes again in **Admin → Settings → Approval**.

### Managed servers

* `updates enable` refuses without `--require-signatures ALLOWED_SIGNERS`
  unless `--allow-unsigned` is given. Automatic updates enabled before 1.7
  keep running, and `status` warns while they deploy unsigned revisions. Let
  only maintainers create `v*` tags on the update source.
* Releases install `requirements.lock` and `requirements-build.lock` with
  `--require-hashes --only-binary=:all:`. A release without both locks is
  refused unless you pass `--allow-unpinned` to `update`, `restore`,
  `rollback` or `backups restore`.
* A restore deploys only a release this server prepared or can build from its
  update source. Otherwise confirm the revision with
  `--trust-source REVISION`; scripts that move servers must pass it. With
  signed revisions required, run `source set --clear-signatures` first to
  restore an old unsigned package.
* After restoring a package without `config/repo.allowed_signers`, recover
  the trust file and run `source set --require-signatures FILE` before
  updating.
* Updates prune old `before-update-*` packages, releases and tenant images
  (keep count: `updates enable --keep-backups`).

### Accounts, content and plugins

* Over HTTPS the session cookie is named `__Host-<name>` (for example
  `__Host-bw_session`). Sessions move to it on their own; tools that read
  the cookie by name must use the new name.
* Two-step verification is off for every account. An owner or superuser
  resets it for a user who lost their codes in **Admin → Users**, or run
  `bananawiki reset-two-step NAME` (with `sudo` on a managed server; the
  portal's "Reset admin password" on a hosting platform).
* Only owners and superusers change administrators, export or import the
  whole site, and switch off the audit log. A site import turns off two-step
  verification for accounts set up under another secret key.
* The daily automatic sign-out (**Admin → Sessions**) no longer signs out
  administrators; use **Sign everyone out** as an owner or superuser.
* Third-party plugins are off by default, and only the owner and superusers
  install, update or enable one. An installation that already has plugins
  keeps them while `BW_ALLOW_EXTERNAL_PLUGINS` is unset and logs a warning at
  every start: set it to `1` to keep them, or `0` to turn them off.
* Page style attributes with negative margins, `vw`/`vh`, `calc()`, `var()`,
  `!important`, or lengths above 4000px, 100% or 250em are dropped when
  rendered.
* A heading called Main, Sidebar or Attachments gets the anchor `#main_1`,
  `#sidebar_1` or `#attachments_1`.
* A wiki that sets `BW_TTS_REMOTE_GPU_AUTH_TOKEN` in the environment must set
  `BW_TTS_REMOTE_GPU_URL` there too. Hosting platforms give each wiki its own
  GPU speech token, which needs the 1.7 GPU speech server: upgrade it first,
  or set `HOSTING_TTS_GPU_TENANT_TOKENS=0` until you do.
* A response is abandoned once a write to the client has waited
  `BW_WRITE_TIMEOUT` seconds (`HOSTING_WRITE_TIMEOUT` for the portal; default
  300, `0` waits forever). Raise it to serve very slow links.

### REST API changes

Scripts may need changes for these (see [docs/api.md](docs/api.md)):

* Changing your own password through `PUT /users/<id>` needs
  `current_password`. New passwords may be refused with `password_common` or
  `password_personal`.
* POSTs to `/admin/bulk/*` require `confirm_text=DELETE` (or the
  interface-language word, `ELIMINA` in Italian).
* Tokens created through `POST /tokens` are revoked with the token that
  issued them and cannot request the `tokens` or `userbot` scope.
* `POST /api/preview` and `POST /api/code/highlight` answer 403 below the
  editor role.
* `DELETE /api/v1/categories/<id>?page_action=delete` needs the `pages` write
  scope. Token expiries are at most 10 years ahead.
* JSON with non-finite numbers, unpaired surrogates or more than 64 nesting
  levels is refused (400). `Idempotency-Key` replays may answer 409
  `idempotency_replay_unavailable`.

### Hosting platform changes

* A few wikis that do not start under a new release (at most one in ten) are
  stopped and reported as `isolated_tenants` while the rest keep it; they
  stay stopped until started from the portal. With
  `HOSTING_ALLOW_TENANT_PLUGINS=1`, a wiki whose own plugins fail is first
  retried with them quarantined (`quarantined_tenants`). Set
  `BANANA_UPDATE_UNREADY_WIKIS=rollback` to roll back instead. See
  [operations](docs/operations.md#managed-servers).
* Under hard quotas, snapshots staged on the wikis' XFS volume must leave
  every wiki's unused limit plus `HOSTING_AGENT_STORAGE_RESERVE_BYTES` free.
  Put `backups/` on another filesystem if that volume is tight.
* Storage suspensions end by themselves once a wiki fits within its limit.
  Suspensions made by an administrator are never lifted automatically.
* Hosted third-party plugins need `HOSTING_ALLOW_TENANT_PLUGINS=1` (off by
  default, subdomain mode only). Every wiki runs as the portal's service UID;
  see [docs/hosting.md](docs/hosting.md) for what that means for plugins.
* Unapproved self-service accounts younger than `HOSTING_NEW_ACCOUNT_DAYS`
  (7) may hold one wiki. Invite-code sign-ups count as new: approve them, or
  set `HOSTING_NEW_ACCOUNT_DAYS=0`.
* `HOSTING_EMAIL_DAILY_LIMIT` is one rolling 24-hour budget shared by every
  worker, with 20% kept for account recovery. Raise it if you relied on each
  worker counting its own.
* `HOSTING_TERMS_VERSION` is the version date of the terms you publish. Set
  `HOSTING_TERMS_REQUIRED_VERSION` to the same date on the day new terms take
  effect, and every account must accept them before using the portal. Code
  that exempts named gates must add `'terms'`. Your own legal pages go in
  `HOSTING_TERMS_URL` and `HOSTING_PRIVACY_URL` (see
  [docs/hosting.md](docs/hosting.md#help-centre-and-legal-pages)).
* The maintenance service deletes `hosting_events` entries older than
  `HOSTING_EVENT_RETENTION_DAYS` (3650; 0 keeps everything).
* Wiki exports and backups fail for a wiki above its storage limit plus a
  tenth and 64 MiB. Without hard quotas, raise the plan of a wiki whose plan
  was lowered below what it holds before its next backup or download.
* Account merges done before 1.7 may have left the merged account as a
  collaborator of its own wikis. Remove those rows once against the portal
  database (`HOSTING_DATABASE_PATH`):

  ```sh
  sqlite3 hosting.db "DELETE FROM instance_collaborators WHERE (instance_id, account_id) IN (SELECT id, account_id FROM instances);"
  ```

### Container images

Both Dockerfiles use `RUN --mount`, so building needs BuildKit
(`docker buildx version` must answer; install `docker-buildx` or
`docker-buildx-plugin`). Images use Debian 13, install `requirements.lock`
and omit `pip`, `setuptools`, `wheel` and `ensurepip`: add custom
dependencies during the build. Rebuild with
`docker compose build --pull --no-cache`. Data in `/data` is kept.

### Interface

* Many labels and menus changed. Update screenshots and user instructions
  that quote them. URLs, themes and display preferences are kept.
* German is a new built-in language, on in every wiki after the update.
  Switch it off under **Admin → Languages** if you do not want it. An
  uploaded `de` file now overrides the bundled German; **Remove changes**
  deletes it. Read aloud uses German only once it is ticked under
  **Admin → Read aloud**.
* The mascot replaces the top bar logo for signed-in accounts (feature
  `mascot`). Switch it off under **Admin → Plugins**, or add `mascot` to
  `BW_MANAGED_PLUGIN_DENYLIST` (`HOSTING_TENANT_PLUGIN_DENYLIST` on a
  hosting platform). See [docs/features.md](docs/features.md#mascot).

### New and changed settings

All are optional and documented in
[docs/configuration.md](docs/configuration.md); the `BW_` and `HOSTING_` ones
are in `.env.example`.

| Setting | Default | What it does |
|---|---|---|
| `BW_ALLOW_EXTERNAL_PLUGINS` | off; on with a warning while unset if plugins are installed | Third-party plugins |
| `BW_TTS_MAX_JOB_SECONDS` | 3600 | Longest read-aloud job |
| `BW_TTS_PIPER_MEMORY_MB` | 0 (none) | Memory limit of the Piper process (Linux) |
| `BW_LOG_FORMAT`, `HOSTING_LOG_FORMAT` | text | `json` writes one JSON object per line |
| `BW_WRITE_TIMEOUT`, `HOSTING_WRITE_TIMEOUT` | 300 | Seconds a write may wait for a client that stopped reading (0: forever) |
| `BW_HOSTING_RECOVERY_MAX_WORKERS` | 2 | Wikis restarted at once after an update or a backup |
| `BANANA_PACKAGE_MAX_FILES` | 1000000 | Files a managed package may hold (`config/app.env`) |
| `BANANA_UPDATE_UNREADY_WIKIS` | `isolate` | `rollback` to roll back when any wiki fails (`config/app.env`) |
| `BW_HOSTING_TENANT_QUOTAS` | `auto` | Hard per-wiki XFS quotas (see [Wiki storage and hard quotas](#wiki-storage-and-hard-quotas)) |
| `HOSTING_AGENT_MAX_STORAGE_BYTES`, `HOSTING_AGENT_MAX_INODES` | 10 GiB, 100000 | Per-wiki ceilings |
| `HOSTING_AGENT_PROJECT_ID_START` | 1000000 | First XFS project ID |
| `HOSTING_AGENT_STORAGE_RESERVE_BYTES` | 268435456 | Space kept free when admitting wikis and staging snapshots |
| `HOSTING_ALLOW_TENANT_PLUGINS` | off | Hosted third-party plugins (subdomain mode only) |
| `HOSTING_CUSTOM_DOMAIN_ALLOW_PROXIED` | on | Accept custom domains proxied by Cloudflare |
| `HOSTING_TTS_GPU_TENANT_TOKENS` | 1 | A derived GPU speech token per wiki |
| `HOSTING_SIGNUPS_PER_IP_PER_DAY` | 10 | Accounts the sign-up form creates per address per day |
| `HOSTING_NEW_ACCOUNT_DAYS` | 7 | How long an unapproved self-service account counts as new |
| `HOSTING_NEW_ACCOUNT_MAX_INSTANCES` | 1 | Wikis a new account may hold |
| `HOSTING_NEW_ACCOUNT_SHARE_PERCENT` | 50 | Share of the platform's wiki limit all new accounts may use |
| `HOSTING_EXPIRY_WARNING_DAYS` | 3,1 | When owners are warned before a wiki expires |
| `HOSTING_EMAIL_ACCOUNT_DAILY_LIMIT` | 10 | Messages one account may cause per day |
| `HOSTING_EVENT_RETENTION_DAYS` | 3650 | Moderation log retention (0 keeps everything) |
| `HOSTING_SERVICE_NAME` | `BananaWiki Hosting` | The platform's name in its pages, emails and authenticator apps |
| `HOSTING_TERMS_URL`, `HOSTING_PRIVACY_URL` | unset | Your own terms and privacy pages, both or neither |
| `HOSTING_TERMS_URL_<LANG>`, `HOSTING_PRIVACY_URL_<LANG>` | the two above | A pair per interface language other than English (`_IT`, `_DE`) |
| `HOSTING_TERMS_VERSION` | the release's `TERMS_VERSION` | Version date of the terms you publish |
| `HOSTING_TERMS_REQUIRED_VERSION` | unset | Terms version every account must have accepted |
| `INSTANCE_DURATION_DAYS` | 14 | Accepts 0 (no expiry) |
| `TTS_SOCKET_TIMEOUT`, `TTS_MAX_CONNECTIONS` | 30, 64 | GPU speech server (contrib) connection limits |

### Going back to 1.6

1.6 refuses the newer databases, so going back means restoring the data from
before the update. Changes made after the update are lost, and HTTPS users
are signed out once.

* Managed: `sudo bananawiki rollback` restores the package written before the
  update. If the old release is no longer prepared and its revision is not
  available from the update source, confirm it with
  `--trust-source REVISION`. The 1.6 controller ignores `--track tags` and
  follows the branch again; with signatures required it needs signed
  commits, so run `source set --clear-signatures` before updating from 1.6 if
  only the tags are signed.
* Checkout: stop the wiki, check out the commit it ran before (`v1.6.0`) and
  reinstall its `requirements.txt`. Replace `bananawiki.db` with
  `<instance>/backups/pre-upgrade-v<old>-<time>.db`, where `<old>` is the
  schema of that commit (4 for 1.6.0; the log line "Database schema N will be
  upgraded" names it). Take the newest copy with that number: older ones lack
  later changes. Delete `bananawiki.db-wal` and `bananawiki.db-shm`, then
  start the wiki.
* Docker and desktop: restore the backup you took before.
* Encrypted Git backups: run `sudo bananawiki backups disable` before going
  back and `backups enable` after updating again. Otherwise 1.6 uploads
  snapshots that 1.7 then refuses to restore (see
  [operations](docs/operations.md#managed-servers-encrypted-git-backups)).

## Upgrading from 1.4

BananaWiki takes over a 1.4 installation (or any earlier 1.x release at
schema 3) in place: same database, files, secret key, environment variables
and URLs. Accounts, passwords, pages, history, sessions and API tokens
survive. A 1.4 installation upgrades straight to the current release; the
[1.6 to 1.7](#upgrading-from-16-to-17) and later sections apply too.

### Before you start

1. The database must be at schema 3, which every 1.4 release since the public
   release writes:

   ```sh
   sqlite3 /path/to/bananawiki.db 'PRAGMA user_version'     # must print 3
   ```

   If it prints `0`, start the last 1.4 release once to upgrade it to
   schema 3 first.
2. Back up. Managed servers: `sudo bananawiki backup`. Others: stop the wiki
   and copy the instance directory, the upload folders and the secret key
   (`instance/.secret_key` or your `SECRET_KEY`).
3. Keep the secret key. A different key signs everyone out and invalidates
   API tokens and encrypted settings.
4. Read the [behaviour changes](#behaviour-changes), in particular if you use
   the REST API, custom pages with scripts, or third-party plugins.

### Managed servers (`banana`)

```sh
sudo bananawiki source show      # which repository and branch the server follows
sudo bananawiki update
sudo bananawiki update           # a second time: see below
sudo bananawiki status
```

1. If `source show` gives a URL other than
   `https://github.com/BananaSuite/BananaWiki`, switch with
   `sudo bananawiki source set --repo https://github.com/BananaSuite/BananaWiki.git --branch main`.
2. The first `update` is run by the installed 1.4 updater. It fetches the new
   release, writes a `before-update-*.tar.gz` package, switches and waits for
   `/health`. If the new release is not healthy, it restores 1.4.
3. The second `update` (or `sudo bananawiki restart`) runs the new
   controller and installs its systemd units. On a hosting server this also
   installs the runtime agent (`bananawiki-agent.service`), removes the
   portal from the `docker` group, adds `BW_RUNTIME_AGENT_SOCKET` to
   `config/app.env` and routes wikis through Caddy straight to their
   containers. If the readiness checks fail, the old units, `app.env` and
   Caddyfile are put back. On a hosting server the wikis are unreachable
   between the two updates, so run the second one right away. A Caddyfile you
   wrote yourself must contain `import /var/lib/bananawiki-routes/*.caddy`
   (`update` warns until it does; see `bananawiki proxy`).
4. `status` should show `"units_current": true` (and on hosting servers
   `"runtime_agent": true`).

`config/app.env`, the update policy, source credentials and backup settings
are kept. Automatic updates upgrade the server the same way on their next run.

### Installations from a Git checkout

```sh
cd /path/to/BananaWiki
git fetch --tags
git checkout v1.7.3       # the release tag you upgrade to
python -m pip install --require-hashes --only-binary=:all: -r requirements.lock   # inside the wiki's virtual environment
sudo systemctl restart bananawiki
```

The start command is still `gunicorn -c gunicorn.conf.py wsgi:app`, and the
read-aloud worker is still `python scripts/tts_worker.py`.

| 1.4 | Now |
|---|---|
| `python -c 'import config; print(config.SETUP_TOKEN)'` | `bananawiki setup-token` |
| `python reset_password.py …` | `bananawiki reset-password NAME` |
| `./dev.sh` | `bananawiki serve` |
| `./start.sh`, `setup_wizard.py` | Gunicorn directly, or `banana install` (see [docs/deployment.md](docs/deployment.md)) |

`bananawiki` is available after `python -m pip install -e .`; otherwise use
`python -m bananawiki.cli …` from the checkout.

On the first start, for every folder whose variable is not set, the files
move from the source tree into the instance directory. Nothing is
overwritten, a file that cannot be moved is logged, and setting the variable
keeps the old location. Managed servers set every variable, so nothing moves
there.

| Files | From (1.4 default) | To | Variable |
|---|---|---|---|
| Page images, avatars | `app/static/uploads/` | `instance/uploads/` | `BW_UPLOAD_FOLDER` |
| Custom favicons (`custom_*`) | `app/static/favicons/` | `instance/favicons/` | `BW_FAVICON_UPLOAD_FOLDER` |
| Attachments | `instance/attachments/` (source tree) | `<instance>/attachments/` | `BW_ATTACHMENT_FOLDER` |
| Chat files | `instance/chat_attachments/` | `<instance>/chat_attachments/` | `BW_CHAT_ATTACHMENT_FOLDER` |
| Kanban files | `instance/kanban_attachments/` | `<instance>/kanban_attachments/` | `BW_KANBAN_ATTACHMENT_FOLDER` |
| Custom page files | `instance/custom_page_files/` | `<instance>/custom_page_files/` | `BW_CUSTOM_PAGE_FILES_FOLDER` |
| Uploaded interface languages | `translations/*.json` (other than `en`, `it`) | `<instance>/translations/` | none |

The log moves from `logs/bananawiki.log` to `<instance>/logs/bananawiki.log`
unless `BW_LOG_FILE` is set.

### Docker

Use the `Dockerfile` and `compose.yaml` (see
[docs/deployment.md](docs/deployment.md#docker-and-docker-compose)). The
image keeps its data in `/data` (`bananawiki.db`, `.secret_key`, `uploads/`,
`attachments/`, `chat_attachments/`, `kanban_attachments/`,
`custom_page_files/`, `tts/`). To move a 1.4 wiki into it, copy its files
into the volume in that layout (owned by UID 10001), or export it from the 1.4 **Admin → Site
migration** page and import the archive in the new wiki, which replaces the
new wiki's accounts. Wikis on a 1.4 hosting platform are upgraded with the
platform.

### Desktop app

Install BananaWiki Desktop and point it at the folder the 1.4 Easy
Deployment App used (the `bananawiki/` folder next to the old program). A
ZIP made with **Export All** in the old app can be restored with
**Restore…**. Third-party plugins do not load until you allow them (see
[Changes to check in 1.7.1](#changes-to-check-in-171)). See
[docs/desktop.md](docs/desktop.md).

### What happens on the first start

The database is copied to `<instance>/backups/pre-upgrade-v3-<date>-<time>.db`
(mode 0600), the data folders move as described above, and the migrations
run, each in its own transaction. Migration 3 to 4 clears references to
missing users, rewrites timestamps as UTC, and erases the secrets of retired
features (Telegram bot, feedback bot). If a migration fails, nothing is
changed and the wiki does not start; the log names the problem.

Tables of plugins that are no longer shipped are left untouched;
`bananawiki db prune-retired` drops them (back up first).

### Going back to 1.4

1.4 refuses a database at schema 4 or later, so going back means restoring
the data from before the upgrade. Changes made after the upgrade are lost.

* Managed: `sudo bananawiki rollback` restores the package the 1.4 updater
  wrote, with the 1.4 units. Run `sudo bananawiki backup` first to keep the
  current state. If the 1.4 release cannot be rebuilt, confirm its revision
  with `--trust-source REVISION`; while signed revisions are required, run
  `source set --clear-signatures` first.
* Checkout: stop the wiki, `git checkout` the 1.4 commit and reinstall its
  `requirements.txt`, replace `bananawiki.db` with
  `<instance>/backups/pre-upgrade-v3-*.db`, delete `bananawiki.db-wal` and
  `bananawiki.db-shm`, move the relocated folders back (or set the `BW_*`
  folder variables to their new locations), then start 1.4.
* Docker and desktop: restore the backup you took before.

### Behaviour changes

#### Accounts, sessions and administration

* Cookies without a server-side session (1.4 issued them to suspended users
  and through `/admin` and `/session-conflict/force`) are signed out.
* Without **remember me** the cookie ends when the browser closes.
* Only owners and superusers demote, suspend, delete or reset the password of
  administrators. The account made at `/setup` is an owner and a superuser;
  on an upgraded wiki, make sure a trusted person is one.
* Suspensions recorded before the upgrade are lifted by an owner or
  superuser.
* Sign-up approval is enforced: pending and denied accounts cannot use the
  wiki. Check **Admin → Users** for pending accounts if approval was on.
* Sign-in limits: 20 failures per address and 8 per account name in 15
  minutes.
* The setup token is accepted only in the setup form, not in the URL.
* 1.4 did not reserve former user names, so several accounts may have given
  up the same name. Releasing it from the latest one passes it to the one
  before, and the administrator is told so.

#### Permissions

* Every permission in the catalogue is enforced. Editors whose permissions
  or custom role lack `page.create`, `page.edit_all`, `page.edit_metadata`,
  `history.revert` or `category.*` lose those actions. Review **Admin →
  Custom roles** and individual permissions after the upgrade.
* Category actions need write access to the categories involved, and the page
  builder needs the right to edit the page.
* Deleting uploaded images (`/api/upload/delete`) is for administrators only.
* `page.view_all` and `category.view_all` are enforced and granted once to
  every saved permission set. To list accounts that would read nothing
  after you remove them:

  ```sql
  SELECT username FROM users u WHERE role IN ('user', 'editor')
    AND custom_role_id IS NULL
    AND EXISTS (SELECT 1 FROM user_category_access a WHERE a.user_id = u.id)
    AND NOT EXISTS (SELECT 1 FROM user_permissions p
                    WHERE p.user_id = u.id AND p.permission_key = 'page.view_all');
  ```

#### REST API

* Error bodies are `{"ok": false, "error": "…", "code": "…"}`; timestamps are
  ISO 8601 UTC (`2025-01-31T09:30:00Z`).
* Tokens are revoked when their account's password changes or is reset, and
  when the account is suspended.
* Deleting a category needs `category.delete`; changing a page's title or
  category needs `page.edit_metadata`; userbot profile updates need
  `profile.edit_own`.
* The rate limit counts all tokens of an account together.
* Maintenance mode answers 503, and accounts with a pending password change
  or onboarding get 403.
* Banana Mode and its endpoints (`/api/v1/banana-mode`, `/admin/banana…`) are
  gone; use maintenance mode.
* New: history, search, single category, `expected_revision`, paging,
  `/api/v1/openapi.json`. See [docs/api.md](docs/api.md).

#### Features

* Switching a feature off stops its background jobs and keeps its settings.
* Events such as `page.deleted` fire on every path (bulk deletions, purges,
  temporary items, federation forks), so plugins that listen see more events.
* Deleting a chat message erases its text and attachments for everyone.
* Custom pages with HTML, CSS or JavaScript run in a sandboxed document:
  their scripts cannot read the wiki's cookies or call its APIs as the
  visitor. On hosts that forbid public wikis they are for signed-in members.
* Whole-site import replaces everything, accounts included, and never writes
  code, configuration or the secret key. Under managed hosting it needs
  `BW_ALLOW_SITE_IMPORT=1`.
* Read aloud needs an account and reads pages only in enabled languages; the
  GPU server needs a token of at least 16 characters. Install
  `langdetect==1.0.9` to detect languages other than English and Italian.
  Existing read-aloud audio is kept.
* Page builder documents are saved as version 2, which 1.4 cannot open.
* Contribution approval has its own setting (`contribution_approval_enabled`,
  kept on where 1.4 had it on).
* Still images are re-encoded on upload, which removes EXIF and GPS data.
* Third-party plugins load only at start-up. 1.4 plugins run through an
  adapter; its limits are in
  [docs/plugins/README.md](docs/plugins/README.md#plugins-written-for-bananawiki-14).
* Notification email stays off until an administrator enables it in
  **Admin → Notifications**.

#### Configuration and operations

* Default `BW_LOGGING_LEVEL` is `medium`.
* No longer read: `BW_SITE_EXPORT_JSON_DB_SIZE_LIMIT_BYTES`,
  `BW_SITE_EXPORT_COMPRESS_LEVEL`, `BW_SITE_EXPORT_STORE_FILE_BYTES`,
  `BW_SITE_EXPORT_STORE_EXTENSIONS`, `BW_DB_OBSERVABILITY`,
  `BANANAWIKI_SKIP_BACKGROUND_SERVICES` (use `BW_BACKGROUND_JOBS=0`),
  `HOSTING_DEBUG`.
* New: `BW_WORKERS`, `BW_THREADS`, `BW_WORKER_TIMEOUT`, `BW_ACCESS_LOG`,
  `BW_SECURE_COOKIES`, `BW_BACKGROUND_JOBS`, `BW_ALLOW_SITE_IMPORT`, and the
  `BW_MAIL_*`, `BW_SMTP_*` and `BW_BASE_URL` mail settings, which override
  the administrator's. See [docs/configuration.md](docs/configuration.md).
* Hosting: approval emails come from the maintenance service. The 1.4 digest
  interval in hours becomes `approval_notify_interval_minutes`.
* Hosting: the portal has no Docker access (the runtime agent does that
  work), and `HOSTING_CONTAINER_IMAGE` defaults to
  `bananawiki-tenant:latest`.
* Hosting: a terminated wiki whose download was blocked in 1.4 is kept until
  an administrator resumes its deletion countdown.
* Hosting: every update rebuilds the tenant image on a freshly pulled base
  image, so the Docker registry, the Debian mirror and PyPI must be
  reachable. If only the base image pull fails, the cached base is used and
  `update` reports `image_warnings`; if the mirror or PyPI fails, the commit
  is recorded as failed until `update --retry-failed`. When the pulled base
  image changed, the FFmpeg and ACL stages are rebuilt too, which also needs
  `ffmpeg.org`, the Debian source archive and `snapshot.debian.org` (the ACL
  stage installs `libacl1` 2.4.0-1 and `tar` 1.35+dfsg-6 from a fixed
  snapshot of Debian unstable). If that rebuild fails, the build falls back
  to the previous base image, still with fresh Debian and Python packages,
  and `update` reports `image_warnings`. Only a build that fails on the
  previous base image too records the commit as failed.
* Hosting: `recover --abandon` drops an operation that cannot finish.
* Hosting runs only on Linux x86_64.

#### Removed

* Obsidian vault sync (`scripts/obsidian_sync.py`); use the REST API.
* Banana Mode.
* Joke audio conversion of chat and kanban uploads (`.mp5`/`.mp7`).
* The BananaChat installation modes of the `banana` controller (only `wiki`
  and `hosting` remain) and the shared-file manifests with BananaChat.
* `setup_wizard.py`, `dev.sh`, `start.sh`, `reset_password.py`.
* The `legacy_redirect/` daemon; use `deploy/Caddyfile.legacy-redirect`.
* The hosting portal's Arabic mirror (right-to-left) mode.
* Demo wiki spawning on the hosting portal.
* The `api_tokens` and `userbot_api_tokens` tables are no longer used (drop
  them with `bananawiki db prune-retired`).

The eight plugins retired in late 1.4 (`banana_ai`, `bw_oauth_provider`,
`file_manager`, `git_override`, `oauth_login`, `feedback`, `meetings`,
`beta_testers`) and other 1.4-only plugins are listed as retired on the
plugin page; nothing under those ids loads.
