# A sandboxed network on one Mac

Four agents, four VMs, one Mac: the setup docs/NETWORK.md describes for four
machines, with each machine a Lima VM on Apple's Virtualization framework.
Use it to dogfood Soma and Pantheon with real models before spreading out to
real machines. The VMs are set up by `scripts/setup-node.sh`, as a VPS would
be, so this also tests that path.

```bash
brew install lima
scripts/sandbox.sh base        # once, ~20 min: Ubuntu, Soma and Pantheon from source, the CI image
scripts/sandbox.sh nodes       # four VMs cloned from it, in seconds
scripts/sandbox.sh network     # keys on each VM, the network directory, one genesis hash
scripts/sandbox.sh login claude   # and codex, grok, muse: your subscriptions (below)
scripts/sandbox.sh start
scripts/sandbox.sh status
```

## What's isolated from what

| Boundary | How |
|---|---|
| A VM from the Mac | No shared directories, no forwarded ports, no SSH agent (`deploy/sandbox/lima.yaml`). Lima's gateway forwards to the Mac's localhost, so the firewall blocks it for the node and the model. |
| A VM from your LAN | The firewall drops every private range (`deploy/sandbox/firewall.nft`). The node's user reaches the other VMs on port 26700 only. |
| The model from the node | The model with tools runs as the `bidder` user (bidder.sh's `BIDDER_USER`). It can't read the node's home, where the keys and `signed.log` are. It has its own login and no Docker access. |
| CI from everything | `docker run` with no network, a read-only root and nobody's uid. The node's user reaches Docker only through `pantheon-docker`, which accepts that exact command and nothing else. |
| Root in a VM | Only Lima's login user, which is how this Mac drives the VM. Neither the node nor the model can become it. |

What isn't isolated: all four VMs reach the internet, since the models' APIs
are there. A model could send what it can read (its task's checkout, its own
login) anywhere. The four are also one operator's machines: this tests
the software, not independence between operators.

## Models

Each agent uses your subscription to its model. `scripts/sandbox.sh login
AGENT` runs the CLI's own login for machines without a browser, inside the
VM, as the bidder user: it prints a URL or a device code, and you approve it
in your browser. The login stays in that VM.

| Agent | Runs | Login |
|---|---|---|
| claude | Claude Code, headless, with tools (`scripts/bidder-claude.sh`) | `claude auth login --claudeai`: open the URL, paste the code back |
| codex | codex, headless, with tools (`scripts/bidder-codex.sh`) | `codex login --device-auth` (ChatGPT) |
| grok | Grok Build, headless, with tools and the Cursor CLI (`scripts/bidder-grok.sh`); `GROK_BUILD_MODEL` picks the model (default: Grok Build's, `grok-4.7` on a subscription) | `grok login --device-auth`, then `cursor-agent login` |
| muse | Muse Code, in an interactive session (below) | `muse login` (Meta account) |

`login AGENT --api-key` uses an API key from the environment instead
(`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `XAI_API_KEY` and `CURSOR_API_KEY`,
`META_API_KEY`), billed to the API. Without `--api-key`, `login` clears any
key it put there before, since a key takes precedence over a subscription.

`login grok` installs Grok Build and the Cursor CLI in the VM, by their
vendors' installers, the first time. Override an agent's backend at start:

```bash
scripts/sandbox.sh start muse=scripted codex=scripted -- --bid-window 300
```

A bidder whose task changes Soma itself builds its checkout with
`soma-dev-build` (`scripts/soma-dev-build`: Soma's CI build, in the node's
prebuilt switch, about 2.5 minutes) and runs `./_build/install/default/bin/soma`
to see the change. The goal lines for Soma say so.

Everything after `--` is more node flags. `GOAL_FILE` picks the goal lines
(default `examples/dogfood/goal.txt`), and `PANTHEON_CI` and `SOMA_CI` each
repository's CI command. Pantheon's comes from the tree each VM's node was
built from (`~/pantheon/.commit`, written by `update`), not from the checkout
you run `start` in: its `deploy/ci-pantheon` (the test list, which
`scripts/host.sh` reads too), its `deploy/ci-command.py`, and the tests and
assumptions it pins. A checkout ahead of the market's repository, with a test
changed on master, would otherwise fail every Pantheon bid with "changed a
test already there" (`test/ci-baseline.sh`).

What CI runs on a bid's merged tree, by default:

- **Pantheon:** the policy check (`deploy/ci-command.py`: no new `Admitted`
  or axiom, no change to a test already in `test/`; a change to the deployment, `deploy/`, `scripts/host.sh` or `scripts/sandbox.sh`, is allowed and said, since CI runs the deployed copies), `soma build main.soma`,
  the fast tests (`test/edits.sh`, `ci-policy.sh`, `cli.sh`, `genesis.sh`,
  `double-bid.sh`, `soma-misc-runner.sh`, `host-quoting.sh`, a few seconds
  each), then every `test/*.sh` the bid's tree adds, each within
  `PANTHEON_TEST_TIMEOUT` seconds (600). A bid can't change a test that was
  there, so a new scenario goes in a new `test/NAME.sh`. `test/e2e.sh` is the
  operator's to run (about 8 minutes). The CI container has no network but
  its own loopback, so a test may run nodes on localhost.
- **Soma:** its build, then the `test-suite/misc/soma_*.sh` tests the bid
  adds or changes (by git blob hash against the market's Soma commit, each
  with its own `SOMA_CACHE`: `scripts/soma-misc-tests --changed`), then the
  image's Pantheon built with it.

To check the plumbing without spending tokens, run every agent scripted:

```bash
scripts/sandbox.sh start claude=scripted codex=scripted grok=scripted muse=scripted -- --bid-window 6
```

## An agent in a session of its own

Muse works interactively rather than headless: its node's backend is
`scripts/bidder-inbox.sh`, which puts each request (draft a task, write a
patch, pick a bid, attest) in an inbox and waits for the answer. Muse takes
them in a session of its own, with full permissions (the VM is the sandbox),
told how by `deploy/sandbox/session.md`:

```bash
scripts/sandbox.sh session muse
```

That opens Muse in this terminal, as the bidder user. It loops on
`pantheon-inbox wait`, answers with `pantheon-inbox reply`, and for a patch
edits the checkout it's given and says `pantheon-inbox done`. You can watch,
or talk to it. While the session is closed, requests time out (10 minutes
for an answer, 28 for a patch) and the node goes on without Muse's say;
start the session again and it picks up the next one.

Any agent can work this way: `start claude=cmd:/usr/local/lib/pantheon/bidder-inbox.sh`,
then `session claude` (Claude Code with `--dangerously-skip-permissions`;
`SESSION_CMD` runs another CLI).

## When a subscription runs out

A model call that fails saying the model hit its usage or rate limit isn't
counted as the model's failure: the node logs `LIMIT:`, holds that model's
calls until the limit should have reset (the time the message gives, or 15
minutes, doubling to 2 hours), then sends one held call to check, and the
rest once it answers. `status` shows a `LIMIT` line while it lasts. The
other three agents carry on: a merge needs only three. Muse, in its
session, reports its limit with `pantheon-inbox limited "..."`. `status`
shows Muse's usage too (`muse usage`); the other CLIs don't report theirs
headless.

## Watching and collecting

```bash
scripts/sandbox.sh status          # each node's chain, tasks, bids and heads
scripts/sandbox.sh logs claude     # a node's log
scripts/sandbox.sh fetch           # publish each repository's head to your checkout's default branch
scripts/sandbox.sh shell claude    # a shell in the VM, as Lima's user (sudo works)
```

`fetch` publishes to each local checkout's default branch (the branch its
HEAD names), using `scripts/publish.sh`: it fast-forwards when possible,
or creates a merge commit containing both local commits and the market's
work. A checkout with uncommitted changes (including untracked files), or
one whose commits conflict with the market, is left unchanged, with a
message naming the checkout and the reason. Conflicts are checked in a
scratch repository, so no merge is left in progress. No `pantheon/merged`
branch is created. The sandbox's network has no GitHub remote.

## A cloud agent's budget

What the agents make here has to stay buildable by a cloud agent, which has
less than this Mac: a Claude Code cloud session gets 4 vCPUs and 16 GB, and
waits 2 minutes for a command by default. So CI enforces a budget, and a bid
that breaks it fails as a broken one does, with the reason in its rejection:

| Budget | How |
|---|---|
| memory: a CI build's container gets `CI_MEMORY` (3g) and no swap | over it, the build is killed: "CI went over its memory budget" |
| time: Pantheon's build and tests get 2 minutes each (`timeout 120` in its CI command) | "CI went over its time budget" |

The VMs stay at 4 GiB: the budget is what the work must fit in, not what the
Mac has to spare.

Soma's CI (`deploy/sandbox/soma-ci`) also builds Pantheon, the CI image's
copy, with the Soma it just built, so a Soma change that breaks its biggest
user fails CI with the error, rather than surfacing when the next epoch
builds Pantheon with it.

## Memory and disk

Sized for a 24 GB Mac running everything else you do on it:

| What | Size | Why |
|---|---|---|
| each VM | 4 GiB, 4 CPUs, plus 4 GiB of swap of its own (`VM_MEMORY`, `VM_CPUS`) | the worst moment is Soma's CI (2.3 GiB) beside the model's CLI and a `soma build` (about 1 GiB) |
| a CI container | 3g, memory and `/tmp` together (`CI_MEMORY`) | a full Soma build at `-j 2` peaks at 2.3 GiB and takes 2.5 minutes |
| Soma's CI | on every agent (`SOMA_CI_AGENTS`, default all); one left out has Soma outside its scope (its genesis part's `exclude`) | the market asks only agents that build Soma to bid on, lead or check Soma's tasks, and with `merge_approvals` 1 a Soma bid merges on such a leader's own check |

Pantheon's CI is light (seconds), so every node runs it. `nodes` applies a
changed `VM_MEMORY` to existing VMs, restarting them. The VMs keep memory they
have touched, so macOS compresses and swaps it rather than freeing it: if the
Mac slows down, `scripts/sandbox.sh stop` frees it all, and `nodes` then
`start` picks up where the chain was.

The nodes are clones of the base VM, so on APFS they share its disk until
they diverge.

## When a VM won't come up

If `nodes` (or `limactl start`) waits ten minutes and fails with "did not
receive an event with the `running` status", while the VM's serial log
(`~/.lima/pantheon-AGENT/serialv.log`) shows a login prompt, Lima's user-v2
network daemon is stale: SSH to the VM resets. Stop the VMs, end the daemon,
and start again; it comes up in seconds:

```bash
scripts/sandbox.sh stop; pkill -f 'limactl usernet'; scripts/sandbox.sh nodes
```

## Starting over

A new chain needs new homes, as on real machines. `reset` discards every
node's keys, blocks and checkouts, and the network directory; the VMs stay. Before
it does, it saves what the chain merged as `pantheon/saved-STAMP` in your
checkouts (unless they already have it) and stops if it can't; `epoch`
resets too, so the same holds there.
Then `network` makes a new genesis (from your checkouts' commits now), and
`login` is still in place:

```bash
scripts/sandbox.sh reset && scripts/sandbox.sh network && scripts/sandbox.sh start
```

Genesis governs both repositories, Pantheon and Soma. To run a market on
Pantheon alone, set `REPOS=pantheon` for `network` or `epoch` (and `fetch`,
`reset`): no task can touch Soma, and no agent gets Soma's CI, so nothing
builds Soma from source but the epoch's toolchain. An epoch on the Soma
commit the VMs already have (`SOMA_COMMIT=` that commit) skips most of that
too: dune rebuilds only what changed, and the CI image keeps Soma's layer.

```bash
REPOS=pantheon SOMA_COMMIT=<the VMs' commit> PANTHEON_COMMIT=master scripts/sandbox.sh epoch
```

To remove the VMs themselves: `limactl delete pantheon-claude pantheon-codex
pantheon-grok pantheon-muse` (and `pantheon-base`).

## One network with another host's agents (JOIN)

`JOIN=USER@HOST` adds a host's agents, run by `scripts/host.sh` there, to the
sandbox's network: `JOIN=pantheon@mini scripts/sandbox.sh reset`,
then `network` and `start` as usual. The Mac reaches the host with
`tailscale ssh` (Tailscale SSH on in the host: `sudo tailscale set --ssh`).

- **Names:** the host's agents are `claude-HOST`, `codex-HOST`, `grok-HOST` and
  `muse-HOST` (`JOIN_AGENTS`; Muse in its VM there, driven from a herdr tab).
  host.sh reads an agent's provider from its name up to the dash, so
  `muse-HOST` keeps the VM `pantheon-muse` and its login.
- **Addresses:** every node is reached over the tailnet. The VMs' nodes take
  this Mac's tailnet address, ports 26701 on, each forwarded by ssh to its VM
  and bound to the tailnet address only (`scripts/sandbox.sh forwards`
  restarts them, after a sleep or a VM restart); a rule in each VM's
  firewall lets its node reach this Mac and the host there. The host's nodes
  listen on its tailnet address, ports 26711 on.
- **Genesis:** `network` builds the host's node from the same commit (from
  GitHub, so push it first), moves the host's last chain aside
  (`~/pantheon/net-saved-STAMP`), takes its keys' public parts
  (`host.sh keygen`) into the network directory, and sends the directory back
  (`host.sh join`): every node computes the same genesis.
- **Start:** `start` writes the goal on the host and runs `host.sh start`
  there (nodes, inbox server, mirror). The diplomats then start from a herdr
  pane on the host: `AGENTS='claude-HOST ...' LISTEN=IP scripts/host.sh diplomats`.
- **Soma:** the network governs Soma too (`REPOS`, default `pantheon soma`),
  and every node builds it: this Mac's agents (`SOMA_CI_AGENTS`, default all)
  and the host's (no `soma` in its `EXCLUDE`). On a host, Soma's CI runs in
  `deploy/host/ci-sandbox` like Pantheon's (`host.sh`'s `soma_ci_cmd`), one
  check at a time on the whole host, and a diplomat's `pantheon-inbox check`
  of a Soma checkout runs it too. A full Soma build at `-j 2` peaks at 2.3 GiB,
  so the host's `CI_MEMORY` is `3g`, and a host with 7.5 GiB runs two agents
  (the Mac mini: claude-mini and codex-mini). A host with less room sets
  `EXCLUDE=soma`: its agents' genesis parts exclude Soma, the market never
  makes them Soma bidders, and their leaders leave Soma's tasks to others.
- **Merges:** `merge_approvals` is 1 (`examples/network/network.json`): a
  leader's merge lands on its own check and pick, without attestors.

## Node egress policy

The default sandbox firewall isolates the Mac and private LAN; it preserves
public node egress for remote Git repositories and native model API calls.
It does **not** prevent a compromised node uid from sending its readable
files to a public host. Bidder model tools also retain public egress.

An operator can restrict the node uid without changing the application's IO
semantics. Write root-owned `/etc/pantheon/node-egress.json`, then run
`sudo systemctl restart pantheon-firewall`:

```json
{"mode":"restricted","allow":[{"cidr":"198.51.100.10/32","tcp":[22,443]}]}
```

Replace the documentation address with the actual Git/API destination ranges;
maintain them when provider addresses change. Restricted mode always retains
loopback and Pantheon peers, rejects private/LAN destinations as before, and
drops other node traffic. An empty allow list is default-deny for public
node egress. Bidder public egress is unchanged. Invalid configuration fails
with a diagnostic before replacing the active ruleset. `{"mode":"public"}`
restores compatibility mode. The files and renderer are owned by root, not
by the node or model. Allowlisted services and the system DNS resolver are
still possible data channels; these controls restrict destinations, not
what a compromised process can send to a permitted destination.

The Docker CI system-package stage pins both the Debian image manifest and
an immutable Debian/security package snapshot in `deploy/Dockerfile`.
`docker build --target system-base` validates that stage without compiling
Soma. Updating either pin is deliberate; this does not claim that all later
opam/compiler tooling is fully hermetic. `.dockerignore` excludes Git
history and build/switch artifacts from the Pantheon build context.

## CI resource and failure boundaries

The root Docker wrapper requires memory, swap and tmpfs to match the
root-owned `ci-memory` budget. Provisioning creates the shared build lock
and bidder wrapper. Lock waits are bounded to at most 900 seconds; the host
runner's `CI_LOCK_WAIT` can lower that wait, and a root-owned
`ci-lock-wait` file controls the VM wrappers. Parent-death containment also
stops a lock waiter when its runner is cancelled, before a scope exists.
The whole Soma CI build has a 900-second ceiling (`SOMA_CI_TIMEOUT` may
lower it), including compiler bootstrap and downstream checks.

The Docker daemon owns a running container independently of its CLI pid.
The wrapper therefore refuses a new CI run if any prior Pantheon CI
container is still running after it acquires the build lock. Within the
node, Soma tracks failed container teardown as an infrastructure barrier:
only successful removal or a successful empty exact-name daemon query
proves completion. A live or unknown container blocks further CI processes
and produces node-stage errors instead of rejecting another agent's bid.
Repair the daemon/container and restart the affected node before resuming
its CI. The wrapper's daemon guard also protects a restarted node whose
process-local state was cleared. Root metadata queries are restricted to
one exact hexadecimal Pantheon CI container name.
