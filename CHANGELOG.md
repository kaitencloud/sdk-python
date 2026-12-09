# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html): only a major version changes the
public API, a minor version adds to it, and a patch version fixes it.

## [Unreleased]

## [1.4.0] - 2026-12-09

Generated and tested against the contract of Kaiten
[`kaitencloud/kaiten@773e04b7`](https://github.com/kaitencloud/kaiten/commit/773e04b7e72ff49c16df90d2c0777da5e2c75073),
which is 26.12.0. The methods and arguments this release adds need Kaiten 26.12.0 or later.
Nothing 1.3.0 published was removed or renamed; one field of an answer became optional,
`PublicMeter.entitlement_slug`.

### Fixed

- A metered price whose entitlement is not user facing no longer fails to parse. Kaiten 26.12.0
  leaves `entitlementSlug` out of such a price's `metered` block, which 1.3.0 required, so
  `billing.public.get_catalog()` and the customer session's `get_portal()`, `checkout()`,
  `cancel()`, `reactivate()` and `set_addon_quantity()` raised `APIResponseValidationError` as
  soon as one such price was in the answer. `PublicMeter.entitlement_slug` is now `str | None`:
  the sale unit and the price's label still say what is sold. No other field of the contract
  became optional or nullable in 26.12.0.
- A slug, name or key that is `.` or `..` is refused with a `ValueError` before anything is
  sent. httpx resolved it in the request URL, `..` with the segment before it, so the request
  reached another operation: `billing.instance_addons.detach("acme", "..")` sent
  `DELETE /instances/acme`, the request that deletes the instance.

### Added

- Entitlements that count per resource. `entitlements.create(limit_scope="RESOURCE")` keeps one
  counter per resource of an instance -- a workspace, a project -- each measured against the same
  limit. `instances.report_usage()` and `instances.report_usage_detailed()` take a
  `resource_key` and report on that resource's counter; `instances.get_resource_usage()` reads
  one resource, `instances.list_entitlement_resources()` walks the resources that hold a counter,
  and `instances.delete_entitlement_resource()` forgets one. `list_usage_reports()` and
  `export_usage_reports()` take a `resource_key` filter. A malformed key, `.` and `..` included,
  is refused with a `ValueError` before anything is sent.
- Combined entitlements. `entitlements.create()` and `update()` take `usage_source` and
  `sources`, a list of `CombinedSourceParam` whose weights are sent as exact decimal strings,
  or the `CombinedSource` models an entitlement was read with; a `float` weight is refused. The usage of a combined entitlement details each source in
  `EntitlementUsage.sources`.
- `EntitlementIsCombinedError`, raised by any operation that refuses a combined entitlement
  (`<Operation>.EntitlementIsCombined`); `ResourceLimitReachedError`, for a report past the
  ceiling of resources; `NotPerResourceError`, `ResourceKeyRequiredError`,
  `ResourceKeyNotAllowedError` and `InvalidResourceKeyError`, for the refusals of a resource
  operation or a report that does not fit the entitlement's `limit_scope`; and
  `CellsToDecideError`, raised by `licenses.publish()` while an entitlement of the draft is still
  to decide, with the `entitlement_slugs` it names.
- Models and fields: `Entitlement.limit_scope`, `usage_source` and `sources` (`LimitScope`,
  `UsageSource`, `CombinedSource`); `resource_key`, `resources` and `sources` on
  `EntitlementUsage` and `ReportedEntitlementUsage` (`UsageResources`, `CombinedSourceUsage`);
  `EntitlementResource`; `UsageReport.resource_key`; `resources` on `EntitlementGroupUsage` and
  `PortalEntitlement`; `CheckoutSession.payment_method_saved`, true once the buyer's
  payment method is saved, while an open session is being completed.
- `licenses.get_entitlement_notes()`, on `GET /licenses/{licenseSlug}/entitlement-notes`: the
  working notes on the cells of a license version in the console's License matrix, as
  `LicenseEntitlementNote`, one per entitlement that has one, by entitlement slug. Keep those
  whose `to_decide` is set to know, before `licenses.publish()`, which cells would raise
  `CellsToDecideError`; granting an entitlement clears its mark.
- The `INSTANCE_ENTITLEMENT_RESOURCE_DELETED` webhook event,
  `InstanceEntitlementResourceDeletedEvent`, and `resource_key` on the usage events: 126 events
  in all.

### Changed

- Contract synced from Kaiten 26.12.0. The new methods and arguments need Kaiten 26.12.0 or
  later; everything else still works with an older one. `CheckoutSession.payment_method_saved`
  and `PortalEntitlement.resources`, which 26.12.0 always sends, default to `None` when an older
  Kaiten leaves them out.
- The contract's schema for a combined entitlement's source is named `EntitlementSource`, a
  name this package already exports for where an instance's entitlement comes from. It is
  published as `CombinedSource`, and `EntitlementSource` keeps its meaning.
- Writing a license version's entitlement notes and marks is left out, as console authoring; a
  caller decides a cell by granting it. The Core clients cover 232 of the contract's 251
  operations.

## [1.3.0] - 2026-12-01

Generated and tested against the contract of Kaiten
[`kaitencloud/kaiten@8c7376f9`](https://github.com/kaitencloud/kaiten/commit/8c7376f9e198b1817fd3ef51c82657e3f2cd2beb),
which is 26.11.4. The two methods this release adds need Kaiten 26.11.4 or later. Nothing 1.2.0
published was removed or renamed, and the fields the contract adds are optional.

### Added

- `instances.patch_metadata()`, on `PATCH /instances/{instanceSlug}`: changes individual
  metadata keys of an instance without reading it first. Each key sent is set, a key sent as
  `None` is removed, and keys not sent are kept; `update()` still replaces the whole metadata
  object. It needs Kaiten 26.11.4 or later; an older one answers 422.
- `service_accounts.delete()`, on `DELETE /service-accounts/{serviceAccountSlug}`: deletes a
  service account and revokes every token it still holds, at once. The rows it wrote keep it as
  their author, and its slug can be given to a new account; an account already deleted raises
  `NotFoundError` with the code `ServiceAccount.NotFound`. It needs Kaiten 26.11.4 or later.

### Changed

- Contract synced from Kaiten 26.11.4. The generated models gain `Release.release_note`,
  `TargetingContextNode.known_values` (with the new `TargetingKnownValue`), and the
  `read:beta_features` and `write:beta_features` scopes.

## [1.2.0] - 2026-11-16

Generated and tested against the contract of Kaiten
[`kaitencloud/kaiten@d3ce8b40`](https://github.com/kaitencloud/kaiten/commit/d3ce8b406e46b049d247ffd24a5a143af2e27c81):
use it with Kaiten 26.11.3 or later. Nothing 1.1.0 published was removed or renamed; the one
thing that behaves differently is the header a publishable key is sent in, and Kaiten reads both
names. AI credits are a **preview**: they are documented and usable, and their shapes are not
yet frozen.

### Added

- AI credit metering. `instances.reserve_ai_usage()` and `instances.commit_ai_usage()` spend an
  AI credit pool around a model call, and `instances.list_ai_reservations()` and
  `instances.list_ai_inferences()` read what is open and what was charged. The two phases of one
  call share a `transaction_id`, which Kaiten applies at most once per phase; sending the same
  id with another body raises `TransactionIdReusedError`.
- `kaitencloud.ai`, which wraps that protocol around your own call: `estimate`, `reserve`,
  `commit`, `release`, `run` and `settle_failure`, with a meter for each client flavour. It
  fails closed -- an entitlement that is not an AI credit pool, or a deployment without AI
  credits, raises `AiUsageUnsupportedError` on every call rather than quietly stopping to meter,
  and a deployment without AI credits is read from `GET /ai/capabilities` rather than guessed
  from a 422. A commit that fails after its retries raises `AiCommitFailedError`, unless
  `on_commit_failure=` says what to do with it.
- The model catalogue and the rules that price it: `client.models.list()`, `get()`, `create()`,
  `update()` and `delete()`, and on a license `list_conversion_rules()`, `get_conversion_rule()`,
  `create_conversion_rule()`, `update_conversion_rule()` and `archive_conversion_rule()`.
- Optional OpenAI and Anthropic drop-in clients, and `wrap_openai()` / `wrap_anthropic()` for a
  client you already hold: an allow-listed reserve, call and commit around each request,
  settlement of both sync and async streaming, pluggable estimates, and reservation lifetimes
  taken from the provider's own timeout.
- Explainable charges, so an invoice line can be traced back to the call that made it:
  `commit_ai_usage(..., vendor_cost=...)`, sent exactly as spelled; `ai.rule` on a report answer;
  inference rows carrying their pricing snapshot, license, warnings, report sequence, vendor cost
  and refunds; the history filters `authorized`, `model_slug`, `model` and `request_type`;
  `instances.list_organization_ai_inferences()` across the organization;
  `instances.refund_ai_inference()` under a generated, retried `Idempotency-Key`;
  `instances.get_ai_capabilities()`; and the known warnings in `ai.AI_WARNINGS`, `NO_RESERVATION`
  and `COUNTER_PRECISION_DEGRADED` included.
- `vendor_cost=` and `on_commit_failure=` on `ai.run`, the meters, the drop-ins and the wrappers.
- One error class per AI refusal, all exported from the package root:
  `AiUsageUnsupportedError`, `AiUsageDisabledError`, `AiCommitFailedError`, `AiPoolNotFoundError`,
  `AiPoolNotGrantedError`, `InsufficientCreditsError`, `UnknownModelError`,
  `ModelNotAuthorizedError`, `AiInferenceNotFoundError`, `AiInferenceNotCommittedError`,
  `InvalidRefundError`, `NothingToRefundError`, `RefundExceedsRefundableError`,
  `IdempotencyKeyReusedError` and `InvalidIdempotencyKeyError`.
- `client.dashboard.summary()`: the console's home in one read, over every customer, instance
  and license of the organization -- what needs attention, the figures of the period, the meters
  closest to their limits and the usage mix. Optional `range`: `"7d"`, `"30d"` or `"90d"`. It
  requires a Kaiten that reads each record of activity only as far back as the organization keeps
  it: `DashboardSummary.range` carries `usageHistoryFrom`, `usageHistoryDays`, `auditTrailFrom`
  and `auditTrailDays`, and a deployment that does not send them raises
  `APIResponseValidationError`.
- Models for the AI credits contract: the write-only `ReportUsageValue`, the typed usage outcomes
  and gauges, and the model and conversion-rule webhook events.
- A per-call retry policy on the HTTP layer, used by the AI usage phases: they retry a fixed
  number of times, on a fixed set of statuses, rather than under the client's general policy.
  Calls that do not ask for one are unaffected.

### Changed

- A publishable key is sent in `Kaiten-Publishable-Key`, without the `X-` prefix that RFC 6648
  deprecates; it was `X-Kaiten-Publishable-Key`. Kaiten reads both names, so code on 1.1.0 keeps
  working, but a Kaiten server that predates the rename reads only the old one: upgrade it before
  this package.
- The webhook payloads `ModelUpdated`, `ConversionRuleUpdated` and
  `InstanceAIModelUsageUnauthorized` take those names, without the `Delivered` suffix the
  generator gave them. Nothing published carried the old names.
- The AI helpers, meters and provider wrappers select the AI credit entitlement with
  `entitlement=` rather than `pool=`. Both names are new in this release, so nothing published
  used `pool=`; the low-level instance methods still take `entitlement_slug`, and the HTTP
  routes are unchanged.

### Fixed

- The 1.1.0 notes credited that release with AI credit reporting, the provider wrappers and the
  dashboard summary. None of it shipped in 1.1.0 -- those modules landed after the tag was cut.
  They are listed under this release instead, where they belong.

## [1.1.0] - 2026-11-01

Generated and tested against the contract of Kaiten 26.10.8,
[`kaitencloud/kaiten@f685ceb8`](https://github.com/kaitencloud/kaiten/commit/f685ceb86bfeb5f6110663662fb955336ce1a1a4):
use it with Kaiten 26.10.8 or later. Nothing 1.0.0 published was removed or renamed: methods
only gained optional arguments.

### Added

- `client.billing`, a namespace per billing resource: the organization's settings, capabilities,
  health, provider sync and period close; `subscriptions` -- subscribe, change the provider and
  terms, cancel, reactivate, schedule and drop a plan change, the upcoming invoice, an instance's
  invoices; `invoices` -- list, export, void, recompose, mark paid, write off, release a hold,
  retry a push, sync, and a line's usage reports; the accounting `handoff`, claimed and
  acknowledged; `license_prices` and the invoice preview; `addons`, with their families, grants,
  prices and the license families they fit; `instance_addons`; `vouchers`, their redemptions and
  lookup, and `instance_vouchers`; `customers` -- a customer's billing, payment method and
  provider portal; `publishable_keys`, `customer_sessions` and `checkout_sessions`.
- `client.billing.public` and `client.billing.session`: what a publishable key (`pk_...`), an
  anonymous checkout's token (`ksc_...`) and a customer session (`kst_...`) reach. A route under
  `/public` takes one of them and refuses any other; the SDK refuses the mix-up before sending,
  and sends a publishable key in `X-Kaiten-Publishable-Key`, never as a bearer token.
- `instances.report_usage_detailed()`: a usage report under an idempotency key,
  `transaction_id`, which Kaiten applies at most once. It returns a `UsageReportResult`: the
  usage, whether the report was a replay, and whether its metadata was too large to store. A key
  spent on another report raises `TransactionIdReusedError`.
- The usage history: `instances.list_usage_reports()`, `instances.export_usage_reports()` and
  `instances.export_organization_usage_reports()`.
- Entitlement exceptions: `instances.list_entitlement_exceptions()`,
  `instances.create_entitlement_exception()` and `instances.revoke_entitlement_exception()`.
- `license_families.update()`: whether a family is public, its fallback family, and how its
  trials end.
- A license version's commercial terms on `licenses.create()` and `licenses.update()`:
  `pricing_type`, `trial_period_days`, `requires_payment_method` and `self_serve_cta_url`. A
  customer's `billing_email` on `customers.create()` and `customers.update()`.
  `metadata_fields.list(include_archived=True)`.
- `platform.billing.close_periods()`, the Platform API's eleventh operation.
- Models for every new response, and for the 62 webhook events published since 1.0.0: all 117
  are typed. An event carries the delivery's trace `headers`, and its `data` who wrote the change
  (`via`, `checkout_session_id`, `customer_session_id`); that `data` is still an instance of the
  class 1.0.0 typed it with.
- `feature_flags.targeting_context()`, `feature_flags.lint_rule()` and `feature_flags.test_rule()`:
  the facts a targeting rule can read, the check the API runs before accepting one, and a dry run
  of a rule against a customer or an instance.
- `feature_flags.update(..., slug=...)` renames a flag.

### Changed

- The models require what Kaiten 26.10.8 always sends and older deployments do not:
  `EntitlementUsage.source`, `AuditTrail.actor`, `ConnectorSettings.configured`, the trial and
  catalog settings of `LicenseFamilyView`, and the period rollover event's `reason`. From an older
  Kaiten, those reads raise `APIResponseValidationError`, and that event `WebhookPayloadError`.
- `ResetAnchor` gains `BILLING_PERIOD`, and `Scope` the `read:` and `write:` scopes of `addons`,
  `billing`, `customer_sessions`, `profile`, `publishable_keys`, `users`, `voucher_redemptions` and
  `vouchers`.

### Fixed

- `feature_flags.update` sends the flag's slug. Without it, Kaiten blanked the slug and the flag
  could no longer be reached.

## [1.0.0] - 2026-10-01

The first release of the Kaiten Python SDK, generated and tested against the contract of
[`kaitencloud/kaiten@fa7f554f`](https://github.com/kaitencloud/kaiten/commit/fa7f554fb6464f52c2a3f1ed487f4c7383c8125d).

### Added

- `KaitenClient` and `AsyncKaitenClient` for the Core API: customers, instances, licenses and
  license families, entitlements and entitlement groups, usage reporting, feature flag
  definitions, deployment zones, releases, components, metadata fields, service accounts,
  connectors and integrations -- 98 of the contract's 107 operations. Of the nine left out,
  three are the console's rule-editor tooling and four a signed-in person's notification feed
  and preferences, which Kaiten's own SDK coverage excludes too; the other two are OFREP flag
  evaluation, which belongs to OpenFeature (see below).
- `KaitenPlatformClient` and `AsyncKaitenPlatformClient` for the Platform API: all 10 operations.
- Configuration from arguments or from `KAITEN_BASE_URL` and `KAITEN_AUTH_TOKEN`. There is no
  default API address: every deployment has its own, and the SDK never guesses where to send
  a token.
- License versioning: `licenses.create()` opens a license family or adds its next version
  (`family_slug`, `family_id`, `lifecycle_state`), `licenses.publish()`, `archive()` and
  `unarchive()` move a version through its lifecycle, and `license_families.list()` and
  `get()` resolve a family to the version it currently serves, or to a pinned one.
- Models for every response and every webhook event, generated from the contract with
  pydantic v2: snake_case attributes, lenient about fields and enum values added after a
  release, and `to_dict()` for the exact wire shape.
- `kaitencloud.types.Scope`, every scope an organization token can carry, generated from the
  contract and used to type `service_accounts.create_token()` and `platform.tokens.mint()`.
- List methods that walk every page, and fail with `PaginationError` rather than return a list
  the API said was incomplete.
- Automatic retries with exponential backoff for requests that are safe to repeat -- never a
  usage report -- honouring `Retry-After`.
- Typed errors for every failure, carrying the RFC 9457 problem: `code`, `detail`, `error_id`.
  `ThresholdExceededError` for a usage report refused at the license's cap.
- A credential guard that refuses a platform credential on the Core client, an organization
  token on the platform client, and a webhook secret on either, before anything is sent.
- `kaitencloud.webhooks`: Svix signature verification, and a typed model for each of the 55
  published events.
- `kaitencloud.targeting`, builders for feature flag variants, rollouts and targeting rules.
- `kaitencloud.usage`, the enforcement arithmetic the API applies to a grant and its overage
  allowance.
- `examples/playbook.py`, a resumable walk through a deployment of your own, step by step.

### Not included, on purpose

- Flag evaluation. Kaiten implements OFREP, so flags are evaluated with an OpenFeature SDK and
  its generic OFREP provider (`openfeature-provider-ofrep`); the README shows how.

[Unreleased]: https://github.com/kaitencloud/sdk-python/compare/v1.4.0...HEAD
[1.4.0]: https://github.com/kaitencloud/sdk-python/releases/tag/v1.4.0
[1.3.0]: https://github.com/kaitencloud/sdk-python/releases/tag/v1.3.0
[1.2.0]: https://github.com/kaitencloud/sdk-python/releases/tag/v1.2.0
[1.1.0]: https://github.com/kaitencloud/sdk-python/releases/tag/v1.1.0
[1.0.0]: https://github.com/kaitencloud/sdk-python/releases/tag/v1.0.0
