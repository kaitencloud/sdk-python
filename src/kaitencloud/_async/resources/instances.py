# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import builtins
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

from ..._ai import (
    AI_MAX_RETRIES,
    AI_RETRY_STATUSES,
    VendorCost,
    ai_usage_body,
    check_transaction_id,
    exact_decimal,
    new_idempotency_key,
    new_transaction_id,
    vendor_cost_string,
)
from ..._ai_models import AiEntitlementUsage
from ..._constants import EXPORT_MEDIA_TYPES
from ..._exceptions import (
    AiUsageDisabledError,
    AiUsageUnsupportedError,
    APIStatusError,
    NotFoundError,
    ThresholdExceededError,
    TransactionIdReusedError,
    UnprocessableEntityError,
    make_ai_error,
)
from ..._models import UsageReportResult
from ..._types import EntitlementValueInput
from ..._utils import (
    api_path,
    check_limit,
    check_resource_key,
    compact,
    format_datetime,
    integration_body,
    integrations_body,
    optional_datetime,
)
from ...types import (
    AiInferencePage,
    AiInferenceRefund,
    AiInferenceStatus,
    AiRequestStatus,
    AiRequestType,
    AiReservations,
    AiUsageParam,
    AuditTrail,
    Capabilities,
    EntitlementException,
    EntitlementResource,
    EntitlementUsage,
    ExceptionKind,
    Instance,
    InstanceIntegration,
    InstanceStatus,
    IntegrationParam,
    OrganizationAiInference,
    ReportedEntitlementUsage,
    UsageBehavior,
    UsageReport,
)
from ._base import AsyncResource

__all__ = ["AsyncInstances"]

ModelT = TypeVar("ModelT", bound=BaseModel)


class AsyncInstances(AsyncResource):
    """Instances: deployments of your product for a customer, under a license.

    An instance is where entitlements meet reality: usage is reported against it, and its
    audit trail records what happened to it.
    """

    async def list(self) -> builtins.list[Instance]:
        """Return every instance, walking all pages."""
        return await self._api.list_all("/instances", Instance)

    async def get(self, instance_slug: str) -> Instance:
        """Return the instance identified by ``instance_slug``."""
        return await self._api.get(api_path("instances", instance_slug), Instance)

    async def create(
        self,
        *,
        name: str,
        customer_id: str,
        license_id: str,
        start_license_date: datetime | str,
        end_license_date: datetime | str,
        description: str = "",
        deployment_zone_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        slug: str | None = None,
        integrations: Mapping[str, IntegrationParam] | None = None,
    ) -> Instance:
        """Create an instance.

        Args:
            name: The instance's name.
            customer_id: The id -- not the slug -- of the customer it is deployed for.
            license_id: The id of the license it runs under.
            start_license_date: When its license term starts: a timezone-aware datetime, or an
                RFC 3339 string.
            end_license_date: When its license term ends.
            description: A description.
            deployment_zone_id: The id of the deployment zone it runs in.
            metadata: Typed metadata, validated against the organization's ``INSTANCE``
                metadata fields.
            slug: Its URL-friendly identifier, generated when omitted.
            integrations: Links to records in third-party systems, keyed by adapter name.
                Only settable here: afterwards, use :meth:`update_integration`.

        Raises:
            NotFoundError: The customer, license or deployment zone does not exist in this
                organization.
            ConflictError: The slug is taken, or the organization reached its instance limit.
        """
        body = {
            **_instance(
                name=name,
                customer_id=customer_id,
                license_id=license_id,
                start_license_date=start_license_date,
                end_license_date=end_license_date,
                description=description,
                deployment_zone_id=deployment_zone_id,
                metadata=metadata,
            ),
            **compact({"slug": slug, "integrations": integrations_body(integrations)}),
        }
        return await self._api.send("POST", "/instances", Instance, body=body)

    async def update(
        self,
        instance_slug: str,
        *,
        name: str,
        customer_id: str,
        license_id: str,
        start_license_date: datetime | str,
        end_license_date: datetime | str,
        description: str = "",
        deployment_zone_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        slug: str | None = None,
    ) -> None:
        """Replace an instance's details.

        A full replacement, with two fields where leaving a value out keeps the current one:
        ``deployment_zone_id`` and ``slug``. Passing a ``slug`` renames the instance.
        ``metadata`` replaces the whole blob, so send back the keys to keep.

        Moving an instance into a deployment zone, or to another one, is how a deployment or a
        migration is recorded: there is no separate call for either.
        """
        body = {
            **_instance(
                name=name,
                customer_id=customer_id,
                license_id=license_id,
                start_license_date=start_license_date,
                end_license_date=end_license_date,
                description=description,
                deployment_zone_id=deployment_zone_id,
                metadata=metadata,
            ),
            **compact({"slug": slug}),
        }
        await self._api.send_empty("PUT", api_path("instances", instance_slug), body=body)

    async def update_status(self, instance_slug: str, status: InstanceStatus) -> None:
        """Set an instance's operational status, leaving everything else untouched.

        ``status`` is ``HEALTHY``, ``DEGRADED``, ``INCIDENT`` or ``MAINTENANCE``.
        """
        await self._api.send_empty(
            "PATCH", api_path("instances", instance_slug), body={"status": status}, idempotent=True
        )

    async def update_lifecycle_stage(self, instance_slug: str, lifecycle_stage: str) -> None:
        """Set an instance's commercial lifecycle stage, leaving everything else untouched.

        Free-form; ``TRIAL``, ``ACTIVE``, ``AT_RISK`` and ``CHURNED`` are the suggested stages.
        """
        await self._api.send_empty(
            "PATCH",
            api_path("instances", instance_slug),
            body={"lifecycleStage": lifecycle_stage},
            idempotent=True,
        )

    async def patch_metadata(self, instance_slug: str, metadata: Mapping[str, Any]) -> None:
        """Change individual metadata keys of an instance, without reading it first.

        Each key in ``metadata`` is set, its value replacing the stored one whole (lists and
        objects included); a key whose value is ``None`` is removed; keys ``metadata`` does not
        name are kept. ``update()``, by contrast, replaces the whole metadata object, so
        changing one key through it means a ``get()`` first, and a concurrent change to another
        key is lost. An empty ``metadata`` sends no metadata and changes nothing.

        The merged result is validated as ``update()`` validates it: a declared metadata field
        that refuses it raises ``UnprocessableEntityError`` with the code
        ``MetadataValidation.Failed``, and nothing of the patch is written. It needs Kaiten
        26.11.4 or later; an older one refuses the key with a 422 of its own.

        Args:
            instance_slug: The instance whose metadata to change.
            metadata: The keys to set, and the keys to remove as ``None``.
        """
        body = {"metadata": dict(metadata)} if metadata else {}
        await self._api.send_empty(
            "PATCH", api_path("instances", instance_slug), body=body, idempotent=True
        )

    async def delete(self, instance_slug: str) -> None:
        """Delete the instance identified by ``instance_slug``. The deletion is permanent."""
        await self._api.send_empty("DELETE", api_path("instances", instance_slug))

    async def list_audit_trails(
        self,
        instance_slug: str,
        *,
        event_name: str | None = None,
        after: datetime | str | None = None,
        before: datetime | str | None = None,
        limit: int | None = None,
    ) -> builtins.list[AuditTrail]:
        """Return an instance's audit trail entries.

        The audit trail grows without bound, so ``limit`` is a ceiling rather than a page
        size: pages are walked until that many entries are held, and no page asks for more
        than are still wanted. Without a limit, every entry is returned.

        Args:
            instance_slug: The instance whose audit trail to read.
            event_name: Only entries of this event, e.g. ``"INSTANCE_STATUS_CHANGED"``.
            after: Only entries at or after this moment.
            before: Only entries at or before this moment.
            limit: The most entries to return.
        """
        if limit is not None and limit < 1:
            raise ValueError(f"limit must be at least 1, got {limit}")
        return await self._api.list_all(
            api_path("instances", instance_slug, "audit-trails"),
            AuditTrail,
            params={
                "event_name": event_name,
                "after": optional_datetime(after),
                "before": optional_datetime(before),
            },
            limit=limit,
        )

    async def list_usage(self, instance_slug: str) -> builtins.list[EntitlementUsage]:
        """Return the instance's usage of every entitlement, each next to the grant it counts against."""
        return await self._api.get_list(
            api_path("instances", instance_slug, "entitlements", "usage"), EntitlementUsage
        )

    async def get_usage(self, instance_slug: str, entitlement_slug: str) -> EntitlementUsage:
        """Return the instance's usage of one entitlement, next to the grant it counts against.

        For a periodic entitlement, ``current_period_start`` and ``current_period_end`` bound
        the window the usage belongs to; both are ``None`` for a lifetime counter. Each read is
        recorded as an ``ENTITLEMENT_VALUE_GET`` event.

        A combined entitlement reads as the weighted sum of its sources, which ``sources``
        details one by one. An entitlement that counts per resource reads as its highest
        resource counter, and ``resources`` says how many resources hold a counter and how
        many have reached the limit; :meth:`get_resource_usage` reads one resource.
        """
        return await self._api.get(
            api_path("instances", instance_slug, "entitlements", entitlement_slug, "usage"),
            EntitlementUsage,
        )

    async def get_resource_usage(
        self, instance_slug: str, entitlement_slug: str, resource_key: str
    ) -> EntitlementUsage:
        """Return one resource's usage of an entitlement that counts per resource.

        ``value`` is the resource's counter in its current usage window, ``limit`` the
        entitlement's, which every resource is measured against, and ``resource_key`` names
        the resource. A resource nothing was reported for reads 0, so the check before
        creating one works. The entitlement must be granted to the instance; one that counts
        per instance raises ``UnprocessableEntityError`` with the code
        ``GetEntitlementResourceUsage.NotPerResource``. Needs Kaiten 26.12.0 or later.

        Args:
            instance_slug: The instance.
            entitlement_slug: An entitlement whose ``limit_scope`` is ``RESOURCE``.
            resource_key: The resource: your own identifier for it, 1 to 128 of letters,
                digits, ``.``, ``_``, ``:`` and ``-``, matched case-sensitively.
        """
        return await self._api.get(
            _resource_path(instance_slug, entitlement_slug, resource_key, "usage"),
            EntitlementUsage,
        )

    async def list_entitlement_resources(
        self, instance_slug: str, entitlement_slug: str, *, limit: int | None = None
    ) -> builtins.list[EntitlementResource]:
        """Return the resources that hold a counter for an entitlement, in ``resource_key`` order.

        Each comes with its counter in its current usage window: zero when its last report
        was in a window that has since closed. The limit they are measured against is the
        entitlement's, which :meth:`get_usage` reads with how many resources there are. A
        resource deleted, or never reported for, is not listed. One that counts per instance
        raises ``UnprocessableEntityError`` with the code
        ``ListEntitlementResources.NotPerResource``. Needs Kaiten 26.12.0 or later.

        Args:
            instance_slug: The instance.
            entitlement_slug: An entitlement whose ``limit_scope`` is ``RESOURCE``. It need not
                be granted to the instance any more: resources outlive a license change.
            limit: The most resources to return. Every page is walked when omitted.
        """
        return await self._api.list_all(
            api_path("instances", instance_slug, "entitlements", entitlement_slug, "resources"),
            EntitlementResource,
            limit=check_limit(limit),
        )

    async def delete_entitlement_resource(
        self, instance_slug: str, entitlement_slug: str, resource_key: str
    ) -> None:
        """Forget one resource's counter, once the object it counted for is gone.

        The resource no longer counts toward the ceiling of resources, and the entitlement
        reads as its highest counter among those left. Its past reports stay in the usage
        history. Deleting a resource that holds no counter changes nothing, so deleting twice
        is safe; reporting for it again starts a new counter at zero. Kaiten publishes
        ``INSTANCE_ENTITLEMENT_RESOURCE_DELETED`` when a counter is deleted. An entitlement
        that counts per instance raises ``UnprocessableEntityError`` with the code
        ``DeleteEntitlementResource.NotPerResource``. Needs Kaiten 26.12.0 or later.

        Args:
            instance_slug: The instance.
            entitlement_slug: An entitlement whose ``limit_scope`` is ``RESOURCE``.
            resource_key: The resource to forget.
        """
        await self._api.send_empty(
            "DELETE", _resource_path(instance_slug, entitlement_slug, resource_key)
        )

    async def report_usage(
        self,
        instance_slug: str,
        entitlement_slug: str,
        value: float,
        *,
        behavior: UsageBehavior = "append",
        metadata: Mapping[str, Any] | None = None,
        resource_key: str | None = None,
    ) -> EntitlementUsage:
        """Report usage of a NUMBER entitlement, and return the usage it results in.

        Args:
            instance_slug: The instance that consumed.
            entitlement_slug: The entitlement consumed.
            value: The amount. With ``behavior="append"`` it is folded into the stored total
                through the entitlement's aggregation method (a sum, by default). With
                ``"set"`` it replaces the total -- which is also how to correct it downwards.
            behavior: ``"append"`` (the default) or ``"set"``.
            metadata: Free-form metadata recorded with the report.
            resource_key: For an entitlement that counts per resource (``limit_scope``
                ``RESOURCE``), the resource the usage counts for: your own identifier for it,
                1 to 128 of letters, digits, ``.``, ``_``, ``:`` and ``-``, matched
                case-sensitively. The report then moves that resource's counter, gated against
                the entitlement's limit, and the usage returned is the resource's. A resource
                needs no declaring: its first accepted report creates its counter. Required
                for such an entitlement (the code ``ReportEntitlementUsageMetric.ResourceKeyRequired``
                otherwise), refused for any other (``...ResourceKeyNotAllowed``). Needs Kaiten
                26.12.0 or later.

        Raises:
            ThresholdExceededError: The report would take usage past the maximum the license
                allows -- the granted value plus its overage allowance. Nothing was recorded.
            ResourceLimitReachedError: The report would open a resource past the ceiling of
                resources. Nothing was recorded.
            EntitlementIsCombinedError: The entitlement is combined: report on its sources.

        Never retried automatically: a report retried after a lost response would be counted
        twice. :meth:`report_usage_detailed` sends one under an idempotency key, which makes
        sending it again safe.
        """
        return await self._api.send(
            "POST",
            _report_path(instance_slug, entitlement_slug, resource_key),
            EntitlementUsage,
            body=_usage_report(value, behavior, metadata),
            errors={409: ThresholdExceededError},
        )

    async def report_usage_detailed(
        self,
        instance_slug: str,
        entitlement_slug: str,
        value: float,
        *,
        behavior: UsageBehavior = "append",
        metadata: Mapping[str, Any] | None = None,
        transaction_id: str | None = None,
        resource_key: str | None = None,
    ) -> UsageReportResult:
        """Report usage, under an idempotency key, and return what the API said about it.

        Kaiten applies a report at most once per key, instance and entitlement within its
        idempotency window -- 35 days by default. A report sent again under the same key, with
        the same behavior and value, answers the original report and counts nothing: it comes
        back with ``replayed`` set.

        Args:
            instance_slug: The instance that consumed.
            entitlement_slug: The entitlement consumed.
            value: The amount, as :meth:`report_usage` takes it.
            behavior: ``"append"`` (the default) or ``"set"``.
            metadata: Free-form metadata, stored with the report in the usage history when its
                compact JSON is at most 4 KiB; above, it is dropped and ``metadata_dropped`` set.
                It must hold no personal data.
            transaction_id: The id of the business event the report counts -- 1 to 128 of
                letters, digits, ``.``, ``_``, ``:`` and ``-``, e.g. ``"llm-call-9f2c:tokens"``.
                Sent as the ``Idempotency-Key`` header.
            resource_key: The resource the usage counts for, on an entitlement that counts
                per resource, as :meth:`report_usage` takes it. ``usage.resource_key`` names it
                in the answer.

        Raises:
            ThresholdExceededError: The report would take usage past the maximum the license
                allows. Nothing was recorded.
            TransactionIdReusedError: The key was spent on a report with another behavior or
                value. Nothing was recorded.
            ResourceLimitReachedError: The report would open a resource past the ceiling of
                resources. Nothing was recorded.
            EntitlementIsCombinedError: The entitlement is combined: report on its sources.

        Never retried automatically, key or not: a Kaiten older than keys ignores the header and
        would count a resent report twice. Resend it yourself, under the same key.
        """
        try:
            response = await self._api.request(
                "POST",
                _report_path(instance_slug, entitlement_slug, resource_key),
                body=_usage_report(value, behavior, metadata),
                headers=compact({"Idempotency-Key": transaction_id}),
                errors={409: ThresholdExceededError},
            )
        except ThresholdExceededError as error:
            # The usage endpoint answers 409 for two reasons; only the code tells them apart.
            if error.code == "ReportEntitlementUsageMetric.TransactionIdReused":
                raise TransactionIdReusedError(
                    str(error), response=error.response, problem=error.problem
                ) from None
            raise
        return UsageReportResult(
            usage=self._api.validate(
                ReportedEntitlementUsage, self._api.decode(response), response
            ),
            replayed=response.headers.get("Idempotent-Replayed") == "true",
            metadata_dropped=bool(response.headers.get("Kaiten-Metadata-Dropped")),
        )

    async def reserve_ai_usage(
        self,
        instance_slug: str,
        entitlement_slug: str,
        *,
        model: str,
        request_type: AiRequestType = "COMPLETION",
        transaction_id: str | None = None,
        usage: AiUsageParam | None = None,
        ttl_seconds: int | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> AiEntitlementUsage:
        """Reserve the credits an AI call is expected to cost, before making it.

        Kaiten prices ``usage`` with the conversion rule for ``model`` and holds the result
        against the AI credit pool ``entitlement_slug`` until the call is committed with
        :meth:`commit_ai_usage`, or the reservation expires. Usage does not move: only a
        commit charges.

        Args:
            instance_slug: The instance making the call.
            entitlement_slug: The AI credit pool it draws on.
            model: The model, as a catalogue slug or a provider id such as ``"gpt-4o"``.
            request_type: What the call produces: ``"COMPLETION"`` (the default),
                ``"EMBEDDING"``, ``"IMAGE_GENERATION"``, ``"AUDIO"`` or ``"VIDEO"``.
            transaction_id: Pairs this reservation with its commit. A fresh UUIDv7 when
                omitted; read it back from the answer's ``ai.transaction_id``.
            usage: The estimate to price.
            ttl_seconds: How long the reservation holds; the server's default otherwise.
            metadata: Free-form metadata, accepted and not stored.

        Raises:
            InsufficientCreditsError: The estimate does not fit in what is left of the pool.
            UnknownModelError: The model is not in the catalogue.
            ModelNotAuthorizedError: The model is archived, or no rule prices it.
            TransactionIdReusedError: The transaction id already served another call, or was
                released without a reservation.
            AiUsageUnsupportedError: The entitlement is not an AI credit pool, or the
                deployment predates AI credits.
            AiUsageDisabledError: AI credits are turned off on this deployment.

        Retried up to three times on a network error and on a 500, 502, 503 or 504, under one
        transaction id and an identical phase/body: the API answers a repeat with the original.
        AI reports must not send ``Idempotency-Key``; the server rejects that header.
        """
        value = compact(
            {
                "type": "ai_usage",
                "phase": "reserve",
                "transactionId": check_transaction_id(transaction_id or new_transaction_id()),
                "model": model,
                "requestType": request_type,
                "usage": ai_usage_body(usage) if usage is not None else None,
                "ttlSeconds": ttl_seconds,
            }
        )
        return await self._report_ai_usage(instance_slug, entitlement_slug, value, metadata)

    async def commit_ai_usage(
        self,
        instance_slug: str,
        entitlement_slug: str,
        *,
        transaction_id: str,
        request_status: AiRequestStatus = "SUCCESS",
        usage: AiUsageParam | None = None,
        model: str | None = None,
        request_type: AiRequestType | None = None,
        metadata: Mapping[str, Any] | None = None,
        vendor_cost: VendorCost | None = None,
    ) -> AiEntitlementUsage:
        """Report what an AI call really consumed, and charge the AI credit pool for it.

        Closes the reservation ``transaction_id`` opened. A commit with no reservation behind
        it is accepted too -- pass ``model`` and ``request_type`` then -- and a commit is never
        refused for a commercial reason: an unknown model, a call no rule prices or a pool past
        its limit are recorded, and answered with warnings.

        Args:
            instance_slug: The instance that made the call.
            entitlement_slug: The AI credit pool it drew on.
            transaction_id: The reservation's transaction id.
            request_status: ``"SUCCESS"`` (the default), ``"PROVIDER_ERROR"``,
                ``"CUSTOMER_ERROR"``, or ``"NOT_SENT"`` when the provider was never reached:
                the reservation is released and nothing is charged. A release of a transaction
                that never reserved is answered ``RELEASED`` with the ``NO_RESERVATION``
                warning, and closes the transaction id: see :data:`kaitencloud.ai.AiWarning`.
            usage: What the call consumed, as the provider reported it.
            model: The model that ran, when it is not the one reserved.
            request_type: What the call produced, when it is not what was reserved.
            metadata: Free-form metadata, accepted and not stored.
            vendor_cost: What the call cost at its vendor, in USD, as your own records or the
                provider's response say: a ``Decimal``, a decimal string or an int, never a
                float. Kaiten records it beside the cost its model catalogue computes; it
                changes no charge. Commit only, and never with ``"NOT_SENT"``. Sent exactly
                as spelled -- see :func:`kaitencloud.ai.vendor_cost_string` -- and part of
                the commit's identity: send a commit again with the same string.

        Raises:
            TransactionIdReusedError: The transaction was already committed with another body,
                or was released without a reservation.
            AiUsageUnsupportedError: The entitlement is not an AI credit pool, or the
                deployment predates AI credits.
            AiUsageDisabledError: AI credits are turned off on this deployment.

        Retried like :meth:`reserve_ai_usage`, with a byte-identical body; a repeat of a
        commit that landed is answered with the original, and charges nothing more.
        """
        if vendor_cost is not None and request_status == "NOT_SENT":
            raise ValueError("a release (request_status='NOT_SENT') takes no vendor_cost")
        value = compact(
            {
                "type": "ai_usage",
                "phase": "commit",
                "transactionId": check_transaction_id(transaction_id),
                "requestStatus": request_status,
                "model": model,
                "requestType": request_type,
                "usage": ai_usage_body(usage) if usage is not None else None,
                "vendorCost": vendor_cost_string(vendor_cost) if vendor_cost is not None else None,
            }
        )
        return await self._report_ai_usage(instance_slug, entitlement_slug, value, metadata)

    async def _report_ai_usage(
        self,
        instance_slug: str,
        entitlement_slug: str,
        value: dict[str, Any],
        metadata: Mapping[str, Any] | None,
    ) -> AiEntitlementUsage:
        body = compact(
            {"value": value, "metadata": dict(metadata) if metadata is not None else None}
        )
        try:
            return await self._api.send(
                "POST",
                api_path("instances", instance_slug, "entitlements", entitlement_slug, "usage"),
                AiEntitlementUsage,
                body=body,
                idempotent=True,
                omit_headers=("Idempotency-Key",),
                max_retries=AI_MAX_RETRIES,
                retry_statuses=AI_RETRY_STATUSES,
            )
        except APIStatusError as error:
            mapped = make_ai_error(error)
            if mapped is error and isinstance(error, UnprocessableEntityError):
                mapped = await self._diagnose(error)
            if mapped is error:
                raise
            raise mapped from error

    async def get_ai_capabilities(self) -> Capabilities:
        """Whether this deployment takes AI usage: ``enabled`` is its AI credits flag.

        Answered while the flag is off, too. A deployment that predates AI credits has no such
        route: it answers 404, raised as ``NotFoundError``.
        """
        return await self._api.get("/ai/capabilities", Capabilities)

    async def _diagnose(self, error: APIStatusError) -> APIStatusError:
        """What a 422 with an unknown code means, asked of ``GET /ai/capabilities``.

        A deployment that predates AI credits refuses an AI report as a malformed body, with no
        code the SDK can read; only its missing capabilities route tells it from a genuinely
        malformed report. Any doubt leaves ``error`` as it is -- raised either way.
        """
        try:
            capabilities = await self.get_ai_capabilities()
        except NotFoundError:
            return AiUsageUnsupportedError(
                f"{error} -- this Kaiten deployment predates AI credits "
                "(GET /ai/capabilities answered 404)",
                response=error.response,
                problem=error.problem,
            )
        except Exception:
            return error
        if not capabilities.enabled:
            return AiUsageDisabledError(
                f"{error} -- AI credits are turned off on this Kaiten deployment",
                response=error.response,
                problem=error.problem,
            )
        return error

    async def get_integration(
        self, instance_slug: str, integration_name: str
    ) -> InstanceIntegration:
        """Return the instance's link to the ``integration_name`` adapter."""
        return await self._api.get(
            api_path("instances", instance_slug, "integrations", integration_name),
            InstanceIntegration,
        )

    async def create_integration(
        self,
        instance_slug: str,
        integration_name: str,
        *,
        external_id: str,
        metadata: Mapping[str, Any] | None = None,
        web_url: str | None = None,
        last_error: str | None = None,
    ) -> InstanceIntegration:
        """Link the instance to a record in the ``integration_name`` adapter.

        Args:
            instance_slug: The instance to link.
            integration_name: The adapter, e.g. ``"attio"``.
            external_id: The record's identifier in the third-party system.
            metadata: Adapter-specific metadata.
            web_url: An absolute http(s) link to the record.
            last_error: The last synchronization error, if any.
        """
        return await self._api.send(
            "POST",
            api_path("instances", instance_slug, "integrations", integration_name),
            InstanceIntegration,
            body=integration_body(
                external_id=external_id, metadata=metadata, web_url=web_url, last_error=last_error
            ),
        )

    async def update_integration(
        self,
        instance_slug: str,
        integration_name: str,
        *,
        external_id: str,
        metadata: Mapping[str, Any] | None = None,
        web_url: str | None = None,
        last_error: str | None = None,
    ) -> InstanceIntegration:
        """Replace the instance's link to the ``integration_name`` adapter, and return it."""
        return await self._api.send(
            "PUT",
            api_path("instances", instance_slug, "integrations", integration_name),
            InstanceIntegration,
            body=integration_body(
                external_id=external_id, metadata=metadata, web_url=web_url, last_error=last_error
            ),
        )

    async def delete_integration(self, instance_slug: str, integration_name: str) -> None:
        """Remove the instance's link to the ``integration_name`` adapter."""
        await self._api.send_empty(
            "DELETE", api_path("instances", instance_slug, "integrations", integration_name)
        )

    async def list_ai_inferences(
        self,
        instance_slug: str,
        entitlement_slug: str,
        *,
        from_: datetime | None = None,
        to: datetime | None = None,
        status: AiInferenceStatus | None = None,
        transaction_id: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        authorized: bool | None = None,
        model_slug: str | None = None,
        model: str | None = None,
        request_type: AiRequestType | None = None,
    ) -> AiInferencePage:
        """One newest-first page; pass its next_cursor to fetch the next page.

        Each row says what was charged and why: the pricing rule in force (``pricing``), the
        license, the warnings, the vendor cost and the refunds. A release of a transaction that
        never reserved is hidden unless ``status="RELEASED"`` or ``transaction_id`` asks for it.
        Readable after the instance lost the pool.

        Args:
            instance_slug: The instance.
            entitlement_slug: The AI credit pool.
            from_: Start of the range, inclusive; 30 days before ``to`` by default.
            to: End of the range, exclusive; now by default.
            status: Only the inferences in this state.
            transaction_id: Only this transaction.
            cursor: The previous page's ``next_cursor``.
            limit: Rows per page, 50 by default and at most 500.
            authorized: Only the calls a rule priced (``True``) or the ones none did
                (``False``); an open reservation matches neither.
            model_slug: Only the calls resolved to this catalogue model.
            model: Only the calls that named the model exactly so.
            request_type: Only the calls of this type.
        """
        return await self._read_ai(
            api_path(
                "instances", instance_slug, "entitlements", entitlement_slug, "usage", "inferences"
            ),
            AiInferencePage,
            params={
                "from": optional_datetime(from_),
                "to": optional_datetime(to),
                "status": status,
                "transactionId": transaction_id,
                "cursor": cursor,
                "limit": limit,
                "authorized": authorized,
                "modelSlug": model_slug,
                "model": model,
                "requestType": request_type,
            },
        )

    async def list_organization_ai_inferences(
        self,
        *,
        from_: datetime | None = None,
        to: datetime | None = None,
        instance_slug: str | None = None,
        entitlement_slug: str | None = None,
        status: AiInferenceStatus | None = None,
        transaction_id: str | None = None,
        authorized: bool | None = None,
        model_slug: str | None = None,
        model: str | None = None,
        request_type: AiRequestType | None = None,
        limit: int | None = None,
    ) -> builtins.list[OrganizationAiInference]:
        """Return the AI inferences of every instance and pool of the organization, newest first.

        The rows of :meth:`list_ai_inferences`, each naming its ``instance_slug`` and
        ``entitlement_slug``, under the same filters. An unknown slug matches nothing: the
        answer is empty, not a ``NotFoundError``.

        Args:
            from_: Start of the range, inclusive; 30 days before ``to`` by default.
            to: End of the range, exclusive; now by default.
            instance_slug: Only this instance's inferences.
            entitlement_slug: Only this pool's inferences.
            status: Only the inferences in this state.
            transaction_id: Only this transaction.
            authorized: See :meth:`list_ai_inferences`.
            model_slug: Only the calls resolved to this catalogue model.
            model: Only the calls that named the model exactly so.
            request_type: Only the calls of this type.
            limit: The most inferences to return. Every page is walked when omitted.
        """
        if limit is not None and limit < 1:
            raise ValueError(f"limit must be at least 1, got {limit}")
        try:
            return await self._api.list_all(
                "/usage/inferences",
                OrganizationAiInference,
                params={
                    "from": optional_datetime(from_),
                    "to": optional_datetime(to),
                    "instanceSlug": instance_slug,
                    "entitlementSlug": entitlement_slug,
                    "status": status,
                    "transactionId": transaction_id,
                    "authorized": authorized,
                    "modelSlug": model_slug,
                    "model": model,
                    "requestType": request_type,
                },
                limit=limit,
            )
        except APIStatusError as error:
            mapped = make_ai_error(error)
            if mapped is error:
                raise
            raise mapped from error

    async def refund_ai_inference(
        self,
        instance_slug: str,
        entitlement_slug: str,
        transaction_id: str,
        *,
        credits: VendorCost | None = None,
        reason: str | None = None,
        idempotency_key: str | None = None,
    ) -> AiInferenceRefund:
        """Give back credits a committed inference charged, and return the refund.

        The refund is a report of its own, tied to the charge it corrects: it lands in the
        usage window open now, and the inference's ``credits.charged`` does not change -- its
        ``refunds`` and ``credits.refunded`` grow. What is left to refund is charged minus
        refunded.

        Args:
            instance_slug: The instance the inference was charged to.
            entitlement_slug: Its AI credit pool.
            transaction_id: The inference's transaction id.
            credits: How many credits to give back, as a ``Decimal``, a decimal string or an
                int (up to 6 decimal places); everything left when omitted.
            reason: Why, in at most 500 characters, kept with the refund.
            idempotency_key: Sent as ``Idempotency-Key``. A fresh UUIDv7 when omitted, reused
                on the SDK's own retries; pass your own to resend the same refund later, with
                the same body.

        Raises:
            AiPoolNotFoundError: No such instance, or it has no such pool.
            AiInferenceNotFoundError: The pool has no inference under ``transaction_id``.
            AiInferenceNotCommittedError: The inference is reserved, released or expired.
            NothingToRefundError: It charged nothing, or was refunded in full.
            RefundExceedsRefundableError: ``credits`` is above what is left; its
                ``refundable`` says what is.
            IdempotencyKeyReusedError: The key was spent on another refund or body.
            AiPoolNotGrantedError: The instance no longer holds the pool.
            InvalidRefundError: ``credits`` or ``reason`` is refused.
            AiUsageDisabledError: AI credits are turned off on this deployment.

        Retried on a network error and on a 5xx, under the same key: the API answers a repeat
        with the original refund, and gives nothing back twice.
        """
        key = check_transaction_id(idempotency_key or new_idempotency_key())
        body = compact(
            {
                "credits": exact_decimal(credits, name="credits", decimals=6)
                if credits is not None
                else None,
                "reason": reason,
            }
        )
        try:
            return await self._api.send(
                "POST",
                api_path(
                    "instances",
                    instance_slug,
                    "entitlements",
                    entitlement_slug,
                    "usage",
                    "inferences",
                    check_transaction_id(transaction_id),
                    "refund",
                ),
                AiInferenceRefund,
                body=body,
                idempotent=True,
                headers={"Idempotency-Key": key},
            )
        except APIStatusError as error:
            mapped = make_ai_error(error)
            if mapped is error:
                raise
            raise mapped from error

    async def _read_ai(
        self, path: str, model: type[ModelT], *, params: Mapping[str, Any] | None = None
    ) -> ModelT:
        try:
            return await self._api.get(path, model, params=params)
        except APIStatusError as error:
            mapped = make_ai_error(error)
            if mapped is error:
                raise
            raise mapped from error

    async def list_ai_reservations(
        self, instance_slug: str, entitlement_slug: str
    ) -> AiReservations:
        """The pool's open, unexpired reservations."""
        return await self._read_ai(
            api_path(
                "instances",
                instance_slug,
                "entitlements",
                entitlement_slug,
                "usage",
                "reservations",
            ),
            AiReservations,
        )

    async def create_entitlement_exception(
        self,
        instance_slug: str,
        entitlement_slug: str,
        *,
        kind: ExceptionKind,
        reason: str,
        value: EntitlementValueInput | None = None,
        starts_at: datetime | str | None = None,
        ends_at: datetime | str | None = None,
    ) -> EntitlementException:
        """Override one entitlement of an instance, for a while, and return the exception.

        An exception is your explicit, dated decision on one instance: the last layer of its
        effective entitlements, after the license, the add-ons and the boosts. It wins over
        them, and may lower the value. An instance has one unrevoked exception per entitlement
        at any moment. It works whether or not billing is enabled.

        Args:
            instance_slug: The instance.
            entitlement_slug: The entitlement it overrides, granted or not.
            kind: ``SET`` works on every type; ``ADD`` and ``UNLIMITED`` on numbers only.
            reason: Why, 1 to 500 characters, shown to you only.
            value: For ``SET``, a number of 0 or more, a ``bool`` or a mapping, by the
                entitlement's type; for ``ADD``, a number above 0; nothing for ``UNLIMITED``.
            starts_at: When it starts: now when omitted; a future moment schedules it.
            ends_at: When it ends. It never does when omitted.
        """
        body = {
            "entitlementSlug": entitlement_slug,
            "kind": kind,
            "reason": reason,
            **compact(
                {
                    "value": dict(value) if isinstance(value, Mapping) else value,
                    "startsAt": optional_datetime(starts_at),
                    "endsAt": optional_datetime(ends_at),
                }
            ),
        }
        return await self._api.send(
            "POST",
            api_path("instances", instance_slug, "entitlement-exceptions"),
            EntitlementException,
            body=body,
        )

    async def export_organization_usage_reports(
        self,
        *,
        from_: datetime | str | None = None,
        to: datetime | str | None = None,
        format: Literal["csv", "json"] = "csv",
        instance_slug: str | None = None,
        instance_id: str | None = None,
        entitlement_slug: str | None = None,
        entitlement_id: str | None = None,
    ) -> bytes:
        """Return the whole organization's usage history, exported, ordered by acceptance.

        Every instance and entitlement, at most 31 days per call: keep it before deleting the
        organization. ``instance_id`` and ``entitlement_id`` reach deleted ones, whose reports
        are kept.

        Args:
            from_: Start of the range, inclusive (see :meth:`list_usage_reports`).
            to: End of the range, exclusive. Defaults to now.
            format: ``"csv"`` (the default) or ``"json"`` for NDJSON.
            instance_slug: Only this instance.
            instance_id: Only this instance, by id.
            entitlement_slug: Only this entitlement.
            entitlement_id: Only this entitlement, by id.
        """
        response = await self._api.request(
            "GET",
            "/usage/reports/export",
            params={
                "from": optional_datetime(from_),
                "to": optional_datetime(to),
                "format": format,
                "instanceSlug": instance_slug,
                "instanceId": instance_id,
                "entitlementSlug": entitlement_slug,
                "entitlementId": entitlement_id,
            },
            headers={"Accept": EXPORT_MEDIA_TYPES[format]},
        )
        return response.content

    async def export_usage_reports(
        self,
        instance_slug: str,
        entitlement_slug: str,
        *,
        from_: datetime | str | None = None,
        to: datetime | str | None = None,
        format: Literal["csv", "json"] = "csv",
        resource_key: str | None = None,
    ) -> bytes:
        """Return the usage history of one entitlement for an instance, exported.

        At most 366 days per call, decimals written exactly as the journal stores them.

        Args:
            instance_slug: The instance.
            entitlement_slug: The entitlement.
            from_: Start of the range, inclusive (see :meth:`list_usage_reports`).
            to: End of the range, exclusive. Defaults to now.
            format: ``"csv"`` (the default), RFC 4180 with a header row, or ``"json"`` for
                NDJSON, one report per line in the shape :meth:`list_usage_reports` returns.
            resource_key: Only the reports of this resource, on an entitlement that counts per
                resource (see :meth:`list_usage_reports`).
        """
        response = await self._api.request(
            "GET",
            api_path(
                "instances",
                instance_slug,
                "entitlements",
                entitlement_slug,
                "usage",
                "reports",
                "export",
            ),
            params={
                "from": optional_datetime(from_),
                "to": optional_datetime(to),
                "format": format,
                "resourceKey": resource_key,
            },
            headers={"Accept": EXPORT_MEDIA_TYPES[format]},
        )
        return response.content

    async def list_entitlement_exceptions(
        self, instance_slug: str, *, include_inactive: bool = False
    ) -> builtins.list[EntitlementException]:
        """Return the instance's entitlement exceptions, latest start first, with their status.

        Args:
            instance_slug: The instance.
            include_inactive: Also return the revoked and ended ones. Only the active and the
                scheduled ones otherwise.
        """
        return await self._api.get_list(
            api_path("instances", instance_slug, "entitlement-exceptions"),
            EntitlementException,
            params={"filter": "all" if include_inactive else None},
        )

    async def list_usage_reports(
        self,
        instance_slug: str,
        entitlement_slug: str,
        *,
        from_: datetime | str | None = None,
        to: datetime | str | None = None,
        transaction_id: str | None = None,
        limit: int | None = None,
        resource_key: str | None = None,
    ) -> builtins.list[UsageReport]:
        """Return the usage history of one entitlement for an instance, oldest report first.

        Every report the API accepted in the range, with the counter before and after it and
        the limit in force. Decimals are strings, exact to the digit. Reports are kept for the
        organization's usage history retention.

        Args:
            instance_slug: The instance.
            entitlement_slug: The entitlement.
            from_: Start of the range, inclusive. Defaults to 30 days before ``to``; a moment
                before the usage history starts is refused (``ListUsageReports.OutsideRetention``).
            to: End of the range, exclusive. Defaults to now.
            transaction_id: Only the report sent with this key.
            limit: The most reports to return. Every page is walked when omitted.
            resource_key: Only the reports of this resource, on an entitlement that counts per
                resource. Without it, such an entitlement's history holds every resource's
                reports, each naming its ``resource_key``. Needs Kaiten 26.12.0 or later.

        A combined entitlement has no history of its own: it raises
        ``EntitlementIsCombinedError``. Read its sources' histories instead.
        """
        return await self._api.list_reports(
            api_path(
                "instances", instance_slug, "entitlements", entitlement_slug, "usage", "reports"
            ),
            UsageReport,
            params={
                "from": optional_datetime(from_),
                "to": optional_datetime(to),
                "transactionId": transaction_id,
                "resourceKey": resource_key,
            },
            limit=check_limit(limit),
        )

    async def revoke_entitlement_exception(self, instance_slug: str, exception_id: str) -> None:
        """Revoke an exception, which is kept: a scheduled one never starts, an active one ends.

        Revoking one already revoked or ended changes nothing.
        """
        await self._api.send_empty(
            "DELETE", api_path("instances", instance_slug, "entitlement-exceptions", exception_id)
        )


def _instance(
    *,
    name: str,
    customer_id: str,
    license_id: str,
    start_license_date: datetime | str,
    end_license_date: datetime | str,
    description: str,
    deployment_zone_id: str | None,
    metadata: Mapping[str, Any] | None,
) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "customerId": customer_id,
        "licenseId": license_id,
        "startLicenseDate": format_datetime(start_license_date),
        "endLicenseDate": format_datetime(end_license_date),
        **compact(
            {
                "deploymentZoneId": deployment_zone_id,
                "metadata": dict(metadata) if metadata is not None else None,
            }
        ),
    }


def _usage_path(instance_slug: str, entitlement_slug: str) -> str:
    return api_path("instances", instance_slug, "entitlements", entitlement_slug, "usage")


def _resource_path(instance_slug: str, entitlement_slug: str, resource_key: str, *rest: str) -> str:
    return api_path(
        "instances",
        instance_slug,
        "entitlements",
        entitlement_slug,
        "resources",
        check_resource_key(resource_key),
        *rest,
    )


def _report_path(instance_slug: str, entitlement_slug: str, resource_key: str | None) -> str:
    """Where a usage report goes: the entitlement's own counter, or one resource's."""
    if resource_key is None:
        return _usage_path(instance_slug, entitlement_slug)
    return _resource_path(instance_slug, entitlement_slug, resource_key, "usage")


def _usage_report(
    value: float, behavior: UsageBehavior, metadata: Mapping[str, Any] | None
) -> dict[str, Any]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"usage must be a number, got {type(value).__name__}")
    return compact(
        {
            "value": {"type": "number", "value": value},
            "behavior": behavior,
            "metadata": dict(metadata) if metadata is not None else None,
        }
    )
