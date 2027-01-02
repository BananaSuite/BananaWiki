# Hosting platform

The hosting platform lets other people create their own wikis on your server:
they sign up on a portal, create a wiki, and get it at
`<name>-<suffix>.<your domain>` (or on a port, or a custom domain). Each wiki
is an ordinary BananaWiki running in its own container.

Installing it: [deployment](deployment.md#hosting-platform). Every variable:
[configuration](configuration.md#hosting-portal).

## Components

| Component | Runs as | Does |
|---|---|---|
| Portal (`bananawiki.service`, `gunicorn … hosting.wsgi:app`) | the service account, **no Docker access** | Accounts, wikis, policies, the administrator pages, the REST API, OAuth provider for platform sign-in. Owns `hosting.db`. |
| Maintenance (`bananawiki-maintenance.service`, `python -m hosting.maintenance --interval 300`) | the service account | Brings running wikis back after a restart or update, then every 5 minutes: lifts ended suspensions, terminates expired wikis and deletes data after the grace period, suspends wikis far over their storage cap and reopens them once they fit again, renews custom-domain proofs, deletes denied and scheduled accounts, sends the approval digest, prunes sessions, old uploads and moderation-log entries past their retention, publishes the routing table. |
| Runtime agent (`bananawiki-agent.service`) | root, no network, sandboxed | The only component that talks to Docker, over a local socket that only root and the service account may use. Starts, stops and inspects tenant containers with fixed security options, runs database tasks inside a tenant's sandbox, and writes Caddy's per-wiki routes. |
| Tenant containers (`bananawiki-tenant:<commit>`) | the tenant directory's owner, read-only root | One wiki each, with its data bind-mounted at `/data`. |
| Caddy | | HTTPS. Serves the static site, the portal and one route per running wiki (written by the agent). Unrouted wiki hosts fall through to the portal's status page. |

The contract between the portal and the agent is
`bananawiki/ops/RUNTIME_AGENT.md`.

## Isolation

* The portal parses uploads, archives and OAuth requests from the internet,
  so it has no Docker privileges.
* The agent accepts only a narrow set of operations and validates every
  argument. The portal chooses which tenant directory runs and within which
  limits; it cannot choose the image, mounts, capabilities, user or network
  mode. Resource requests are capped by `HOSTING_AGENT_MAX_*`.
* Every tenant container runs with `--read-only`, `--cap-drop ALL`,
  `no-new-privileges`, tmpfs `/tmp` and `/run`, one bind mount (its own
  directory at `/data`), memory, CPU, process and open-file limits, rotated
  Docker logs, and its own network: `isolated` (an internal bridge, the
  default in subdomain mode) or `outbound`.
* Tenant bridges are IPv4-only: the agent creates them with IPv6 disabled,
  refuses bridges that have it enabled, and the container sysctls disable
  IPv6, link-local addresses included, whatever the Docker daemon's default
  network options. Caddy still serves IPv6 clients; tenant upstreams use
  IPv4.
* An internal bridge blocks traffic to other tenant bridges and destinations
  outside its subnet, but can still reach services listening on its host
  gateway, and an `outbound` bridge (port and onion modes) reaches the host,
  the LAN and cloud metadata endpoints such as `169.254.169.254`. Docker
  does not stop either: install the [host firewall](#host-firewall) before
  starting tenants.
* Secrets for a tenant (its OAuth client secret, its GPU speech token, the
  first administrator's password) reach it through a private `--env-file`,
  never on a command line.
* Tenant databases are only opened inside the tenant's sandbox: migrations,
  seeding the first administrator, user management, analytics and plugin
  quarantine run as `tenant.task` operations of the agent (`docker exec` for a
  running wiki, a one-shot container for a stopped one), never in the portal.
* Tenants run with `BW_MANAGED_HOSTING=1`: site import off, the host owns the
  upload limits and the GPU settings, public builder pages off, third-party
  plugins off.

### Tenant plugins

Third-party plugins in hosted wikis are off unless the operator sets
`HOSTING_ALLOW_TENANT_PLUGINS=1` (subdomain mode only: the portal refuses to
start with it in port or onion mode, see [addresses](#addresses)). Plugins
listed in `HOSTING_TENANT_PLUGIN_DENYLIST` never load. With the setting off,
plugin files and settings already in a wiki stay in place but do not load,
and lifting a wiki's plugin quarantine does not override it.

With plugins allowed, a wiki's owner and superusers can run Python code in
their container. Treat everything the container holds as readable by them:
its environment, its files and its database. That is why a wiki gets its own
GPU speech token (derived from the master token, revocable on the GPU server
with `TTS_REVOKED_TENANTS`) and never a platform-wide secret, and why the
limits that matter are enforced outside the container (memory, CPU,
processes, network isolation, the proxy). Policies the wiki applies to
itself (upload blacklist, public mode, page builder, storage limit,
federation) keep honest administrators within the plan but do not stop one
who installs a plugin to lift them; use `HOSTING_TENANT_PLUGIN_DENYLIST` and
plugin quarantine for wikis you do not trust. Keep plugins off without
[hard quotas](#storage-quotas).

The GPU speech server gives each wiki token at most `TTS_MAX_BUSY_PER_TENANT`
(2) requests in progress and shares its GPU between waiting wikis in turn, so
one wiki using its own token cannot shut the others out. Its log names the
wiki of every request (`tenant=<wiki id>`): that is the id to put in
`TTS_REVOKED_TENANTS`.

### Storage quotas

All tenant containers run as the service account's UID, so the portal can
read files for backups and exports (see
[one UID for every wiki](#one-uid-for-every-wiki)). Each wiki is held to its
plan by the application; where the wiki storage is XFS with `prjquota`, the
runtime agent also sets hard byte and inode limits.
`BW_HOSTING_TENANT_QUOTAS` (`auto`, `required` or `off`) decides; the table,
what you see without hard quotas and how to switch are in
[hard storage quotas](operations.md#hard-storage-quotas-hosting).

Without hard quotas:

* each wiki's upload check holds it to its plan (a plan of zero, as apex and
  administrators' wikis have, gets `HOSTING_AGENT_MAX_STORAGE_BYTES`);
* the agent refuses a new wiki while the volume's free space is below
  `HOSTING_AGENT_STORAGE_RESERVE_BYTES` plus its plan;
* the portal suspends a wiki above 110% of its plan, checking every 5
  minutes; nothing stops a wiki from filling the disk between two checks;
* the agent still compares each started container's `/data` with the tenant
  directory before the wiki runs, once its own units are installed.

A portal running without the agent (a release the 1.4 updater installed,
until its units are rewritten) can never enforce hard quotas: under `auto`
it starts the wikis without them, under `required` it refuses.

The rest of this section applies when hard quotas are enforced.

**The volume.** Use a dedicated XFS filesystem with project accounting and
enforcement (`prjquota`). Mount the installation directory as a whole,
with `data/` and `data/instances/` as ordinary directories inside it:
mounting `instances/` itself keeps the managed restore from renaming data
directories. Keep the instances parent in project zero with inheritance off,
and do not share the filesystem or its project-ID range with another quota
manager. The agent keeps its root-owned allocation registry in
`/var/lib/<service>-quotas`, outside tenant data and backups; keep it across
restarts and updates.

**Limits.** The agent assigns and verifies each wiki's project, byte and
inode limits before its first seed, import, copy, restore or start; disabled
enforcement, a changed project identity or too little capacity refuse the
operation.

* The ceilings default to 10 GiB and 100,000 inodes per wiki
  (`HOSTING_AGENT_MAX_STORAGE_BYTES`, `HOSTING_AGENT_MAX_INODES`). A smaller
  plan becomes the byte limit; a plan of zero, or one above the ceiling,
  gets the ceiling.
* Byte limits must be multiples of 512. `HOSTING_AGENT_PROJECT_ID_START`
  sets the first project ID; `HOSTING_AGENT_STORAGE_RESERVE_BYTES` (256 MiB)
  is the space kept free. Set them in the installation environment.
* A wiki that already holds more than its limits when it is put under quota
  (a plan lowered below its data, or a wiki that was above its plan before
  hard quotas) still starts. Its limits become what it holds plus 64 MiB and
  1,024 files, it cannot grow past them, and they follow its usage back down
  to its plan. The portal records a `storage.over_plan` event and emails the
  owner: raise the plan, or have the owner remove files.
* A stopped wiki is put under quota by examining every file in it, at most
  twice `HOSTING_AGENT_MAX_INODES` files (at least 200,000): raise that
  setting before updating a platform with larger wikis.

**Admission.** Only a new wiki, or a higher limit for an existing one, is
admitted against the volume's capacity: the sum of all finite limits must
fit the usable size, and unused reservations must fit the free space, with
inode headroom.

* A wiki whose data was already on the volume before it was put under quota
  is not admitted at that first start. If the limits then add up to more
  than the volume holds, such wikis are recorded as not admitted; a later
  start admits them once the volume can hold every limit. Meanwhile
  snapshots leave each of them only its 64 MiB and 1,024-file headroom and
  print a warning with the shortfall. Lower plans or free space to end it.
* An admitted wiki is verified (identity, inheritance, exact limits) and
  started whatever else uses the volume, so an update snapshot, a backup
  package or a Drive export staged there never stops admitted wikis.
  Instead, such a writer is refused when it would use space the wikis were
  promised: an update or backup snapshot on the wikis' volume must leave
  every admitted wiki's unused limit plus the reserve free, or it stops
  nothing and reports how much space it needs.
* Admission does not account for every filesystem metadata byte or for
  writes outside the platform. Keep physical headroom, give the portal and
  backups their own capacity (or put `backups/` on another filesystem), and
  monitor the volume.

**Agent safeguards.**

* The generated agent unit allows writes to the managed `data/instances/`
  path. A custom `INSTANCES_DIR` needs a reviewed `ReadWritePaths` override
  (and, for hard quotas, the same XFS setup). The agent never accepts a
  quota device, project ID, registry path or file descriptor from the portal.
* The portal and maintenance services install an argument-filtered `ioctl`
  policy before loading the application, which also refuses `file_getattr`
  and `file_setattr` (Linux 6.17) and answers syscalls newer than the release
  with `ENOSYS`, so the service account cannot change project assignments or
  inheritance flags. The root agent keeps the
  quota ioctls it needs.
* An existing or restored tree is adopted or repaired only while its
  container is confirmed stopped and no one-shot task of an interrupted
  agent is left, compared by mounted inode identity (renamed folders
  included). If a server is found mounted under another name, stop its
  container and restore the intended folder name.
* A running wiki must keep its recorded filesystem, inode identity, project
  inheritance and exact limits. After a full restore, quota identities are
  assigned and verified again before anything runs.
* Tenants run under a pinned copy of Docker's default seccomp allowlist with
  the quota-changing ioctls removed (native and 32-bit layouts, including
  upper-bit and sign aliases); without it an ordinary file owner could change
  an XFS project ID or clear inheritance despite `--cap-drop ALL`. The
  profile and its Apache-2.0 licence ship in the package; a missing or
  altered profile refuses launches and tasks. This boundary is verified on
  Linux x86_64 only; other architectures are refused.
* Starting or recovering a wiki recreates a container whose seccomp or IPv6
  settings are outdated, even when its image and application settings match,
  and administrative tasks run only in containers with the current settings.

**Creating wikis.** A new wiki stays in a provisioning state until seeding
or copying has finished; recovery and manual start refuse unfinished or
failed ones. Administrators can cancel such a wiki once its provisioning
lock is released and create it again; a failed clean-up keeps the
reservation until removal succeeds.

* A failed creation or a cancellation never deletes a data folder the
  creation did not make (one that already existed, or one the portal never
  handed to the agent); it is left for an administrator to inspect. The
  agent's refusal of an existing folder is written to
  `.provisioning-refused/<wiki id>` under `HOSTING_PLATFORM_STATE_DIR` before
  the database records it; these files are a few bytes each and are kept.
* If a portal worker is killed outright (`kill -9`, power loss) after it
  handed the creation to the agent and before it recorded the answer,
  cancelling the wiki, or its expiry, deletes the folder under its name,
  because the portal cannot tell whether the agent made it. Check the folder
  of a wiki that stays in provisioning before cancelling it or letting it
  expire.

Before opening the platform, test on the server itself that a container
cannot write past its quota, that network isolation and resource limits
hold, and that a complete backup restores (see
[deployment](deployment.md#before-opening-it-to-the-public)). Turning tenant
plugins off reduces exposure to tenant code; it does not replace a hard disk
quota or those checks.

### Host firewall

Docker isolates tenant bridges from each other, but nothing it does stops a
wiki from connecting to a service on the host (anything listening on the
bridge gateway or `0.0.0.0`: the portal's port, SSH, a database) or, with
outbound networking, to the LAN and to cloud metadata endpoints. The wiki
has its own SSRF guards; the firewall is what holds when tenant code runs
(plugins) or a guard is bypassed. The release ships a default nftables
ruleset, `deploy/nftables/bananawiki-tenants.nft`. Load it before starting
tenants, with this host's DNS resolvers filled in:

```sh
sudo bananawiki firewall | sudo nft -f -
```

(`bananawiki firewall` prints the file with the private resolvers this host
uses in `dns_resolvers_v4`. Do not load or include the shipped file itself:
its `dns_resolvers_v4` is empty, so on a host with a private resolver, such
as a VPC resolver (`10.0.0.2` or `169.254.169.253` on AWS, `169.254.169.254`
on Google Cloud) or a LAN one, wikis would get no DNS. Print it again after
changing the host's resolvers.)

It keeps to its own table (`inet bananawiki_tenants`; loading it again
replaces only that table) and matches tenant bridges by name: the runtime
agent names every tenant bridge `bwt<12 hex>` (a bridge with another name is
replaced when its wiki next starts), so bridges created later are covered
too and no other interface is touched. What it does:

* a wiki never opens a connection to the host itself, except to the ports in
  the `host_tcp_ports` set (80 and 443: Caddy, so a wiki reaches the portal's
  sign-in endpoints by their public names) and `host_udp_ports` (empty);
  replies to connections the host opens (Caddy, health checks) pass;
* a wiki with outbound networking reaches the internet, but not private,
  loopback, link-local, shared (`100.64.0.0/10`), multicast or reserved
  addresses, except the addresses in the `allowed_private_v4` set and DNS
  (port 53) to the resolvers in `dns_resolvers_v4`: Docker's resolver sends
  a wiki's queries from the wiki's network to the resolvers the host uses (a
  VPC or LAN resolver), and no other private address is reachable on port 53
  (internal DNS servers, zone transfers, a service listening there). A
  resolver on one of the host's own addresses (dnsmasq, for example) is
  reached as a host port instead: `bananawiki firewall` then adds 53 to
  `host_udp_ports` and `host_tcp_ports`;
* no wiki talks to another wiki's bridge, and IPv6 from tenant bridges is
  dropped (they are IPv4-only).

A GPU speech server on the LAN goes in `allowed_private_v4`, one on this host
in `host_tcp_ports`: edit the sets in a copy of the printed rules and load
that.
Make it persistent with your distribution's nftables service from a saved
copy of the printed rules, for example
`sudo bananawiki firewall | sudo tee /etc/nftables.d/bananawiki-tenants.nft`
(Debian: `include` that copy from `/etc/nftables.conf` and `systemctl enable
nftables`); save it again after changing the host's resolvers or the sets.
`sudo bananawiki status`, `start`, `restart`, `update` (the hourly
automatic one included) and `install` check that the table is loaded
(`nft list table inet bananawiki_tenants`) and is this release's rules for
this host's resolvers (`sudo bananawiki firewall` stamps the table with a
digest of the rules; an empty, older or differently filled table counts as
not loaded): `status` lists a warning and
`tenant_firewall` (`loaded`, and `reason` when it is not), the others print
the warning, and `start`, `restart` and `install` report it as
`firewall_warning`. They do not refuse to start the wikis. The latest answer
is kept in `config/host-firewall.json` with the boot it was made in, and the
administrators' dashboard on the portal shows an error while the table is
missing and a warning while it was not checked since the server started (a
reboot drops rules that were not made persistent): run `sudo bananawiki
status` after a reboot, or keep automatic updates on. It works next to Docker's own
rules, whichever backend Docker uses: an accept here never overrides a drop
in Docker's chains. Then verify from a tenant that a listener on the host
gateway and `169.254.169.254` cannot be reached, and that the wiki still
serves through Caddy.

### One UID for every wiki

Every tenant container runs as the service account, the same UID as the
portal: the portal reads and writes tenant directories (imports, exports,
platform backups) as that user, and the runtime agent requires each tenant
directory to belong to it. What keeps wikis apart is the container sandbox:
separate mount, PID and network namespaces, `--cap-drop ALL`,
`no-new-privileges`, a read-only root, the seccomp profile and, where the
storage supports them, per-wiki XFS quotas.

A process that escapes a container through a kernel or container runtime
vulnerability while keeping that UID can read and write every wiki's files
and the portal's own (`hosting.db`, its secret key, the platform backup key
under `data/`). Most kernel escapes give root, which no UID separation would
contain; the shared UID matters for runtime escapes that land as the
container's user.

Docker's user-namespace remapping (`userns-remap`) and rootless Docker are
not supported: a remapped container user does not own the tenant
directories the portal and the agent hand to it, and the agent's quota
checks need the host's view of each container. Per-tenant UIDs need the
portal's file operations on tenant data moved into the agent first. Until
then:

* keep third-party tenant plugins off (`HOSTING_ALLOW_TENANT_PLUGINS`, the
  default), so tenants cannot run code of their own in the first place;
* keep the kernel, Docker and runc patched (unattended upgrades), and reboot
  for kernel fixes;
* do not run other services, keys or data on the hosting server beyond what
  the platform needs;
* host wikis whose owners you do not trust on a separate server (or VM)
  from those that hold sensitive data.

### Hosted databases and the root controller

Backups and updates run as root. They copy each wiki's database
(`instances/<wiki>/bananawiki.db`) with its WAL or journal as plain bytes,
once the wiki is stopped, and never open it: a tenant controls that file, and
root does not parse what a tenant wrote. SQLite replays the WAL when the wiki
opens the restored copy, inside its own sandbox. Only the platform's own
databases (`hosting.db`) are copied with SQLite's backup API and checked.

### Restarts and updates at scale

A backup or an update stops every wiki for a consistent snapshot, and the
portal's maintenance service then starts them again,
`BW_HOSTING_RECOVERY_MAX_WORKERS` at a time (2 by default). Wikis run with
`--restart no`, so every maintenance pass (5 minutes) also starts again any
running wiki whose container is gone or stuck, such as after a crash or a
restart of the Docker daemon; wikis stopped or suspended in the portal stay
down.

* The agent serializes the part of each start that verifies the wiki's
  mount and storage (one global lock) and reloads Caddy whenever the routes
  change.
* A start does not re-check the platform's storage capacity across every
  allocation, and publishing the routes does not re-verify every other
  wiki's quota, so a full restart grows linearly with the number of wikis.
* Restarting a stopped wiki walks its whole tree once to repair XFS project
  IDs, so restart time also grows with the number of files per wiki.

On platforms with many wikis, measure a `restart` and keep the readiness
timeout (derived from `INSTANCE_STARTUP_TIMEOUT_SECONDS` and
`BW_HOSTING_RECOVERY_MAX_WORKERS`, see [configuration](configuration.md))
above it.

## Addresses

* **Subdomain mode** (`BASE_DOMAIN` set to a domain name): wikis at
  `<name>-<suffix>.<BASE_DOMAIN>` (suffix `hosting` by default, configurable in
  the platform settings or with `INSTANCE_URL_SUFFIX`; empty for
  `<name>.<BASE_DOMAIN>`). These host names are one level below
  `BASE_DOMAIN`, covered by on-demand TLS or a wildcard certificate
  (`bananawiki proxy --tls cloudflare-dns|origin-cert`). They are single-level
  names of the DNS zone, as Cloudflare's free certificate requires, only when
  `BASE_DOMAIN` is the zone itself (`example.com`, not `hosting.example.com`);
  `install` and `proxy` warn otherwise.
* **Port mode**: wikis at `http(s)://<HOSTING_PUBLIC_HOST>:<port>` with ports
  from `INSTANCE_PORT_START` to `INSTANCE_PORT_END`. Needs
  `HOSTING_TENANT_NETWORK=outbound`.
* **Onion mode**: for Tor hidden services; also needs outbound networking.

The runtime agent writes one Caddy site block per running wiki to
`/var/lib/<service>-routes/tenants.caddy`, so wiki traffic goes straight to
each container. A wiki host without a route (a container that has just
started, or a hand-written Caddyfile that does not import the routes) falls
through to the portal. The portal proxies a running wiki itself and otherwise
shows a status page on the wiki's address (no wiki here, paused, suspended,
expired, starting); it never shows portal pages on a wiki host. Each portal
worker proxies at most `HOSTING_THREADS` − 1 requests at once (two per wiki,
by default), and lets at most four more wait for a turn (three per wiki), on
threads of their own: a request beyond that gets the "busy" page at once.
Proxied requests run on the `HOSTING_THREADS` the portal's own pages use,
so a slow wiki can hold two of them and slow wikis together all but one:
only that last thread (besides the places for large responses) is sure to
stay for the portal's pages. Wiki-host
requests reaching the portal are limited to 600 a minute per client network
and worker (the portal's own limits do not count them), with a 429 page past
that. When Gunicorn retires a worker (after its `max_requests`, or on a
restart) it accepts no more connections and finishes those in progress
first: the worker then cuts off the requests it proxies and answers those
waiting at once, so a slow wiki cannot keep the portal from answering
while its workers are replaced. Certificates for wikis and custom domains come from on-demand TLS, or
from a wildcard
certificate for the platform's own hosts
(`bananawiki proxy --tls cloudflare-dns|origin-cert`). With on-demand TLS
Caddy orders a wiki's certificate in the first TLS handshake for its host,
which takes a few seconds to half a minute; the portal makes that handshake
itself right after it creates the wiki or verifies a custom domain, so the
certificate is normally there before anyone opens the wiki. Let's Encrypt
allows 50 new certificates per registered domain per week and 5 failed
validations per host per hour: a platform that creates many wikis should use
a wildcard certificate.

In port and onion mode the portal and every wiki share one host name, and
browsers ignore the port when they send or store cookies. Cookies are
therefore **not isolated**: every wiki receives the portal's session cookie
and the other wikis' session cookies, and any wiki can set cookies that the
portal and the other wikis accept. HTTPS does not change this: the
`__Host-` prefix binds a cookie to the host name, which the wikis share, so a
wiki can set the portal's `__Host-` cookie too. Each container is published
on its own port and the portal is not in the way, so BananaWiki cannot strip
these cookies: a wiki's code must be trusted as much as the portal's, and
the portal refuses to start when `HOSTING_ALLOW_TENANT_PLUGINS=1` is set in
these modes. Use subdomain mode when the wikis' administrators are not
trusted.

Routing is also what takes a wiki offline while its account is suspended,
denied or scheduled for deletion, or once it has expired: in subdomain mode
the routing table drops it and its address shows a status page. In port and
onion mode each container answers on its own port, so the portal stops the
containers of such wikis instead (when it publishes the routing table, at
once after the account changes and on every maintenance pass) and does not
start them again. Their status stays *running*: once the account may be
served again (suspension lifted, deletion cancelled), the next maintenance
pass starts them. Meanwhile nothing brings their containers up, not even for
a moment: a restart is refused, a policy change and a
content reset are applied without starting the wiki, and resuming a paused
wiki only marks it running.

Names that would collide with platform records (`www`, `mail`, `admin`,
`api`, the portal's own label …) are reserved.

## Custom domains

A wiki can answer on a domain its owner has (`docs.example.org`, or a root
domain such as `example.org`) besides its platform address.

**Setting it up on the server.** Choose a host name customers point their
domains at, for example `domains.example.com`, give it A/AAAA records to the
server and set `HOSTING_CUSTOM_DOMAIN_TARGET` to it (subdomain mode only).
Root domains cannot have a CNAME: their owners use A/AAAA records to
`HOSTING_CUSTOM_DOMAIN_IPS`, or, when that is empty, to the addresses the
target itself resolves to (looked up and shown on the domain page, and
accepted by the check). Certificates for custom domains always come from
Let's Encrypt on demand, whatever `--tls` mode the platform's own names use,
so ports 80 and 443 must be reachable from everywhere. **Settings → Custom
domains** says whether the server is ready, which addresses root domains
should use and how many wikis use a custom domain.

**Who may use one** (**Settings → Custom domains**): only administrators
(the default), administrators and the accounts an administrator allows
(**Admin → the account → Custom domains**), or everyone. Administrators'
wikis always may, and an administrator can also allow one wiki on its
**Custom domain** page. An owner who may not asks for one on that page (a
reason of 20 to 2,000 characters); the request waits in *Needs your
attention* like the other wiki features, approving it allows that wiki, and
the owner hears about the decision on the portal and by email. Choosing a
narrower policy, or taking an account's permission away, stops routing those
domains at once: their records stay, and they answer again when the wiki is
allowed again (after a new check once the 24-hour verification has run
out). Taking a wiki's own permission away removes its domain unless the
policy or its owner's account still allows it. Every change is recorded in
the moderation history.

**The owner's guide.** The **Custom domain** page asks for the domain (one
per wiki: for `www` as well, the owner redirects it to the other name at their
provider), then shows the records to create, each with its type, its name
relative to the zone (`docs`, `@`, `_bananawiki-challenge.docs`) and in full,
its value and a Copy button: a TXT record `_bananawiki-challenge.<domain>`
with a token, and a CNAME to `HOSTING_CUSTOM_DOMAIN_TARGET` for a subdomain or
A/AAAA records for a root domain (with a note on ALIAS/ANAME and CNAME
flattening). The zone is guessed from the name (`example.co.uk` included) and
the owner can correct it. Tips cover Cloudflare and other providers. While the
page is open it checks the records every 30 seconds (at most 6 checks a
minute per wiki, **Check DNS now** and **Verify** included), lists each as found, missing or wrong with what DNS shows,
and verifies the domain as soon as both are right; **Check DNS now** checks
at once and works without JavaScript. An administrator looking as the owner
sees the checklist but never verifies or changes the domain. Names ending like
a private network's (`.lan`, `.home`, `.corp`, `.internal`, `.home.arpa`,
`.consul` …) are refused, unless the platform itself lives under that ending
(an intranet platform at `wiki.lan`), and the checklist never repeats a private, loopback
or link-local address it finds, so the portal's own resolver is not a window
into the server's network. The lookups of one check (or one verification,
the maintenance service's renewals included) share a 6-second deadline, and a check that fails for a moment keeps the page checking.

A verification is valid for 24 hours and renewed by the maintenance service;
when the proof disappears, routing stops. Unverified claims expire after an
hour, so a claim cannot reserve a name. A domain whose proof lapsed more than
7 days ago (the DNS moved away, the domain changed hands) can be claimed by
another wiki with a TXT token of its own; the old binding is removed only when
that wiki verifies the domain with its token. Until then the old owner keeps
the binding, and the maintenance service renews it as soon as their own
records are back. Caddy asks the portal's `/internal/domains/authorize`
(on loopback, not subject to the portal's request limit; the public listeners
answer 404 for `/internal/*`) before it requests a certificate; the portal
logs each refused name (`Certificate refused for …`, once a minute at most).

Keep `HOSTING_CUSTOM_DOMAIN_TARGET` a **DNS-only** (grey-cloud) record if your
own zone is on Cloudflare: a customer's CNAME to a name proxied by another
Cloudflare account fails with Cloudflare error 1014. Customers may proxy their
own record through their Cloudflare account: public DNS then shows only
Cloudflare's addresses, so with `HOSTING_CUSTOM_DOMAIN_ALLOW_PROXIED` (on by
default) a domain whose addresses all belong to Cloudflare passes the routing
check (the TXT proof still proves ownership). The domain page then tells the
customer to use SSL/TLS mode *Full (strict)* and not to redirect
`/.well-known/acme-challenge/` to HTTPS until the wiki's certificate exists.

## Behind Cloudflare

The portal, the static site and every wiki work with proxied (orange-cloud)
records: visitors' real addresses reach the rate limits, there is no redirect
loop in any SSL/TLS mode, and a wiki that is starting shows its status page
instead of Cloudflare's "Bad gateway". Settings, certificate modes and limits
(100 MB request bodies, about 125 s per request, one subdomain level, no port
mode): [deployment](deployment.md#behind-cloudflare). DNS-only (grey-cloud)
records work as well, with a wildcard A/AAAA record (or one per wiki) and
ports 80 and 443 open; `bananawiki proxy` recommends a wildcard certificate
when it finds proxied records with per-host certificates. The generated
configuration believes Cloudflare's client-address header only from
Cloudflare's own edge addresses, also on a platform that is not behind
Cloudflare; since anyone with a Cloudflare account can connect from those
addresses, the limits per address are best effort everywhere (same section).

## Accounts

* **Sign-up modes** (**Settings → Sign-ups**, together with the approval
  switch): open, invite codes, approval by an administrator, or closed. In
  approval mode new accounts always need approval. Leaving approval mode while
  accounts are waiting asks first whether to keep them waiting or approve
  them all; **Administration → Accounts** shows the current mode beside the invite codes. The first account is the
  administrator and needs `HOSTING_BOOTSTRAP_TOKEN`.
* Email verification (optional), password and user-name recovery, and notices by email
  through Brevo, Resend or SMTP (`HOSTING_EMAIL_*`), with daily limits (see
  [Abuse and capacity](#abuse-and-capacity)) and the choices under
  [Email](#email).
* Two-step verification with an authenticator app and one-time recovery codes
  (administrators can be required to use it: until an administrator turns it
  on, the portal only offers to do so, and that account has no administrator
  rights anywhere, over customers' wikis included); sessions listed and
  revocable; "sign out other devices" (which also ends the account's
  platform sign-in sessions on wikis, see [Platform sign-in](#platform-sign-in)). Second-step codes from a browser that
  passed both steps for the account before are counted apart from everyone
  else's (10 per 5 minutes and 50 a day per browser), so someone who knows
  the password cannot lock the owner out; all browsers together get at most
  20 codes per 5 minutes and 150 a day. Turning two-step verification on or
  off retires every browser's cookie except the one that did it, so
  browsers that signed in with the password alone earlier get no budget of
  their own.
* Sign-in failures are limited to 20 per address, 8 per account from one
  address and 100 per account across addresses in 15 minutes; a successful
  sign-in clears only its own account-and-address count. Successful sign-ins
  are limited as well, to 30 per account and 200 per address in 15 minutes
  (refused before the password is checked): each costs a password hash and
  a session. Pages that ask a signed-in account for its password again
  (account details, password, email, deletion, API tokens, two-step
  settings, the backup key) allow 20 wrong passwords per account in
  15 minutes from all addresses together, and turning two-step verification
  off spends the same second-step budgets as signing in.
* Account merges (both sides confirm, or an administrator decides), account
  deletion with a grace period, suspension, flagged email addresses.
* An account that must do something first is held on the page that does
  it, one thing at a time, in this order: a scheduled deletion, a flagged
  address, a missing contact address, an unconfirmed address, approval
  (pending or denied), two-step verification for an administrator who must
  use it, new terms of service. Signing out, deleting the account and
  revoking its API and wiki sign-in tokens always work; a suspended account
  is signed out and sees why.
* Personal access tokens for the portal API.
* When an administrator approves or denies an owner's request (account,
  wiki feature, account merge), the owner sees a notice at the top of the
  portal until they dismiss it, and gets an email when they have an address.

### Email

**Settings → Email** decides what the portal asks for and sends:

* **Address at sign-up**: required, optional or not asked (the default). A
  form that does not ask ignores an address posted anyway.
* **Accounts without an address**: must add one (a page they cannot skip;
  administrators can still open the settings), are asked once after signing in
  and may skip, or are not asked.
  While accounts are not required to have one, an administrator can take an
  account's address away (**Admin → Accounts → the account → Remove email
  address**): the account keeps signing in with its password, gets no reset
  link or notice, and is not asked for an address again (unless the setting
  later requires one). The old address is told, when it was confirmed, and the
  account's history records who removed it.
* **One address on several accounts**: not allowed (the default) or allowed.
  The check ignores case and runs in the same transaction as the save, so two
  sign-ups racing for one address cannot both get it. Switching to *not
  allowed* keeps addresses that are already shared working (the page counts
  them); only new and changed addresses are checked. A user-name reminder to
  a shared address lists every confirmed account on it, and an unknown address
  gets the same answer as a known one.
* **Require email verification**: off by default, and switched off once by the
  upgrade to portal schema 21. Off, confirming an address is optional: nothing
  is sent or asked at sign-up, and **Account → Details → Send confirmation
  link** mails a link whenever the member wants one. The account works the same
  meanwhile. The link can be opened later, until it expires
  (`HOSTING_EMAIL_TOKEN_TTL_SECONDS`, a day by default); after that the page
  offers a new one. Only a confirmed address gets password reset links and
  user-name reminders and is passed on to apps. On, an account waits at
  **Confirm your email** until its address is confirmed. The wait between two
  links and *Do not accept a flagged address again* are under **Advanced**.
* **Pause all email**: sends nothing to anyone and keeps nothing for later;
  the page counts the messages held back since the pause began. While it is
  on, every administration page says so, the test button reports it,
  verification is not required (it resumes with email) and the recovery forms
  tell everyone to write to the contact address. Operators can also run
  `bananawiki hosting-admin settings email-pause on|off`.
* **Notices to account holders**: one switch per notice, for example a wiki
  created, suspended, back online, expiring, expired or terminated, an account
  suspended, approved or denied, a decision on a request, a wiki offered to
  you, being added as a collaborator, a changed password or address.
  Confirmation links, password resets and user-name reminders are always sent
  unless email is paused. A notice an administrator causes is written in the
  recipient's language.
* **Notices for administrators**: see [Administration](#administration).

Every save of the platform settings is recorded in the moderation history
with the names of the settings that changed (never their values).

### Abuse and capacity

With open sign-up, anyone can create accounts, and every wiki holds a place
under the platform's wiki limit (platform settings, 50 by default) until it
expires. These defaults keep a burst of throwaway accounts from locking out
everyone else; for a public, internet-facing platform, also consider the
administrator approval, invite codes and email verification
(**Admin → Settings → Sign-ups**: approval is a box that combines with *Open*
and *Invite code*).

* **Sign-ups per address**: the sign-up form creates at most
  `HOSTING_SIGNUPS_PER_IP_PER_DAY` accounts (10) per client address and day,
  on top of five attempts a minute. Like every per-address limit of the
  portal (sign-in failures, form limits, the global request limit), it counts
  an IPv6 client as its whole /64 network.
* **New accounts**: an account created on the sign-up form that no
  administrator approved is *new* for `HOSTING_NEW_ACCOUNT_DAYS` (7). A new
  account may hold `HOSTING_NEW_ACCOUNT_MAX_INSTANCES` wikis (1), and the
  wikis of all new accounts together may use at most
  `HOSTING_NEW_ACCOUNT_SHARE_PERCENT` (50 %) of the platform's wiki limit.
  The rest of the platform stays available to established and approved
  accounts. Approving an account (approval mode) lifts these limits at once.
* **Wikis per account**: `MAX_INSTANCES_PER_ACCOUNT` (0: no limit per account)
  counts running, stopped
  and suspended wikis, and applies to transfers as well: a customer at the
  limit cannot accept another wiki. A wiki its owner terminated counts too
  while its data is kept (not while an administrator pauses the countdown),
  until the owner deletes that data with **Delete data now** on its page, so
  terminating and creating again never leaves more kept wikis on disk than
  the limit. Wikis that expired or that an administrator terminated (on the
  administration pages or with `instance terminate` on the command line) do
  not count.
* **Creations per day**: an account may create at most twice as many wikis
  in 24 hours as it may hold (2 for a new account, 20 without a limit per
  account), whatever became of them,
  including those it gave to another account: each creation orders a
  certificate and builds a tenant.
* **Expiry**: wikis of customers expire after `INSTANCE_DURATION_DAYS`, so
  abandoned ones give their place back (see [Wikis](#wikis)).
* **Email addresses**: while one address may serve only one account and
  verification is required, an unconfirmed address is released to another
  account after the verification link expires (at most twice
  `HOSTING_EMAIL_TOKEN_TTL_SECONDS`). A confirmed address is never taken
  away. While verification is optional, an unconfirmed address stays with the
  account that entered it; an administrator can remove it (**Admin → Accounts
  → the account → Remove email address**).

#### Email budgets

Budgets are counted in the database (`hosting_email_log`), so every worker
and restart shares them. All limits are per 24 hours.

| Budget | Limit |
|---|---|
| All messages | `HOSTING_EMAIL_DAILY_LIMIT` |
| Password resets and user-name reminders | A fifth of the total, kept apart from other messages. Reminders use at most half of it. |
| Per recipient | 15, at most 5 of them notices another account caused (such as being added as a collaborator). Password resets (3), user-name reminders (3) and password or address change notices (5 each) are counted apart, so other mail never holds them back. |
| Per account, for messages it causes itself (such as verification links) | `HOSTING_EMAIL_ACCOUNT_DAILY_LIMIT` (10) |
| Recovery requests per network, whether or not an account matches | 10 per IPv4 address or IPv6 /64, 30 per IPv6 /48 |

When a budget is spent, the message is refused and the user is told to try
again later. When the recovery share is spent, the "forgot" forms say so to
everyone and administrators see **Account recovery emails are paused** in
*Needs your attention* on the Overview and in the attention email. Someone who knows enough user
names and their verified addresses, and has a few networks, can use up the
recovery share for a day: raise `HOSTING_EMAIL_DAILY_LIMIT` if that happens.

Where email verification is required, it stays so when the budget is spent (it is skipped
only when it is switched off, when no email provider is configured or while
all email is paused), so new sign-ups and address changes wait at **Confirm
your email** until the next day. Keep the daily
limit well above what the platform needs, and watch the portal's log for
`not sent: daily_limit` warnings.

## Wikis

Owners create wikis on the dashboard (`/instances/create`) up to
`MAX_INSTANCES_PER_ACCOUNT`, and for each one can:

* open it, see its status, storage and traffic (logs and renaming are for
  administrators);
* start it (the button at the top of a stopped wiki's page and in the wiki
  list), stop, restart, terminate, reset its content, reset its
  administrator's password. Resetting the administrator's password also signs
  that account out everywhere, turns off its two-step verification on the
  wiki (recorded in the wiki's audit log and the portal's moderation
  history) and disconnects it from the portal account it was connected to
  for [platform sign-in](#platform-sign-in): it is the way back in for an
  owner who lost the authenticator app and the recovery codes, who has no
  shell to run `bananawiki reset-two-step` in the tenant;
* invite collaborators with full access or chosen permissions (collaborators
  who may start and stop the wiki also see **Start** in their wiki list), and
  transfer
  ownership (the recipient accepts, and chooses whether the previous owner
  keeps view-only access or none, the default; the previous owner never
  keeps the right to stop, reset, download or delete the wiki). The offer
  lists the wiki's other collaborators with their access, and only those the
  recipient ticks stay on: the others are removed with the transfer, since
  any of them, an account of the previous owner's own among them, could
  otherwise give the previous owner access back. A collaborator whose access
  changed after the recipient saw the offer is removed as well. Any change
  of owner, an administrator's **Move now** included, signs the previous
  owner out of the wiki's platform sign-in sessions and disconnects their
  portal account from the wiki account they connected; signing in through
  the portal again asks for consent and starts over at the connect page (a
  new wiki account, or an existing one with its password). The
  wiki's administrator password is not changed, so the new owner should
  reset it: once a wiki has changed owner (a duplicate an administrator
  makes for another account counts too, and so does any copy of a wiki that
  had changed owner), that reset covers every admin and
  owner account of the wiki (new password, sessions, API tokens, two-step and
  platform links), not only the named one, so administrator accounts the
  previous owner made stop working too, and it deactivates the live invite
  codes those accounts made and every code that grants more than a plain
  member account (recorded as `invite.deactivated` in the wiki's audit
  log), so none of them signs the previous owner up again. It also switches
  off every active webhook (recorded as `api_service.webhook_updated`), as
  each sends the wiki's events to an address the previous owner chose; the
  new owner can review them, rotate their secrets and switch them back on.
  Pages shared with federation peers are unshared (`federation.page_unshared`),
  since a peer may be a wiki of the previous owner's; the pairings and the
  pages received from them stay. A custom domain the wiki had is removed
  when it changes owner (recorded as `domain.removed`), since its DNS stays
  with the previous owner; the new owner claims and proves one of their own.
  Every external plugin is disabled too; a
  running wiki is stopped for this reset (which then runs in a task
  container of its own, with no plugin code loaded) and started again. The
  new owner can review the plugins and switch them back on in the wiki's
  plugin settings. The other administrators then sign
  in once with the new password and choose their own. Suspending the wiki, or suspending, denying or scheduling the
  deletion of its owner's account, cancels a pending offer, and an offer
  can no longer be accepted while any of these holds;
* request restricted features (public access, page builder, a
  [custom domain](#custom-domains) when the platform does not allow one
  already), which an administrator approves, and set up a custom domain with
  the guided page. A wiki files at most 10 requests per feature in 24 hours,
  cancelled ones included, and its page lists the latest 20 (and every
  waiting one); an account asks for at most 10 merges and a wiki makes at
  most 10 ownership offers in 24 hours. A wiki also adds collaborators or
  widens their access at most 100 times and claims at most 20 custom domains
  in 24 hours (administrators' collaborator changes are not counted); taking
  access away, removing a collaborator and removing a domain are never
  refused, and saving a collaborator's access unchanged records nothing;
* download an export of the wiki once it is terminated, when the platform
  allows it (*Owners may download expired wikis*);
* delete the kept data of a wiki they terminated (**Delete data now**), which
  frees its place at once; the wiki can then no longer be restored.

While public access is restricted (by default, for owners who are not
platform administrators) and not approved, a wiki runs with
`BW_FORBID_PUBLIC_MODE=1`: no public mode, and its custom pages (with their
files, redirects and sandboxed documents) are shown only to signed-in members;
anonymous visitors are sent to sign in. Builder pages, custom ones included,
stay members-only while public builder pages are forbidden
(`BW_FORBID_PUBLIC_BUILDER_PAGES`).

A wiki lives `INSTANCE_DURATION_DAYS` (14; 0 = wikis never expire) unless an
administrator extends it or makes it indefinite. Its owner is warned by email
`HOSTING_EXPIRY_WARNING_DAYS` before (3 days and 1 day by default), and told
when it expired. With *Owners may renew their wikis* on (platform settings,
off by default), the owner, or a collaborator allowed to start and stop the
wiki, can renew it in the last 7 days before it expires: it gets a new full
lifetime from that moment, so a wiki lives as long as someone looks after it
and an abandoned one still expires. Other collaborators cannot renew. An end
date an administrator brought forward (or set on a wiki that had none) is not
renewable: the owner asks the platform, and the expiry warning says so. Once
an administrator moves that date later again, or removes it, renewal works as
before.

When a wiki expires or is terminated, it enters the grace period configured
in the platform settings, during which an administrator can restore it;
afterwards its data is deleted. An administrator can pause that countdown:
the data is then kept until the countdown resumes (the paused time is added
to the grace period), and the owner cannot download it meanwhile. The data
kept counts towards the platform's *Maximum total storage*. The wikis of a
deleted account, and those their owner terminated, also keep a place under
the platform's *Maximum wikis* (and, for a new account, the new accounts'
share) while their data is kept and the countdown is not paused, so signing
up, creating a wiki and deleting the account in a loop cannot leave more
wikis on disk than those limits.

**Storage protection.** A customer's wiki that uses more than 110% of its
storage limit is suspended by the maintenance service, which emails its
owner. Since the owner cannot free space while it is suspended, the way out
is for an administrator to raise its limit for a while (**Admin → the wiki →
Limits**): a wiki suspended for storage and nothing else reopens by itself,
at once when the raised limit is saved or at the next maintenance pass, as
soon as it fits within its limit (the limit itself, not the 10% margin), and
its owner is told. A suspension an administrator made, or that of the
owner's account, is never lifted automatically, and nothing reopens while
the owner's account is suspended. An administrator who reactivates a wiki
that is still over its limit is warned that the next pass will suspend it
again.

While a wiki is suspended its owner and collaborators can look at it but not
change it: lifecycle actions, the declared use, feature requests, adding or
changing collaborators, offering a transfer and claiming or verifying a custom
domain are refused until an administrator lifts the suspension. Removing a
collaborator, cancelling a transfer and giving up a custom domain stay
possible.

### Platform sign-in

Every wiki is an OAuth client of the portal, so owners and collaborators sign
in to their wikis with their portal account (`/platform-oauth/login` on the
wiki). Only wikis on the same platform take part; there is no sign-in across
platforms.

Signing in this way is called **SSO** (single sign-on). It is the portal's
OAuth 2.0 sign-in, and it is optional: the portal offers it while **Admin →
Settings → Wiki sign-in with platform accounts** is on, and each wiki and app
chooses whether to use it. It has no accounts of its own. It works with the
hosting platform's accounts, passwords, two-step codes and database
(`hosting.db`), so people sign in with the credentials they use on the portal,
and the wiki or app never sees the password.

The name appears only in that flow: on the **Sign in with SSO** button, on the
portal's sign-in, sign-up and permission pages when a wiki or an app sent the
person there, and in the messages about such sign-ins. Everyone can use the
name they prefer:

* The portal's operator sets `HOSTING_SIGNIN_NAME`. The portal shows it, and
  hosted wikis use it too.
* A wiki's administrators set **Admin → Site settings → Security → Name of the
  sign-in with hosting accounts**, for their wiki only.
* BananaChat and BananaGit have a setting of their own.

A portal with a name of its own (`HOSTING_SERVICE_NAME`) shows that name
instead of "SSO" unless `HOSTING_SIGNIN_NAME` is set.

Release 1.9.7 had these endpoints under `/sso/…` (on wikis `/platform-sso/…`).
Those addresses still answer, for wikis and apps set up with it.

* **Consent**: the portal asks once per wiki and remembers the answer. A
  wiki's owner is not asked. Collaborators are asked, since they are added
  without accepting anything. A wiki can ask again with `prompt=consent`.
* **Every sign-in needs a click**: once consent was given (and on the owner's
  own wikis), the portal still shows a short page, **Continue as *name***,
  like other "sign in with" buttons, so nobody is signed in to a wiki without
  seeing which account it gets. **Use another account** on that page and on
  the consent page signs out of the portal and returns to the wiki's request
  after the next sign-in. No sign-in code is issued without the click.
* **First sign-in on a wiki** opens one page: create the wiki account (the
  portal user name is suggested; when somebody else already has it, the page
  says so and suggests a free one such as `alex2`; the invite code is asked
  unless the wiki has open sign-up). Under the form, the button **I already
  have an account here** opens the form that connects an existing wiki
  account of any name with its password and, when it uses two-step
  verification, its code (counted like a sign-in's). The page keeps what was
  typed when it refuses. A wiki account linked
  to another portal account is never taken over. New accounts follow the
  wiki's own sign-up policy; they have no password of their own until their
  owner sets one under **Settings → Security → Sign-in methods**. Later
  sign-ins through the portal do not ask for the wiki's two-step code (the
  portal asks for its own); sign-ins with the wiki password still do.
* **Sign-in methods** (**Settings → Security** on the wiki): the portal
  connection (connected as, since; **Connect**, or **Disconnect**, which needs
  a password of the account's own and a wiki that also takes passwords), the
  password (set or change), two-step codes and the email address.
* **Confirm with SSO**: wherever the wiki asks for the password
  before a change, a connected account may sign in again at the portal
  instead (`prompt=login`, `max_age=0`). The wiki accepts only the connected
  portal account and an `auth_time` from after the confirmation started, then
  asks for no password for ten minutes. Accounts without a password see only
  this option.
* **Your account → Connected wikis and apps** (`/account/wikis`) lists every wiki and
  every [app](#apps-that-sign-in-with-a-hosting-account) the account signs in to, with the wiki account, the last sign-in and whether the wiki
  asks again: **Sign out** ends its sessions on that wiki, **Remove access**
  also forgets the consent. Both are refused while impersonating.
* **Single sign-out**: *Sign out everywhere* (**Your account → Wiki sign-ins**),
  *Sign out other devices* (**Your account → Signed-in devices**), a password
  change, suspension, deletion or scheduled deletion of the account, a merge,
  removing a wiki's access and a wiki changing owner (for the previous owner)
  are queued as sign-out events
  (`hosting_oauth_signouts`, kept 30 days; a repeated event replaces the
  identical older one, so signing out again and again never grows the queue).
  Each wiki reads its own events (`GET /oauth/signouts` with its client
  credentials, job `auth.platform_signouts`), every 5 seconds while somebody
  with a connected account uses it and every minute otherwise, and ends the
  sessions of the connected wiki account that started before the event, also
  those signed in with a wiki password. After the account's deletion the wiki also drops
  its link, or deletes the wiki account when the administrator chose so
  (see [Deleting an account](#deleting-an-account)). After a change of owner the wiki also drops its
  link between the previous owner's portal account and the wiki account, and
  ends every session of that wiki account up to that moment.
  The wiki does not wait for the event to stop using the link: each sign-in
  through the portal first asks the portal (`/oauth/link-status`) whether it
  still links the two accounts, and drops a link the portal no longer has.
  An account with two-step verification asks again once its code is in, so a
  sign-in left waiting at the code step does not outlast the link.
  *Sign out everywhere*, *Sign out other devices*
  and a password change also drop the account's access tokens at once. Wiki
  sessions cannot be told apart by the portal device that opened them, so
  *Sign out other devices*, and signing out one device in that list, ends those
  of the current device too: a stolen
  portal session leaves nothing behind on the wikis it reached.
* **One sign-out for the suite.** Signing out of the portal (**Sign out**)
  signs the account out of every wiki and app as above, and ends its portal
  sessions on every device. A wiki or an app the account signed out of asks
  the portal to do the same (`POST /oauth/signout` with its client
  credentials and `account_id`; an account that never signed in to that
  client gets the same answer and nothing happens). Apps fetch their own
  sign-outs from `GET /oauth/signouts` with their credentials
  (`hosting_oauth_app_signouts`, events without `wiki_user_id`), so
  BananaChat and BananaGit end their sessions within seconds too.
  **Remove access** signs the account out of that wiki or app.
* **Disconnecting in a wiki or an app** (`POST /oauth/unlink` with its client
  credentials and `account_id`) withdraws the consent here, so the portal no
  longer lists it. The wiki or app ends what the portal opened on other devices.
* **Stay signed in.** The portal's sign-in page has the box: a kept session
  lasts 30 days across browser restarts, any other ends with the browser (and
  after 7 days). Codes and tokens carry the choice (`keep_signed_in` in the
  token response and userinfo); wikis and apps signed in through the portal
  keep their own session as long, so it is chosen once for the suite.
* **Signing out after inactivity.** A session without **Stay signed in** (a
  shared or public computer) ends after `HOSTING_IDLE_MINUTES` (10) nobody uses
  it, on the portal as on the wikis (`BW_IDLE_MINUTES`), BananaChat
  (`BC_IDLE_MINUTES`) and BananaGit (`IDLE_SIGN_OUT_MINUTES`); each counts its
  own activity. Activity is what a person does: opening a page or sending a
  form themselves (browsers mark those navigations `Sec-Fetch-User: ?1`), and
  typing, clicking or scrolling, which the page reports at most once a minute
  (`POST /session/activity`). Requests pages make by themselves (an automatic
  reload, polling) leave the clock running; a browser without `Sec-Fetch-*`
  headers counts every request. When the time is up the open page goes to
  `/session/idle`, which ends the session and shows the sign-in page, so
  nothing stays on the screen; a session another tab kept in use goes back.
  The sign-in pages say under the box what leaving it unticked means.
* **Limits.** A wiki calls the portal's sign-in endpoints (`/oauth/token`,
  `/oauth/userinfo`, `/oauth/link`, `/oauth/link-status`, `/oauth/signouts`
  and the others) from its own address on behalf of all its users, so they
  are not limited per address, nor by the portal's global per-address limit
  (while platform sign-in is off they answer 404 and count against it like
  any other path).
  A code with the wiki's right credentials is always exchanged: visitors who
  make the wiki send codes they made up cannot use up its users' sign-ins.
  What fails is counted instead: one network may send 30 wrong client
  credentials or malformed requests (another `grant_type`, no credentials)
  a minute, after which its requests to these endpoints are refused before
  anything of them is read (the bearer endpoints `/oauth/userinfo`,
  `/oauth/me` and `/oauth/verify` still take a valid token); 60 unknown
  access tokens, beyond which they are refused after a read only; and each
  wiki's refused or missing codes beyond 60 a minute are answered 429.
  Request bodies are limited to 64 KiB. Every other call a wiki makes counts
  against `HOSTING_OAUTH_CLIENT_RATE` (600 a minute by default).
  Linking the same portal account to a wiki again (after the wiki unlinked
  it) is recorded in the moderation log at most once a day per account and
  wiki.

### Acting as an account

**Admin → an account → Act as this user** shows the portal as that account
sees it. It needs your password (or, with two-step sign-in on, a current
code), never applies to administrators, ends by itself after
`admin_act_minutes` (30; **Settings → Acting as an account**), and every start
and end is in the moderation log. `admin_act_notify` (off)
emails the account when it starts.

With **Administrators may sign in to wikis and apps while acting as an
account** (`admin_app_signin`, on) the acting administrator can also open the
account's wikis and apps as it: `/oauth/authorize` issues the code for the
account after a click (the consent page is skipped and nothing is recorded as
the account's consent), the moderation log records the sign-in with the
wiki or app, and the token response and userinfo add
`"act": {"sub": "<administrator id>", "preferred_username": "<administrator>"}`
and `"act_expires_at"` (Unix seconds). Such tokens end with the acting, with
the setting, and when the administrator loses the role; a fresh sign-in
(`prompt=login`) is answered `error=login_required`, and a wiki never links the
account with them. Wikis sign in to the account already linked (never linking
or creating one), show a banner, end the session at `act_expires_at`, name the
administrator in their audit log and refuse changes to the password, two-step
codes, email, sign-in methods and deleting the account. Each wiki can refuse
acting administrators (**Admin → Site settings → Security → Allow hosting
administrators to sign in as users**, on by default).

### Account links

**Admin → Wikis → a wiki → Account links** connects the wiki's accounts to
hosting accounts for their owners, through the runtime (tasks run in the
wiki's container, so each view counts against a per-network limit):

* The page lists the wiki's accounts with their link, role, state, address and
  whether they have a password of their own; **Unlink** drops a link on both
  sides and ends the sessions that came through it.
* **Link one account** (a wiki account and a hosting user name, id or verified
  address) or **Link many accounts**: same user name (any case), same email
  address (verified hosting addresses only; wikis do not verify their
  members' addresses), both, or a list of `wiki_username,hosting_username`
  (or `…,hosting_account_id`) lines, at most 500.
* A **preview** comes first: *will link*, *already linked*, *conflict* (the
  hosting account is linked to another wiki account, the wiki account to
  another hosting account, several candidates, a suspended or pending hosting
  account), *not found*, *skipped* (administrators and owners unless
  **Include administrators and owners** is ticked, suspended or unapproved
  wiki accounts). **Link N accounts** links only the *will link* rows of that
  preview: it is computed again, and when anything changed in between the
  page shows the new preview and links nothing.
* A link is written as a person's own: the wiki's `platform_oauth_links` row
  (by the wiki, which refuses an account linked meanwhile) and the portal's
  `hosting_oauth_account_links` row. The moderation log records who, the rule
  and the accounts (`oauth.admin_linked`, `oauth.admin_unlinked`, and
  `oauth.linked` on each account); the wiki's audit log records it too. The
  person's first sign-in still asks for their consent. **Email the people who
  get a link** sends "Your account is now connected to your BananaWiki
  Hosting account" to hosting accounts with an address.
* **Switch to hosting-only sign-in** sets the wiki's sign-in mode to
  `platform`, refused while an active administrator or owner of the wiki has
  no link.

### Connected accounts

**Admin → Accounts → an account → Connected accounts** lists the account's
accounts in the apps (BananaChat, BananaGit, …) and wikis, at most one in each,
and manages them.

* **Create account** (an app) or **Create an account in a wiki** (by its
  address, with a role): the administrator types the username, which can be the
  same as on the portal or any other. With **If it is taken, use a similar
  one** ticked the app or wiki picks the closest free name (`jane2`); otherwise
  it refuses and names a free one. An account that already exists is never
  connected by its name: that takes its own password, or the
  [account links](#account-links) of the wiki or app.
* **No passwords.** The new account has none and is connected at once. Its
  holder cannot set one (in BananaGit, nor have one reset by email), so a
  borrowed session or mailbox never becomes a second way in around the portal
  and its two-step verification. The first sign-in still asks for their
  consent. An administrator of the wiki or app who sets a password makes it an
  ordinary account. A wiki's administrators and owner may set one, because the
  recovery page needs it. The dialog warns when the hosting account does not
  use two-step verification.
* **Disconnect** asks what happens to the account there:
  * *Keep it, without an owner*: it stays with everything it made. Without a
    password it is closed: its sessions and API tokens end, and BananaGit also
    disables its sign-in, which stops its SSH keys and access tokens, until an
    administrator there gives it a password or connects it again. With a
    password it goes on as an ordinary account.
  * *Delete it too*: as **Delete**.
* **Delete** deletes the account there and keeps the hosting account. What it
  wrote stays, credited to a deleted account. The last administrator of a wiki
  or app is never deleted, nor a BananaGit user who owns repositories or
  packages or belongs to an organization; the page says so beforehand.
* Everything is in the moderation log (`connected.created`,
  `connected.unlinked`, `connected.deleted`, and `oauth.admin_unlinked` for a
  wiki) and in the log of the wiki or app. **Tell the person by email** sends a
  message with the address and the username.

Wikis are changed at once, through the runtime. Apps take a few seconds: they
ask the portal what to do, and the page waits for the answer.

**Both sides have to allow it for an app:**

| Where | Switch | Starts |
| --- | --- | --- |
| Portal | **Admin → Apps → the app → Accounts managed from the portal** | On for approved apps an administrator registered, off for the others |
| BananaChat | **Admin → Settings → Sign-in → Let hosting administrators manage accounts here** | Off |
| BananaGit | `[bananagit] PORTAL_MANAGES_ACCOUNTS = true` in `app.ini` | Off |

It works whatever the app's own sign-up setting says, so BananaGit can keep
registration closed. Switching it on means that the portal's administrators can
create and delete accounts in the app: do it only for a portal you run or trust
with that. They never become administrators of the app this way.

**For an app of your own.** The app asks for its tasks every few seconds with
its client credentials (HTTP Basic), as it asks for sign-outs. The portal never
opens a connection to it.

* `GET /oauth/accounts/tasks` (add `?scope=email` to be told the confirmed
  email address of the accounts to create) answers
  `{"tasks": [{"id", "action", "account_id", "portal_username", "username",
  "similar", "user_id", "created_at", "expires_at"}]}`, or 403
  `accounts_not_managed` while the portal's switch is off. `account_id` is the
  `sub` of the sign-in, `action` is:
  * `check`: nothing to do, just say which account it is connected to;
  * `create`: create `username` without a password and connect it. When the
    name cannot be used, take a similar one if `similar` is true, else refuse;
  * `unlink` and `delete`: only when the connected account is `user_id`.
* `POST /oauth/accounts/tasks/<id>` with `{"status": "done" | "refused",
  "reason", "suggestion", "user"}`. `user` is the account connected afterwards
  (`{"id", "username", "has_password", "is_admin", "blocker", "linked_at"}`)
  or null; `blocker` is why it could not be deleted, if so. Reasons:
  `username_taken`, `username_invalid`, `already_linked`, `account_linked`,
  `not_linked`, `signin_off`, `account_inactive`, `last_admin`, `protected`,
  `owns_repositories`, `in_organizations`, `owns_packages` and `failed`.
* A task is listed until it is answered or 10 minutes old, so carrying one out
  twice must change nothing. An app sees and answers only its own tasks. The
  portal offers the buttons only while the app has asked in the last 90
  seconds: an app that does not want this simply does not ask.

### How members sign in to a wiki

A wiki signs its members in with their wiki accounts, with hosting accounts, or
with both. The wiki's administrators choose under **Admin → Site settings →
Sign-in** (default: both). A portal administrator can override the choice for
one wiki (**Admin → Wikis → the wiki → Sign-in**, or
`bananawiki hosting-admin instance signin-mode WIKI local|both|hosting|wiki` (`platform` is accepted for `hosting`);
`wiki` gives the choice back). The wiki receives it as `BW_PLATFORM_SIGNIN_MODE`
when it restarts, and its settings page shows the mode as set by the hosting
provider.

| Mode | The wiki's login page |
| --- | --- |
| `local` | Wiki accounts only. |
| `both` | Wiki accounts and "Sign in with the hosting portal". |
| `platform` | Hosting accounts only. New members come in through the connect page, which applies the wiki's sign-up policy. |

* Hosting accounts only is refused while nobody has linked a wiki account to a
  hosting account on that wiki (`--force` on the command line skips this): the
  only way in would be the wiki's recovery page.
* The wiki keeps `/login/recovery` for its administrators in `platform` mode
  (password and two-step code, rate limited, always audited). `bananawiki
  signin-mode both` inside the wiki turns the mode back when no environment
  override is set.
* Wiki accounts are never linked to a hosting account by name or email: only
  by the account id, after the person proves the wiki account with its
  password (and two-step code).
* With hosting accounts only, members have no wiki password: they cannot set
  one and a connected account loses the one it had, while administrators keep
  theirs for the recovery page. When the wiki takes passwords again, those
  members are asked to set one at their next sign-in. A wiki's administrators
  can turn this off (**Admin → Site settings → Security**); see
  [security](security.md#sign-in-modes).

### Sign-up from an app

A5 of the BananaSuite sign-in contract: someone without an account signs up
from a hosted wiki's or an app's sign-in page, gets a hosting account (which
works on the portal, every wiki and every app), and lands back in the wiki or
app, signed in.

* **Provider**: `/oauth/authorize` takes `prompt=create` (OpenID "Initiating
  User Registration"). Without a portal session it shows the portal's own
  sign-up form (`/signup`, every rule unchanged: sign-up mode, invite code,
  address off/optional/required, intended use when approval is on, user name
  rules, sign-ups per address and day, terms, bot protection, the first
  account) with one line naming the wiki or app, then continues the same
  request (consent as usual). Closed sign-up shows the sign-in form with
  "Sign-ups are closed." With a portal session `prompt=create` changes nothing.
* A new account that must confirm its address or wait for approval gets those
  pages, with "When that is done, go back to *wiki or app*": the wiki's
  `/platform-oauth/login`, an app's home page (or the origin of its first
  redirect URI), always from the registration, never from the request. An
  address confirmed in the same browser within ten minutes continues the
  request.
* **Metadata**: `/.well-known/oauth-authorization-server` lists `create` in
  `prompt_values_supported` while sign-up is not closed and says
  `"signup": "open" | "invite" | "closed"` (approval does not change it). It is
  cacheable for five minutes.
* **Clients** (wikis in `platform` mode, BananaChat in `hosting` mode):
  `/platform-oauth/login?create=1` (BananaChat: `/login/hosting/start?create=1`)
  starts authorize with `prompt=create`. Their sign-in pages do not link to
  it: with the portal's button on the page there is no "Create an account",
  and whoever has no hosting account yet signs up from the portal's sign-in
  page. The state remembers the flow was a sign-up: on
  the way back an unknown `sub` gets its local account at once, named like
  the hosting account, under the client's own sign-up policy (closed, invite,
  approval). When that is not possible (the name is taken, an invite is
  needed) the first sign-in's create form takes over with the reason. Never
  while acting (`act`).

### Apps that sign in with a hosting account

Other products (BananaChat, BananaGit, a forum, your own app) can use hosting
accounts as an OAuth 2.0 login. Any approved account registers apps under
**Your account → Developer apps** (`/account/developer-apps`); administrators
register theirs there too, or with `bananawiki hosting-admin app create`.

* **Registration**: a name, a description and home page (both shown when
  people are asked to allow the app) and up to five redirect URIs, compared
  exactly. They must be `https://`; `http://localhost`, `127.0.0.1` and `[::1]`
  are allowed for development. The client id is `bwa_…` and the client secret
  is shown once, when the app is created and when it is rotated (which also
  ends every token and code issued so far). Accounts may register
  `oauth_apps_per_account` apps (default 5; administrators have no limit),
  and 10 in 24 hours. **Admin → Settings → Platform sign-in** switches
  registration off.
* **Review**: a new app is `pending`. Until an administrator approves it
  (**Admin → Apps**, or `app approve`), only its owner and administrators can
  sign in to it, and the consent page says so. Renaming an approved app or
  changing its description or home page sends it back for review; redirect
  URIs can change at any time. Denying or suspending an app revokes its
  tokens at once; suspending, denying or losing its owner has the same effect
  on sign-ins. The owner gets a notice (and an email) about the decision, and
  pending apps are one of the administrators' "needs your attention" queues.
* **Protocol**: authorization code with PKCE (S256, required), client
  authentication with HTTP Basic (or form fields), bearer access tokens that
  live one hour (less when issued to an acting administrator), no refresh
  tokens. Endpoints and metadata are at
  `/.well-known/oauth-authorization-server` (`prompt_values_supported`,
  `claims_supported`, `signup`). `prompt=create` opens the portal's sign-up
  first ([Sign-up from an app](#sign-up-from-an-app)). `prompt=login` (also `prompt=login consent`) shows the
  portal's sign-in again, password then two-step code, even with a portal
  session; `max_age=N` (0 to 86400 seconds) does the same when the last
  sign-in is older; any other `max_age` is answered 400. The token response
  and `/oauth/userinfo` carry `auth_time` (Unix seconds of the portal sign-in
  behind the code) and `amr` (`["pwd"]`, or `["pwd", "otp"]` after a two-step
  code), and `act`/`act_expires_at` for an
  [acting administrator](#acting-as-an-account). Wikis get the same. Scopes: `profile` (always; the
  account id as `sub`, and the username) and `email` (asked for, and allowed
  by the person: the verified address, only when the account has one and it
  is not flagged). Apps identify people by `sub` only. They are never told
  whether an account is an administrator, and they cannot call the wiki-only
  endpoints (link, link status, unlink, sign-outs).
* **Consent** is asked once per app and again when it asks for more than was
  allowed. Every later sign-in still shows the **Continue as *name*** page
  (see [Platform sign-in](#platform-sign-in)). **Your account → Connected wikis and apps** lists what each app
  gets and takes access away (which revokes its tokens). Signing out everywhere
  and a password change revoke app tokens too. Deleting an account deletes its
  apps; a merge moves them to the account that remains and keeps the widest
  consent.
* **BananaGit** (a Gitea fork) has an "SSO" login source, and
  **BananaChat** a hosting sign-in mode of its own (`local`, `both`,
  `hosting`); both are apps like any other.

## Administration

`/admin` on the portal (platform administrators):

* accounts: approve, deny, suspend, delete, act as the account
  ([time-limited](#acting-as-an-account)), promote, flag email,
  remove the email address (while addresses are not required), and create,
  disconnect and delete its accounts in the wikis and apps
  ([Connected accounts](#connected-accounts)), and mark it with
  [internal flags](#internal-flags);
* wikis: every lifecycle action above plus suspend (the expiry clock stops),
  extend, set storage limits and upload policy, move between owners,
  duplicate, restart, bulk actions, import an archive (chunked upload),
  quarantine a wiki's plugins and restore plugin snapshots, connect its accounts
  to hosting accounts ([Account links](#account-links)). **Name and owner → Move now** moves a
  wiki at once, without the recipient accepting; owners offer transfers from
  **Collaborators** instead. **Allow** on a feature someone requested
  approves that request. An administrator who opens a customer's wiki page
  (the owner view) is pointed to these tools;
* feature requests, invite codes, banners, merge requests, moderation history
  (kept for `HOSTING_EVENT_RETENTION_DAYS`, 10 years by default, then deleted
  by the maintenance service);
* **needs your attention**: the *Admin* link carries a red dot with the number
  of requests waiting (accounts to approve, wiki feature requests, account
  merges both owners confirmed), the first page after an administrator signs
  in shows a banner, and the *Needs your attention* card at the top of the
  Overview lists every queue with how long the oldest item has waited
  (`/admin/attention` leads there);
* **notification emails** (**Settings → Email** → *Notices for
  administrators*): every administrator with an address (each can opt out on
  their account page) and/or one extra address, **immediately** for each new
  request, as a **digest** at most every N minutes, or as a **daily summary**
  (hour in UTC), for the queues switched on there (all by default; a queue
  switched back on is included at the next check). They are sent by the maintenance service (`attention emails`
  step, every `--interval` seconds, 300 by default), in each administrator's
  language, with the throttling state in `hosting_attention_recipients`. A
  *Send a test email* button (five per hour) checks delivery;
* platform settings: sign-ups (mode and approval), [email](#email), wiki
  lifetime (grace period and renewal), wiki features (who may make wikis
  public or use the page builder, automatic approvals),
  [custom domains](#custom-domains) (who may use them, whether the server is
  ready), URL suffix, default
  limits, the shared GPU speech server, MFA requirements, the REST API
  switch, Google Drive backups, **other apps** (the https addresses of the
  platform's BananaChat and BananaGit for the **Go to** menu, empty by
  default) and **easter eggs** (the banana's sunglasses, the key-sequence eggs
  and its peek into "page not found", each on by default, and the editor of
  the key-sequence eggs as in the wiki: see
  [Easter eggs](features.md#key-sequence-easter-eggs)). Signed-in accounts' finds
  are kept (`account_egg_finds`) and listed on `/easter-egg`; visitors' finds
  stay in their browser and the page lists them from there;
* **main wikis**: see [Main wikis](#main-wikis);
* **platform export and restore**: an encrypted archive of `hosting.db`, the
  portal key, every tenant directory and the wikis' plugin quarantines, and
  the backup key to decrypt it (download it and keep it apart from the
  backups).

### Internal flags

On a platform where anyone can sign up, administrators can mark the accounts
they know ("Internal", "Friends") or want to look at ("To check"), and write down
who the person is, without making them administrators. **Accounts → Internal flags** (`/admin/flags`) creates the
flags: a name, a description and a colour. An account's page (**Internal
information**) sets any number of them, or adds a new one by its name, and the
account's **internal name**, which works with or without flags. The account list
shows both and filters by flag, or by accounts with neither.

They change nothing an account can do, and only the portal's administrators see
them: the account's own pages and data download, the portal API, the wikis and
the apps do not mention them. They are still information about a person: take
them into account when somebody asks you which data you hold about them. The
account's history says who added or removed which flags (`account.flags.added`,
`account.flags.removed`) and that the name changed
(`account.internal_name.changed`), never the name itself. Merging two accounts
joins their flags and keeps the target's name (the source's when it has none);
deleting one removes them.

Each wiki has [its own internal flags and names](features.md#internal-flags) for its
members, which its administrators manage. The portal's are not copied to them.

### Deleting an account

**Delete** on an account's page (and the bulk action on *Accounts*, and
`bananawiki hosting-admin account delete`) asks only what concerns that account:

* the wikis it **owns**, when it owns any: close them, or move them to another
  account;
* its **accounts in the wikis and apps**, when the portal links it to a wiki
  account or it allowed an app (BananaChat, BananaGit, …), listed by name:
  * **Keep them, unlinked** (the default): each wiki and app ends the
    account's sessions and drops the link shortly after; its account there
    stays. With a password of its own it goes on as an ordinary account;
    without one it is closed until an administrator there gives it one or
    connects it again (as after [Disconnect](#connected-accounts)). Event
    reason `deleted`.
  * **Delete them too**: each wiki and app deletes its account within a
    minute. What it wrote stays: wiki pages and their history show
    *Deleted account* as the author, BananaGit shows *Ghost* on its issues,
    comments and pull requests; BananaChat's chats are private and go with
    the account. The last administrator of a wiki or app is never deleted
    this way, nor a BananaGit user who owns repositories or packages or
    belongs to an organization: those stay, unlinked (the wiki's log, the
    app's audit log or BananaGit's system notices say why). Event reason
    `deleted_everywhere`; the portal's moderation history records
    `account.deleted_everywhere` instead of `account.deleted`.
  * **Choose for each one**: one of the two for each wiki and app.

An account with neither gets a plain confirmation. A scheduled deletion
remembers the choice (`accounts.pending_deletion_linked`, portal schema 19, and
`accounts.pending_deletion_choices`, schema 22, for single ones) and applies it
when the time is up; cancelling it forgets it. On the command line,
`bananawiki hosting-admin account delete NAME --linked delete` deletes them too
(`keep` is the default). The bulk action has an *Also delete their accounts in
the wikis and apps* box.

People who **delete their own account** (**Your account → Delete account**) get
the same choice for the accounts connected to it, one by one if they like.
It is optional: without a choice they are kept, unlinked. Their own wikis are
terminated either way. A wiki keeps, unlinked, the account of a member it
suspended, unless **Admin → Site settings** lets suspended members delete their
account: deleting the hosting account is no way around that. Apps learn that the
holder decided from `by_holder` in the event, and apply their own rules.

Only a link made before the deletion is touched, so a portal restored from an
older backup, which sends its events again, never reaches an account linked
since. Wikis and apps from before this feature know neither reason: they only
end the sessions, as before, and keep their accounts linked to a deleted
portal account.

### Main wikis

Administrators keep wikis for the platform (its help centre, a community
wiki) by marking them as **main wikis**: **Admin → the wiki → Main wiki →
Make it a main wiki**, or `bananawiki hosting-admin instance main WIKI on`.
There can be several, and any wiki can be marked, whoever owns it. A main
wiki:

* never expires: its end date goes away and none can be set, and the expiry
  pass skips it even if one is written into the database;
* is never terminated or reset, by its owner, an administrator, a bulk action
  or the command line, until an administrator takes the mark away;
* is not deleted with its owner's account: deleting that account (or
  scheduling its deletion) is refused unless its wikis are moved to another
  account, and a main wiki moved that way stays a main wiki;
* is not suspended automatically for storage (administrators see its usage
  and raise its limit);
* starts first when the maintenance service brings wikis back after an
  update or a reboot.

Main wikis are listed on the Overview, after the requests, and marked in **Administration → Wikis**. One
owned by an administrator is shown as a *Platform wiki*, another as the
*Main wiki* of its owner. Only administrators see the mark: owners,
collaborators, the REST API and personal data exports do not show it, and an
owner who tries to terminate or reset it is told to ask an administrator.
Taking the mark away (recorded in the moderation history, like setting it)
leaves the wiki without an end date until an administrator sets one.

### Go to

The top bar's **Go to** menu, for everyone (signed in or not), lists the main
wikis that are online (running and ready, not expired, their owner's account
in good standing; never a stopped, suspended or terminated one) by name with
their address, then BananaChat and BananaGit when an administrator gave their
https addresses under **Admin → Settings → Other apps** (`goto_chat_url`,
`goto_git_url`; empty leaves an app out). BananaChat is marked "Sign in with
your hosting account"; BananaGit says that this works only for accounts an
administrator gave access, as BananaGit only lets in accounts it allows. The
menu is a `<details>` disclosure, so it works without scripts; `hosting.js`
adds `aria-expanded`, Escape and the arrow keys. With nothing to list it is
not shown.

## Backups

* `sudo bananawiki backup` / `backups …` (see [operations](operations.md#backups))
  cover the portal, every tenant and the static site.
* **Google Drive** (platform settings): daily encrypted platform backups at
  a chosen time to a Drive folder, using a Google service-account key file,
  kept for a configurable number of days. After an incomplete backup,
  retention keeps the latest complete one (known by its name, whatever
  Drive's clock says) and everything newer.
* **Platform export** from the administrator pages, encrypted with the key in
  `HOSTING_BACKUP_KEY_PATH`.

Platform backups (`.bwenc`) are encrypted with AES-256-GCM in 1 MiB
segments, each authenticated on its own (format `BWBACKUP2`), so their size
has no practical limit. A restore still reads the `BWBACKUP1` files of 1.4
to 1.7.3 (one GCM stream, which could not exceed about 64 GiB); 1.7.3 and
earlier cannot read `BWBACKUP2`. A restore refuses a backup file larger than
`HOSTING_IMPORT_MAX_BYTES` (10 GiB by default) and one that unpacks to more
than `HOSTING_IMPORT_MAX_EXTRACTED_BYTES` or holds more than
`HOSTING_IMPORT_MAX_MEMBERS` files (see
[configuration](configuration.md#archives)): set them on the server that
restores before restoring a larger platform. The platform settings warn when
the latest backup is larger than `HOSTING_IMPORT_MAX_BYTES`, and the portal
logs it.

A platform backup also records which wikis have their plugins quarantined,
and a restore quarantines them again; plugin snapshots stay on the host that
took them. A restore only goes onto an installation without wikis, and
prepares each wiki's storage quota as its first start would: no limit of its
own for administrators', apex and unlimited wikis, its plan for the others,
or room for what it restores when that is more (a wiki the runtime agent
held above its plan, which its first start adopts above it again). When a
step fails (a full disk, a quota, `hosting.db` that cannot be written), the
wikis it installed are removed again and the keys stay as they were, so the
restore can be retried.

A wiki that cannot be copied safely does not stop a platform backup. The
backup skips it, or keeps only what fits, and goes on with the others.
`backup_manifest.json` in the archive names every wiki it does not hold in
full, and the platform settings list them with the time of the latest
complete backup; a restore logs them too. Check those wikis before relying on
the backup.

Each wiki has a byte budget: its storage limit (the default limit for a wiki
without one of its own, or the hard limit it was adopted at when the runtime
agent held it above its plan) plus 10% and 64 MiB, with the same budget again
for its database copy. Files over it are left out of a backup. A wiki's own
export, its plugin snapshots and a duplicate of it keep to the same budget
and fail instead when they go over it. Administrators', apex and unlimited
wikis have no budget. Files an import would refuse are left out of an export
and listed in its `manifest.json` (`omitted_files`, `omitted_file_count`).

The whole backup fails, and a scheduled Drive backup is retried an hour
later, only when the platform itself fails: the runtime agent or Docker stops
answering, no wiki's database could be copied, or `hosting.db`, the session
key or the backup file cannot be written (a full disk included). A Drive
backup counts only once it is uploaded.

Imports and platform restores accept only stored or deflated ZIP members that
are neither encrypted nor patched; any other archive is refused.

Tenants are part of every managed update: the updater stops them, and the
maintenance service starts every wiki whose status is `running` again with
the new image. How wikis that do not come back are quarantined, isolated or
cause a rollback is in
[operations](operations.md#wikis-that-fail-under-a-new-release-hosting);
`bananawiki hosting-admin instance quarantine-plugins WIKI` does what the
**Quarantine plugins** button does.

## Portal REST API

Off until an administrator switches it on in the platform settings. Tokens
(`bwh_…`, created under **Your account → API tokens**, shown once, stored as
SHA-256) carry scopes:

| Scope | Endpoints (under `/api/v1`) |
|---|---|
| `account:read` | `GET /me` |
| `instances:read` | `GET /instances`, `GET /instances/<id>` |
| `instances:manage` | `POST /instances/<id>/pause`, `POST /instances/<id>/resume` |
| `admin:read` | `GET /admin/pending-accounts`, `GET /admin/instances` (administrators) |
| `accounts:lookup` | `GET /admin/accounts/lookup?username=` or `?email=`, `POST /admin/accounts/lookup` (administrators; for the linking tools of apps) |

`accounts:lookup` answers `{"accounts": [{"sub", "username", "email",
"email_verified", "status"}], "not_found": [...]}`: user names match in any
case, addresses only when verified (`email` is given only then), `status` is
`active`, `suspended` or `pending`; deleted and denied accounts are never
found. `POST` takes `{"usernames": [...], "emails": [...]}`, at most 500
together. Each lookup is in the moderation log (`api.accounts.lookup`: the
token and how many names, addresses and accounts). Like every call it counts
against the token's 60 requests a minute.

An account holds at most 10 live tokens and creates at most 20 in 24 hours,
revoked ones included; the rows of tokens revoked or expired more than 90
days ago are deleted (their moderation-log entries stay). One wiki is paused,
resumed or restarted by its owner and collaborators (here or on its page) at
most 6 times a minute and 100 times a day; past that the API answers 429 and
the page an error. Only changes that happen are counted (pausing a paused wiki
costs nothing), and resuming is held to the minute only, so a spent day never
keeps a wiki down. A factory reset of the wiki's content stops and starts it,
and switching between easy (BM) and full mode restarts a running wiki (a paused
one gets the new mode in a one-shot task): each counts as one change. Past the
daily limit the API's `retry_after` is the wait until the day's oldest counted
change is 24 hours old. Resetting the wiki's administrator password has a
budget of its own, 3 times a minute and 20 times a day, so pausing and
resuming never uses it up. The wiki's owner has that budget to themselves;
collaborators with the reset permission share a second one, and a previous
owner's resets stay on their own account's count, so nobody else who knows the
password can use up the owner's way to change it. Administrators are not
counted.

The wiki page lists the wiki's accounts at most 20 times a minute per wiki,
and its analytics page answers at most 6 times a minute per wiki: each runs a
task in the wiki's container. On a wiki that is not running (or is held
offline as above) each is a one-shot task container, so together they are also held to 100 a day per wiki; past
that the wiki page shows without the account list and the analytics page says
analytics are unavailable, until the wiki runs again or the day moves on.

`GET /api/v1/status` answers without a token. Each wiki's own API is
separate; see [API](api.md).

## Help centre and legal pages

The portal ships a help centre (`/help`, in English, Italian and German like
the rest of the portal, in `bananawiki/hosting/content/`). Every link of the
portal to the terms of service and the privacy policy (the sign-up form, the
new-terms page, the wiki forms, the help centre) goes through `/terms` and
`/privacy` (`/compliance` is the terms), which redirect to your pages:

* **Your own addresses:** set `HOSTING_TERMS_URL` and `HOSTING_PRIVACY_URL`
  (absolute `https://` addresses, or `http://` for an onion address; both
  or neither; they may be the same page), plus a pair for each other
  interface language whose versions you publish: `HOSTING_TERMS_URL_IT` and
  `HOSTING_PRIVACY_URL_IT` for visitors whose portal language is Italian,
  `HOSTING_TERMS_URL_DE` and `HOSTING_PRIVACY_URL_DE` for German (any other
  visitor gets the address above).
* **The static site (default):** without those settings, `/terms/` and
  `/privacy/` on the base domain, or `/terms/index.it.html` and
  `/privacy/index.it.html` in Italian; German visitors get the English
  pages. A managed install serves `/opt/bananawiki/site/` on the base
  domain and never overwrites it: put your home page and legal pages there,
  in English, and in Italian if you publish an Italian version.
  Without a base domain the links lead to the help centre.

The name the platform goes by in its pages, its emails and authenticator apps
is `HOSTING_SERVICE_NAME` (default `BananaWiki Hosting`); the footer keeps
naming the software and its version next to the source link.

The sign-up form records the version of the terms each account accepted:
`HOSTING_TERMS_VERSION`, the version date printed on the terms and privacy
pages you publish. Unset, only the date of the acceptance is recorded: the
portal never guesses which pages, or which effective date, you publish. Set
it together with `HOSTING_TERMS_URL`: with your own addresses and no version,
the portal logs a warning at start. Neither setting asks accounts to accept
anything again; only `HOSTING_TERMS_REQUIRED_VERSION` does (below). To publish
new terms:

1. Publish the new pages with their version and effective dates, and
   set `HOSTING_TERMS_VERSION` to the new version date in `config/app.env`
   (restart the portal): from then on new accounts accept the new version.
2. Tell account holders as your terms require (by email or with a portal
   banner).
3. To have existing accounts accept the new terms explicitly, set
   `HOSTING_TERMS_REQUIRED_VERSION` to that version date in `config/app.env`
   on the effective date and restart the portal. Every account that accepted
   an older version, or none (accounts an administrator created, or older
   ones), is then sent to **New terms of service** (`/account/terms`) before
   anything else in the portal, and its API tokens and its sign-ins to
   hosted wikis are refused until it accepts; accepting records the version
   and an `account.terms_accepted` entry in the moderation history. Someone
   who does not accept can still download their data, revoke their tokens,
   delete their account or sign out. Left unset, nobody is asked, and the
   terms' own change clause applies. A required version later than
   `HOSTING_TERMS_VERSION` could never be accepted: the portal (and its
   maintenance service and command line) refuses to start with it and says
   so, rather than quietly asking for an older version.

The contact address shown to customers is `HOSTING_CONTACT_EMAIL`.
