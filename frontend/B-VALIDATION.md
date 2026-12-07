# IT Match B — client handoff (2026-12-07)

Client scope: `frontend/` on `itmatch-intl-b-web`. Contact settings live at
`/company/contacts`; candidate contacts open from vacancy details; commercial
pages live at `/app/plans` and `/company/plans`. All use A's `useLocale().locale`.

## Integration order

Apply the accepted A integration, then these B commits in order:

1. `19f6d46c31a877bfa800e5c2902fac7c2b7494c6` — independent views and presentation tests.
2. `43b4cd5d0d3b82603c85b2656aef3030e3fcf02f` — contact API/runtime.
3. `bb0031d49c8c072c1e8914340f07f259a6faeffb` — contact entry points using A locale.
4. The commit containing this report — final schema, commercial API/runtime/routes,
   tests and browser findings.

Do not cherry-pick the local working merge `d46f7cf`; A was merged locally from
`a3436a6f15dcf47bfc4b1642f2cb4c44442f4ec2` solely to validate integration.
Original common base: `38e29ffa42a9e666bbc6bac1448e80a66ae302e6`.
No backend files, dependencies, shared styles, real payment providers or public
billing-confirmation endpoints were changed by B web.

## Authoritative contract and QA

Backend: `9c21308ad0bcb7f4bc954841bdd44bde90be8ff5`, archived into an independent
temporary source directory. Supplied OpenAPI JSON SHA-256:
`7abdcee96f62294f08e142636e1dfd62956ff884686b54aa3bb9d27b816a9724`.
Generated with `npm.cmd exec --offline -- openapi-typescript <supplied-json> -o src/api/schema.d.ts`.
The JSON from the running application's `/api/openapi.json` was structurally equal
to the supplied JSON. All working B calls use generated schema/operation types.

QA root: `%TEMP%/itmatch-intl-b-web-c116e7e3a620428a9f81f9c5bb9a9bcc`.
Own PostgreSQL cluster/app role, venv, Caddy and backend process; A's runtime was
not used. `APP_ENV=dev`, `ITMATCH_B_TEST_BILLING=1`; `/api/v1/health/ready` returned
`{"status":"ready"}`; Alembic reported one head, `0028`.
Windows Alembic's cp1252 reader required a temporary comment-free configuration
outside the archived source, with the same settings and an adjusted script path.

Synthetic candidate, company owner and recruiter employee were registered and
verified using this database's encrypted local outbox, then logged in normally.
The employee belonged to the owner's company. Published test recipients used the
authoritative PostgreSQL fixture with this runtime's field cipher, never the
shared pytest setup that rotates passwords. QA credentials remained in private
temporary files, not in the repository or report.

## Automated verification

Run from `frontend/`:

- `npm.cmd run typecheck` — passed.
- `npm.cmd test -- src/features/commercial src/api/client.test.ts` — 63 tests in
  five files passed (four B suites plus the HTTP client suite).
- `npm.cmd test -- src/features/candidate/applications/applications.test.tsx src/features/employer/applications/applications.test.tsx src/api/endpoints.test.ts`
  — 74 tests in three files passed, including existing application/invitation/contact behavior.
- After the final localized forbidden-state adjustment, contact runtime and
  presentation suites were rerun (34 tests), followed by production build.
- `npm.cmd run build` — passed; existing Zod comment-annotation warnings only.
- `git diff --check` — passed.

The six commercial runtime tests cover pending without Plus, stable retries after
remount/lost response, confirmed server rights, two-step cancellation, employee
action flags, 409 catalog refresh, failed rights reads and period-end refresh.
Contact tests cover late responses/context changes, address clearing, zero versus
unlimited, quota resets, technical versus business 429, revocation and initial
404 versus forbidden. A locale/navigation tests cover RU/EN entry points.

## Actual HTTP and Orca browser results

- Metadata has no address. First reveal returns one address with `no-store` and
  consumes one stable recipient; repeat leaves quota unchanged.
- Pausing new contacts preserves an already-opened recipient. At zero of ten,
  repeat still succeeds; a new recipient returns 429 `contact_quota_exceeded`
  with `error.quota`. The browser displayed zero and allowed repeat by keyboard.
- Revoking `show_address` rejects repeat. Browser refresh cleared the address;
  empty directory retained current zero quota and reset timezone.
- The directory's technical request limit separately returned 429 `rate_limited`
  without quota. Quota GET itself is not the throttled list operation.
- Owner could configure the company inbox; employee GET/PUT returned 403 and UI
  showed an owner restriction instead of an empty company form. Employee's own
  unconfigured recruiter contact showed the initial setup form.
- Owner created and deleted a Telegram channel in the browser. Separate address,
  accepting, visibility, relay and notification controls were checked against API data.
- Candidate created checkout `768fb70d-978c-444d-8d28-b01b2770f3ad` in the browser:
  pending remained Free. Keyboard retry returned the same attempt. Internal
  `TrustedBillingService.apply_event(ACTIVATED)` on the same isolated database
  changed it to confirmed/active; refreshed effective rights enabled Plus.
- Two-step browser cancellation set `cancel_at_period_end`; Plus and unlimited
  remained active until the displayed future UTC period end. Same key/payload
  returned the original confirmed attempt and 100 RUB minor price; incompatible
  payload returned 409. Employee checkout/cancel were forbidden; UI purchase
  button disabled. Owner and employee commercial navigation both worked.
- RU owner/employee and EN candidate screens were viewed at desktop and 320 px;
  document width equaled viewport width. Main controls used Tab/Enter. Removed
  periodic commercial polling after it was observed to disable focused buttons;
  refresh remains on focus/visibility, mutations, manual action and period end.

## Evidence and limits

Screenshots retained under the QA root: `pending-free-320.png`,
`repeated-contact-zero-320.png`, `revoked-empty-zero-320.png`,
`confirmed-cancelled-320.png`, `owner-contacts-320.png`, `owner-plans-desktop.png`,
`employee-contacts-desktop.png`, `employee-plans-desktop.png`.
They contain only synthetic data. Orca full-page captures can duplicate the sticky
header at the current scroll position; viewport/DOM checks were used as well.

Visible focus uses A's global 2 px amber `:focus-visible` rule. Keyboard actions
worked, but background Orca tabs sometimes report `:focus-visible=false`; complete
foreground keyboard/assistive-technology acceptance remains with integration QA.
Actual clock rollover/expiry was not awaited; timer behavior is covered in Vitest.
No external providers, real money, load test, independent review or production
deployment was performed. Existing auxiliary A/backend match text can remain
Russian in an otherwise English vacancy screen; B's known forbidden message is localized.
The coordinator must apply the ordered commits, review, and rerun integration
checks against the final combined A/B branch.
The worker's browser tab and isolated QA processes were stopped after verification;
the evidence files remain local under the QA root.
