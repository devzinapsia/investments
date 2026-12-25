# Zinapsia — investments (Odoo 19)

Project memory for the `investments` repository, which holds the module
`investment_portfolio` (corporate financial investments: operations, lots,
vendor bills, holding gains and a single position view) and the modules that
grow around it.

This repo is a **module development repo**: every module folder has its own
`__manifest__.py`. Read these before any work, and re-read the relevant
section before each phase:

| File | Content |
|---|---|
| `docs/FRD_Inversiones_Odoo19_v1.md` | Functional source of truth (Spanish) |
| `docs/etapa-1-diseno.md` | Approved design of phase 1 (Spanish) |
| `docs/SECURITY.md` | Security policy and checklist, mandatory |
| `docs/DECISIONS.md` | Open and decided questions |
| `docs/ROADMAP.md`, `docs/PROGRESS.md` | Phases, status and how to resume |

If two files contradict each other, stop and ask.

## Company info (used in every manifest / LICENSE / README)

- Legal name: Zinapsia SRL (only in the LICENSE copyright line).
- Manifest `author` / README "Credits > Authors": just "Zinapsia" (no "SRL");
  it must match exactly across all modules or the Apps list splits authors.
- Website: https://www.zinapsia.com
- Dev contact: dev@zinapsia.com
- GitHub org: https://github.com/devzinapsia
- This repo: https://github.com/devzinapsia/investments

## Local paths (per machine, never hardcoded here)

Read `~/.claude/local-paths.env` at the start of every session. Keys:
`ODOO_19_SRC`, `ODOO_18_SRC`, `ODOO_19_ENTERPRISE_SRC`,
`ZINAPSIA_MODULES_ROOT`, `ZINAPSIA_CLIENTS_ROOT`, `ZINAPSIA_DB_BACKUPS_ROOT`.
If a key you need is missing, ask the user before continuing; never guess a
path. Works the same on macOS and on Windows (Git Bash); on plain PowerShell
flag it, since the commands in this file are bash/POSIX.

- Odoo 19 source: used for tests and to confirm real view/menu/xml ids and
  real model/field names before writing any xpath or override.
- Enterprise source: clients always run Enterprise, but `investment_portfolio`
  depends only on `account`. Use this source to check that nothing breaks
  with the Enterprise accounting apps (bank reconciliation, reports).
- Confirm the current git branch is `19.0` (`git branch`) before starting.
- Before creating a fresh test database for the install/uninstall cycle,
  check `ZINAPSIA_DB_BACKUPS_ROOT` for a dump of the right Odoo version.
  Client dumps hold real data: neutralize them first (`docs/SECURITY.md`).

## Things to always ask — don't assume, don't skip

1. **Brand-new module**: `auto_install = True` or opt-in (`False`, default)?
2. **New standalone model with its own ABM**: does it need chatter
   (`mail.thread` / `mail.activity.mixin`)? Which fields are search filters
   and which default group-by options?
3. **New field on an existing model** (`account.move`, `account.payment`,
   `product.product`, `res.partner`...): searchable? group-by? optional list
   column (`optional="hide"`)?

Project defaults (do not re-ask; the user may change them): all modules are
`auto_install = False`, except bridges. Chatter ON for
`investment.operation`, `investment.instrument` and `investment.account`.
Filters and group-bys are the ones in FRD section 6 and design section 6.

## Project rules (investments)

### Never decide an open business question
- Open items live in `docs/DECISIONS.md`. If the work depends on one of them,
  **stop and ask**; never pick an accounting or tax treatment from memory.
- When something must move on, implement it as a **configurable setting or an
  isolated hook method** with a documented default, and log it there with its
  status (open / decided + date).
- The code is shared by several clients: accounts, journals, methods and
  credentials are configuration, never constants.

### Accounting rules that must never break
- Use standard Odoo documents: vendor bill for purchases, vendor credit note
  for sales, and the standard internal transfer for cash. Direct entries only
  for sale result, valuation, accruals and opening balances.
- Never create customer invoices for asset sales, and never build a custom
  cash transfer flow.
- Investment accounts balance = cost pools = ledger. Every accounting test
  asserts it.
- Every document is traceable to the operation that created it.
- Posted entries are reversed, never edited or deleted. Respect lock dates.
- No price means no valuation: never use zero or a silently stale price.
- MEP and CCL rates never go into `res.currency.rate`.
- Changing a parameter never rewrites history.

### Idempotency
- Confirming, importing or running a cron twice never duplicates operations,
  prices or entries. Use stable keys: broker reference + account for
  operations; listing + date + source for prices.
- `investment.ledger` is append-only. Cancelling adds the inverse movement.

### Connectors
- Read-only: never implement an endpoint that buys, sells, subscribes,
  redeems or moves money, even if the broker API offers it.
- One base class and one adapter per provider; adapters return a validated
  payload. All HTTP calls in tests are mocked.
- Each client uses its own credentials and data contracts.

### Dependencies and bridges
- `investment_portfolio` depends on `account` only. Asset modules depend on
  the base and never on each other.
- Split by behaviour, not by instrument. New module only for new logic.
- Anything needing another app (Enterprise ones included) goes in a bridge
  `investment_portfolio_<other>` (`auto_install = True`).

### Delivery by phases, with stop points
Work one phase at a time, and one step of its development order at a time.
Keep `docs/ROADMAP.md` and `docs/PROGRESS.md` up to date, so a new session can
continue from the files alone. Before a new phase, present its models, views
and entries and wait for approval. Stop at the end of each step for the
user's OK; no commit or push without confirmation.

## Module development rules

### Module folder naming
English, snake_case, descriptive. Technical name only (folder, package,
xmlids); the manifest `name` is Spanish.

### Standard module contents (every module)

    <module_name>/
    ├── __init__.py
    ├── __manifest__.py
    ├── LICENSE                    (full AGPL-3 text, same as repo root)
    ├── README.rst                 (what it does, how to configure, how to use)
    ├── models/
    ├── views/
    ├── security/
    ├── data/                      (config/seed data, noupdate="1")
    ├── i18n/                      (.pot, es.po, es_AR.po, no empty msgstr)
    ├── static/description/index.html
    ├── readme/                    (DESCRIPTION.rst, CONFIGURE.rst, USAGE.rst)
    └── tests/

`README.rst` is built from the `readme/*.rst` fragments (OCA convention), plus
a "Bug Tracker" section linking to this repo's GitHub URL and "Credits >
Authors" listing "Zinapsia". `static/description/index.html` alone is not
enough.

### Manifest (mandatory)
- `license`: `"AGPL-3"`, `author`: `"Zinapsia"`,
  `website`: `"https://www.zinapsia.com"`.
- `name` and `summary` are written directly in **Spanish** (no po entry),
  e.g. `"name": "Inversiones financieras"`. Mirror the Spanish name in
  the README title and in `index.html` (`<title>`, `<h2 class="oe_slogan">`).
- `version` follows the Odoo 19 convention `19.0.x.y.z`; bump it when a change
  needs a module update.

### Coding language rules (strict)
1. All Python/XML/JS code and ALL comments/docstrings: English.
2. UI-facing strings (`string=`, menu/action `name=`, help): English source,
   fully translated in `es.po` and `es_AR.po`. Exception: manifest
   `name`/`summary`.
3. Business seed values may stay in Spanish when they are proper nouns or
   client-facing terms; confirm case by case.
4. Label capitalization: sentence case only ("Cost method").
   Applies to English source and Spanish translations.

### Odoo 19 conventions
- Modern view syntax: `<list>` (not `<tree>`), `invisible="..."` and
  `readonly="..."` as direct attributes, never `attrs={}`.
- SQL constraints with `models.Constraint(...)` (Odoo 19 style), not
  `_sql_constraints`; also `models.Index` and `models.UniqueIndex`.
- Never assume a view id, menu id or xpath from memory: confirm against the
  Odoo 19 source or an existing sibling module; otherwise leave a `TODO` and
  flag it.
- `account.move` has one shared form for all `move_type`: scope fields with
  `invisible="move_type not in (...)"`, don't duplicate views.
- Optional list columns: `optional="hide"`. Group By in search views is
  available, not auto-activated, unless asked.
- Use `Command.set` (replace), not `Command.link`, when syncing relational
  fields from another source.
- Prefer reusing core fields with obvious names (e.g. `invoice_ids` on
  payments) over new custom technical fields, so the domain/filter builder
  works as users expect.
- `_read_group` in backend code (`read_group` is deprecated); compose domains
  with `odoo.fields.Domain`.
- `self.env.cr` / `.context` / `.uid`, never `_cr`, `_context`, `_uid`.
- Groups use `privilege_id` (`res.groups.privilege`); users use `group_ids`.
- JSON routes use `type="jsonrpc"`.
- Amounts are `fields.Monetary`; quantities and prices have their own
  `decimal.precision`. Compare with `float_compare` / `currency.compare_amounts`.
- Any schema change bumps the version and ships a tested migration script.

### Security patterns
`docs/SECURITY.md` is mandatory. In short:
- Own groups: reader, operator, accountant, administrator (FRD section 9),
  with their privilege. Map to `account` groups only through implied groups.
- `ir.model.access.csv` for every model, transient and report ones included.
- Multi-company models: `ir.rule` with
  `['|', ('company_id', '=', False), ('company_id', 'in', company_ids)]`.
- Transactional models: `company_id` required and `_check_company_auto = True`.
- Record every status, parameter and cost method change with user and
  timestamp (chatter tracking plus explicit fields where tracking is not
  enough).

### Testing & validation before showing a diff
1. `python3 -m py_compile` on all `.py` files (on Windows Git Bash, check
   whether `python` or `python3` is the right interpreter first).
2. Well-formed XML check on all `.xml` files.
3. `TransactionCase` / `AccountTestInvoicingCommon` tests for the core
   scenarios. Name them after the case id: FRD UAT ids
   (`test_uat_03_foreign_currency`) and phase cases (`test_e1_01_...`).
   Assert exact amounts. External calls mocked.
4. **Always run the install/uninstall cycle** against the local Odoo 19 and a
   local test database: install, verify active (`-i <module> --stop-after-init`
   exits cleanly and/or `ir.module.module` state is `installed`), uninstall,
   install again. Report all four steps explicitly. If there is no test
   database, ask what is needed to create one; do not skip silently.
5. Check that new fields/views/filters follow the "always ask" answers above.
6. **Security review on every change**: follow the checklist in
   `docs/SECURITY.md` (public methods callable through RPC, `sudo()`, new
   models' access and company rules, untrusted data from files, APIs and
   users, secrets, dependencies). Add every new public method to
   `tests/test_security_attacks.py`; `TestSecurityAttacks` and
   `TestSecurity` must pass. Report any finding before committing.

## Git guidelines (Odoo conventions, adapted to Zinapsia)

Based on Odoo's git guidelines:
https://www.odoo.com/documentation/19.0/contributing/development/git_guidelines.html

### Setup
`user.name` and `user.email` must be defined in the local git config.

### Commit message structure

    [TAG] module: describe your change in a short sentence (ideally < 50 chars)

    Long description: the WHY of the change, technical choices if any,
    wrapped at about 72 columns.

    References (if any)

A commit has four parts: tag, module, short description and full description.

### Tags
- `[ADD]` adding a new module (use it only for the module's first commit).
- `[IMP]` improvements: incremental changes not covered by another tag
  (new features on an existing module go here).
- `[FIX]` bug fixes.
- `[REF]` refactoring: a feature heavily rewritten.
- `[REM]` removing resources: dead code, views, modules.
- `[MOV]` moving files: use `git mv` and do not change the content in the
  same commit, so history is kept; also moving code between files.
- `[REV]` reverting a commit that caused issues or is not wanted.
- `[PERF]` performance patches.
- `[CLN]` code cleanup.
- `[LINT]` linting passes.
- `[I18N]` changes in translation files only. Translations that accompany a
  feature or fix go in that same commit (they are mandatory here), so use
  `[I18N]` just for pure translation updates.
- `[REL]` release commits, `[MERGE]` merge commits, `[CLA]` contributor
  license: not used day to day here.

### Module name
Use the **technical** name (`investment_portfolio`), since functional names
change. One module per commit: a change in the base module and one in its
bridge module go in separate commits, so each can be reverted alone. If a
commit really spans modules, list them or write `various`.

### Short description (header)
- Self-explanatory and with the reason for the change; never single words like
  "bugfix" or "improvements".
- Written so it makes a valid sentence when applied ("this commit will ...").
  Good: `[IMP] investment_portfolio: block sales above account stock`.
  Imperative mood, lowercase after the colon, no trailing period.
- Ideally under 50 characters; never over 72 for the whole line.

### Full description (body)
- Explain **why** first; what changed can be read in the diff. Explain the
  what only when there were technical choices, and then say why that option.
- Reference FRD sections or UAT ids when relevant (e.g. `FRD 5.5, UAT-15`).
- End with references, one per line, when they exist: `task-123`,
  `Fixes #123`, `Closes #123`, `opw-123`. Use only the ones the user gives
  you; do not invent numbers.

### Granularity and flow
- One logical change per commit; commits are atomic and leave the module
  installable and its tests green. Don't mix cleanup or reformatting with
  functional changes (`[CLN]` / `[LINT]` go separately).
- Don't touch unrelated files or reformat existing code: keep diffs minimal.
- The first commit of the module is
  `[ADD] investment_portfolio: <short summary>`; later phases use `[IMP]`
  and `[FIX]`.
- Work on branch `19.0` unless told otherwise. If a feature branch is used,
  prefix it with the base branch: `19.0-<short-topic>`.
- Always show `git status` and the full `git diff` before committing.
- **Never commit or push without explicit user confirmation, every time.**
  Ask before each push to `origin/19.0`.

### Deployment
- `19.0` is the development and release branch of this repo. Clients consume
  it as a submodule in their own Odoo.sh repository, pinned to a commit.
- Never put client code or configuration here.
- After pushing, updating a client's submodule is a separate step that also
  needs explicit confirmation. Validate in the client's staging first.

## Hard-won Odoo 19 debugging lessons

- `.po` `#:` occurrence comments matter: the loader uses them to decide which
  record gets the `msgstr`. A new `ir.actions.server` reusing an existing
  label is not auto-translated; add its own
  `#: model:ir.actions.server,name:<module>.<xml_id>` line under the msgid in
  every `.po`/`.pot`.
- A `related=` field without its own `string=`/`help=` still gets its own
  `ir.model.fields` row: add `#:` references for both fields (e.g. company
  and `res.config.settings`). `domain=` is not inherited by related fields on
  `res.config.settings`; repeat it explicitly.
- `assertRaises` rolls back everything done before the exception. To inspect
  state after an expected exception, use manual `try/except` + `self.fail`.
- When overriding a method that other installed modules also override (e.g.
  `account.payment.action_post()`), verify the real MRO owner with
  `inspect.getsourcefile(type(record).method_name)` in `odoo-bin shell`
  before debugging logic that may never run.
- Third-party modules sometimes add their own unnamed `<notebook>` (e.g.
  `l10n_latam_check` on `account.payment`); check the resolved view with
  `get_view(...)` before assuming a tab landed correctly; use
  `position="move"` plus a high view `priority` if needed.
- Checkbox inside a `<setting>` with its own non-bold label: plain
  `<field name="x"/>` followed by `<label for="x" class="fw-normal me-1"/>`,
  no wrapper div. Copy point_of_sale's "Show product images" verbatim; don't
  use inline `style` (it is dropped) or `o_setting_left_pane`/`right_pane`.
- To verify against a client's real third-party modules, point a temporary
  `--addons-path` at the client's deployment submodules
  (`$ZINAPSIA_CLIENTS_ROOT/<client>/ingadhoc/*`, `.../OCA/*`) and install in a
  scratch database. Reading/installing those for diagnosis is fine; never
  modify `ingadhoc/*` or `OCA/*`.
