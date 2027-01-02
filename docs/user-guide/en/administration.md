# Administering the wiki

A short tour for new administrators. The full reference is in the
[documentation](../../README.md), in particular [features](../../features.md),
[permissions](../../permissions.md) and [security](../../security.md).

## Trust

Installing third-party plugins and importing a whole site each give complete
control of the wiki, so only owners and superusers can do them. Other
administrators still manage every other account and all content: only give the
role to people you trust with that. Owners and superusers are protected from
other administrators: only owners and superusers can change an administrator.

## The Admin area

Open **Administration** from the account menu. It opens on the dashboard, and the sidebar lists
every administration page by group (People, Wiki, Content, System); **Back to the wiki** returns to
the page tree.

* **Dashboard**: accounts waiting for approval, suspended accounts, traffic.
* **Users**: create accounts, approve or deny sign-ups, change roles, assign
  custom roles, change one person's permissions and category access on top of
  their role (the account page sums up what they can do), suspend,
  reset passwords, end sessions, impersonate (to see the wiki as someone
  else; logged). An account's **History** page lists its former user names,
  which nobody else can take; release one there when another account needs
  it.
* **Access requests**: tick **Let people ask for edit access** so members
  who can read a page but not edit it can ask; approve or decline here (see
  [permissions](../../permissions.md#asking-for-edit-access)).
* **Invite codes**: codes for the sign-up page, with a number of uses, an
  expiry and a role.
* **Sessions**: every signed-in session; sign everyone out.
* **Site settings**: name, time zone, public mode, sign-up and approval,
  maintenance mode, single session, the daily sign-out, bot protection,
  uploads, drafts, PDF export.
* **Appearance** and **Languages**: colours, favicon, interface languages, and
  the easter eggs.
* **Plugins**: switch features on and off (the page builder too) and order the
  Apps menu. Switching a feature off hides it but keeps its data and settings.
* **Documentation**: add the built-in user guide (full or simplified,
  English, Italian or German) as a category of pages.
* **Site migration**: export the whole wiki, or import one (this replaces
  everything, accounts included).
* **Roles**: what everyone with the role User or Editor may do (members
  create pages, boards and canvases and work on their own; editors also edit
  everyone's), and custom roles for groups that need something else.
* **Internal flags**: labels for accounts that only administrators see, for
  example to recognise the people you know when anyone can sign up. Set them on
  an account's page under **Users**, where you can also write down who the
  person is (**Internal name**). They change nothing the account can do.
* **Bulk delete**, **Bulk Markdown**, **Audit log**, **Server** and the pages
  of individual features (announcements, chats, read aloud …).

## A good routine

* Review new accounts and the list of administrators regularly.
* Look at the audit log for unusual actions.
* Make sure backups run and try a restore now and then.
* Switch off the features your wiki does not use.
* Mark outdated pages clearly, or hide them.
