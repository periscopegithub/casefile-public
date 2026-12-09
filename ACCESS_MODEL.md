# Ontograph access model

Who can sign in, what each person can read, who may change what, and who may approve a change.
The rules live in `src/harbor/org_rules.py` (the Team tree and the approval rules),
`src/harbor/org_store.py` (Teams, users and grants), `src/harbor/auth.py` (sign-in),
`src/harbor/source_policy.py` (the reader rules) and `src/harbor/approval.py` (approval checks).
Quoted sentences are the exact text the server sends.

## Teams

- **Id:** `T` and a zero-padded number (`T0001` to `T9999`, then 5 digits), given by the system,
  never changed.
- **Fields:** `department`, `market` and `region` (each trimmed, 1 to 80 characters) and a
  function:

  | Function | Label | Can approve |
  |---|---|---|
  | `read` | Read only | no |
  | `read_approve` | Read and approve | yes |
  | `global_approver` | Global approver | yes |

- **Root:** exactly one active root Team. `harbor init` creates `T0001`, "Head office", "Global",
  "Global", function `read_approve`. The tree can be any depth.
- **Label:** `<department> <market> <region> (<Team id>)`, for example "Intel unit Singapore APAC
  (T0003)". Lists sort by region, then market, then department (ignoring case), then id.
- **Tree edits** (system admins only):
  - add a child under any active Team ("A Team can't be added under a removed Team.");
  - edit the fields and the function;
  - move a Team to a new parent. Refused: "The root Team can't move.", "A removed Team can't
    move.", "A Team can't move under itself.", "A Team can't move under one of its own
    descendants.", "A Team can't move under a removed Team.";
  - remove a Team. Only an active Team that is not the root and has no active child Teams and no
    active users: "The root Team can't be removed.", "A Team with active child Teams can't be
    removed.", "A Team with active users can't be removed.". Removal is soft: the Team keeps its id,
    its data source is labelled `<label> (removed)`, grants that name it stay, and "A removed Team
    can't be changed."

## Users and sign-in

- **Staff id:** matches `^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$` ("Staff ids use letters, digits, dot,
  underscore or hyphen (up to 40)."), is unique ignoring case and never changes.
- **Fields:** display name (1 to 120 characters), an optional sign-in e-mail (unique, stored in
  lower case), at most one Team, the system-admin flag and active. Users are never deleted, only
  deactivated, and "At least one active system admin must remain."
- **The system-admin flag** opens the admin screens and `/api/admin/*` only. It gives no data access
  and no approval rights: an admin reads and approves through her Team like everyone else.
- **AI administrators** are separate: `HARBOR_AI_ADMIN_IDS`, or `HARBOR_PERSONAL_OWNER_ID`
  (`local-developer`) when that list is empty. They manage Organisation AI on `/settings/ai`.
- **Sign-in:**
  - Development mode: the development token signs in as `local-developer`, whom `harbor init`
    creates in development mode as an active system admin in T0001. `HARBOR_DEVELOPMENT_USERS` maps
    more staff ids to tokens of at least 32 characters.
  - Supabase mode: the user is found by her verified e-mail, matched to her sign-in e-mail.
  - An unknown or inactive identity gets 403 "Your account isn't set up in Ontograph. Ask a system
    admin."
  - An active user without a Team can use `/api/session`, and `/api/admin/*` if she is a system
    admin. Everything else answers 403 "Ask a system admin to assign you to a Team."

## Data sources and access

- **Every stored value carries exactly one data source:** entity names and property values (each
  candidate value, and the primary value), links (their properties included), source documents
  (evidence) and uploads. Proposals, tasks, notes, hypotheses and dashboards carry their author's
  Team. History rows copy their record's sources.
- **The registry** holds two kinds of source:
  - `team`: one per Team, with the Team id as its id, created with the Team;
  - `seed`: the 15 sources that `harbor seed` registers. Agencies get `seed-<slug>` (for example
    `seed-cnb-surveillance`, `seed-mas-tip-off`), the seven text categories get `seed-text-<slug>`,
    and "Ontograph seed" is `seed-ontograph-seed`.
- **Access:**
  - A Team always reads its own Team source. Team setup shows it as a ticked, locked row: "Own team
    — always readable".
  - Every other source needs an explicit grant. Nothing is inherited through the tree.
  - The readable set of a user is her Team's id plus her Team's grants. Inactive users and users
    without a Team read nothing.
  - **"Ontograph seed"** is readable only by a Team that reads every seed source; Team setup says
    "Reads nothing unless this Team reads every seed source." beside it. Its rows hold values that
    the agencies' sources would otherwise hide.
- **The access list** on Team setup has two sections: "External sources" (the seed sources by
  label) and "Teams" (Team sources in the Team order above, removed Teams marked "(removed)").
- **Replicate:**
  - **Replicate parent** proposes the parent's grants plus the parent's own source. It is disabled
    for the root ("This Team has no parent.").
  - **Replicate all children** proposes, for every active Team below at any depth, its grants plus
    its own source, all combined. It is disabled when there is none ("This Team has no Teams below
    it.").
  - Both **replace** the selection. The Team's own source stays implicit and never shows as a
    change. A was/now dialog lists what is added and removed; nothing is saved until **Confirm**.
    Confirm sends the access version it previewed and gets 409 "Someone changed this Team's access;
    reload." if the list changed meanwhile. When nothing would change, the screen says "No changes —
    the selection already matches."

## Reader rules

One implementation, `src/harbor/source_policy.py`, decides what a reader sees:

- An entity is visible only if it has a readable name (the primary name's source is readable, or
  some name candidate is).
- The value shown for a property is the pinned value if pinned and readable; otherwise the primary
  value if readable; otherwise the latest readable candidate (by source date, newest first, then by
  when it was recorded).
- A link is visible only if its source is readable and both ends are visible.
- A source document or an upload is visible only if its source is readable.
- A value the reader can't read is **absent**: no placeholder, count or hint. This holds in detail
  views, lists, search, sort, filters, totals and per-type counts; in graph degree and node size,
  comparisons, timelines, history and the change feed; in exports and in the co-pilot's tools, view
  context and suggestions.
- A hidden id and an unknown id get byte-identical answers.

## Stamping: the source of a change

| Change | Source of the new values | Source date |
|---|---|---|
| An approved proposal (any action type) | the proposer's Team at the time she proposed | the proposal's source date (optional; default the proposal date) |
| An approved dataset revision | the Team of the revision's creator | the approval date |
| A proposal made by a trigger | the Team of the approver who activated the trigger, at firing time | the firing date |
| Merge, unmerge, type migration, value selection | kept from the existing values | kept |
| `harbor seed` | each value's seed source: the agency of its attribute value or link; a text row's text category; "Ontograph seed" for a base value that no agency attribute repeats (and for the snapshot and the entity and registry rows' evidence) | the date the seed records for the value, if any |

Proof is optional. A proposal may cite one source document and a quote; the quote must be in the
stored text. Custom action types may still require proof.

## Approvals

- A Team **can approve** when its function is `read_approve` or `global_approver`.
- The **Teams above** a Team are the active Teams from its parent up to the root, in the tree as it
  is when the decision is made.
- Approver A may approve an item drafted by proposer P, whose recorded Team is T_P, only if A is not
  P, A is active with an active Team T_A, and at least one rule holds:
  - **(H)** T_A is above T_P and can approve;
  - **(G)** T_A is a global approver and T_P is not;
  - **(F)** no Team above T_P can approve, and T_A is a global approver.

  When several hold, the first of H, G, F is recorded. If T_P has been removed, only F applies.
- **Read rule:** A must also be able to read every existing record and source document the item
  refers to (targets, link ends, cited documents).
- **Applies to:** proposals of every action type except `automatic` task-only types (which the
  reserved actor `automatic` approves at once); dataset revisions; type changes; action-type and
  trigger version activation (the activator of a trigger must also be on a Team that can approve);
  quality policy activation; summary publication; import approval. Nobody approves her own change.
- **Why an approver can't approve** (checked in this order):
  1. "You proposed this change" (staff ids compared ignoring case);
  2. "Your account isn't set up in Ontograph. Ask a system admin." (the approver is inactive);
  3. "Ask a system admin to assign you to a Team." (the approver has no active Team);
  4. no rule holds: "Your Team can't approve changes" when the approver's Team is above the
     proposer's Team (so it is read-only), otherwise "Only a higher Team or a global approver can
     approve this change";
  5. "You can't read every record or document this change touches" (the read rule).
- Items that are not proposals (dataset revisions, versions, summary runs, import batches) are
  judged by their creator's current Team.

## Who may write

| Action | Who |
|---|---|
| Propose any action type; notes; own saved views; conversations; dataset uploads, previews, mappings and pipeline drafts; quality policy drafts; summary definitions and preview runs; own dashboards; trigger and action-type drafts; type-change proposals | any active user with a Team |
| Every approval, rejection and activation listed above | an eligible approver |
| `/api/admin/*` | system admins ("System admins only.") |
| Organisation AI administration | AI administrators |

The server sets every actor, Team and source id; it never takes one from the client.

## Who sees what

| Record | Visible to reader R when |
|---|---|
| Entities, properties, links, source documents, uploads | the reader rules above |
| Proposals | R proposed it, or R is an eligible approver (ignoring the read rule), or R reads the proposer's Team source and every record it refers to |
| Tasks, notes, hypotheses | R reads the author's Team source; hypothesis citations R can't read are removed |
| Audit events | the target is visible |
| Merges | both entities are visible |
| Record history, violations | the record is visible; values follow the reader rules |
| Change feed and live updates | entries filtered by the rows above; empty entries skipped |
| Shared dashboards | R reads the author's Team source; panel data filtered for R |
| Summaries and runs | R reads every source of the run's inputs |
| Datasets, pipelines, quality definitions | definitions are visible to users; rows and previews follow the reader rules |
| Triggers | definitions are visible to users; firings follow record visibility |
| Types, action types | visible to users |
| Conversations and turns | the owner only; a turn is hidden when the source of anything it refers to becomes unreadable |
| Admin events, the data-source registry | system admins only |

## The standard test org

The tests (`tests/org_fixture.py`) and the QA server's `--org` option build this org:

```
T0001 Head office / Global / Global            read_approve (root)
├─ T0002 Narcotics / Singapore / APAC          read_approve
│  └─ T0003 Intel unit / Singapore / APAC      read
├─ T0004 Financial crime / Singapore / APAC    read
└─ T0005 Compliance / Global / Global          global_approver
   └─ T0006 Audit / Hong Kong / APAC           global_approver
```

| Staff id | Team | Notes |
|---|---|---|
| `local-developer` | T0001 | system admin |
| `ana` | T0003 | |
| `ben` | T0002 | |
| `cara` | T0001 | |
| `vic` | T0004 | |
| `gil` | T0005 | |
| `hal` | T0006 | |
| `zoe` | none | system admin |
| `ida` | T0003 | inactive |

Grants: T0001, T0005 and T0006 read every source. T0002 reads T0003 and every seed source. T0003
reads CNB Surveillance (`seed-cnb-surveillance`) and SPF (`seed-spf`). T0004 reads MAS Tip-off
(`seed-mas-tip-off`).

Who may approve whose change (`tests/test_approval_truth_table.py` asserts every row):

| Proposer | Allowed approvers | Refused |
|---|---|---|
| ana | ben (H), cara (H), local-developer (H), gil (G), hal (G) | vic, ana |
| vic | cara (H), local-developer (H), gil (G), hal (G) | ben |
| ben | cara (H), local-developer (H), gil (G), hal (G) | ana, vic, ben |
| cara | gil (G and F), hal (G and F) | local-developer (same Team, not above), ben, ana, vic, cara |
| gil | cara (H), local-developer (H) | hal (the proposer is a global approver and a Team above can approve), ben, ana, vic, gil |
| hal | gil (H), cara (H), local-developer (H) | ben, ana, vic, hal |

`ida` (inactive) can never approve or propose, and `zoe` (no Team) can't approve. In a variant where
T0001 is set to `read`, hal may approve gil's change by rule F, because no Team above T0005 can
approve; cara (T0001, now read-only and above T0005) is refused with "Your Team can't approve
changes".

## Worked example

This example uses the standard test org (README.md, QA server, `--org`):

1. `ana` (T0003, Read only) proposes a BELONGS_TO link from Tan Wei Ming to the phone +65 8777 8888.
   The proposal records her Team, T0003.
2. A system admin grants T0004 read of T0003, CNB Surveillance and SPF, so `vic` (T0004) can see the
   proposal and both ends. `vic` still can't approve it: T0004 is not above T0003 and is not a
   global approver, so the Approve control is disabled with "Only a higher Team or a global approver
   can approve this change".
3. `ben` (T0002, Read and approve, the parent of T0003) approves it by rule H.
4. The link is stamped with source T0003. Every reader of T0003 who sees both ends now sees it:
   T0003 itself, T0002 (granted), T0001, T0005 and T0006 (they read every source) and, after step 2,
   T0004.
