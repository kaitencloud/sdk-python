# Copyright 2026 KAITEN INC
# SPDX-License-Identifier: Apache-2.0

"""Entitlements that count per resource, and combined ones: what the contract table cannot see.

The resource key's path and its early refusal, the cursor pages of the resources, the exact
weights of a combined entitlement's sources, the usage they read as, and the typed errors their
codes raise.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
from contract import sample
from helpers import body, respond

from kaitencloud import (
    CellsToDecideError,
    ConflictError,
    EntitlementIsCombinedError,
    InvalidResourceKeyError,
    NotPerResourceError,
    ResourceKeyNotAllowedError,
    ResourceKeyRequiredError,
    ResourceLimitReachedError,
    ThresholdExceededError,
    UnprocessableEntityError,
)
from kaitencloud.types import Entitlement

REPORTED = sample({"$ref": "#/components/schemas/ReportedEntitlementUsage"}, "core")
USAGE = sample({"$ref": "#/components/schemas/EntitlementUsage"}, "core")
ENTITLEMENT = sample({"$ref": "#/components/schemas/Entitlement"}, "core")
LICENSE = sample({"$ref": "#/components/schemas/License"}, "core")
RESOURCES = "/api/instances/acme-production/entitlements/sources/resources"


def problem(status: int, code: str, **extra: Any) -> dict[str, Any]:
    return {"title": "Refused", "status": status, "code": code, **extra}


# -- usage per resource -------------------------------------------------------------------------


def test_a_report_with_a_resource_key_moves_that_resources_counter(
    make_client: Callable[..., Any],
) -> None:
    client, recorder = make_client(respond(200, {**USAGE, "resourceKey": "workspace:42"}))

    usage = client.instances.report_usage(
        "acme-production", "sources", 1, resource_key="workspace:42"
    )

    assert recorder.only.url.raw_path == (
        b"/api/instances/acme-production/entitlements/sources/resources/workspace%3A42/usage"
    )
    assert body(recorder.only) == {"value": {"type": "number", "value": 1}, "behavior": "append"}
    assert usage.resource_key == "workspace:42"


def test_a_report_without_a_resource_key_still_moves_the_entitlements_counter(
    make_client: Callable[..., Any],
) -> None:
    client, recorder = make_client(respond(200, USAGE))
    client.instances.report_usage("acme-production", "seats", 1)
    assert recorder.only.url.path == "/api/instances/acme-production/entitlements/seats/usage"


def test_a_keyed_resource_report_sends_its_key_and_says_it_was_replayed(
    make_client: Callable[..., Any],
) -> None:
    answer = {**REPORTED, "resourceKey": "stigg"}
    client, recorder = make_client(respond(200, answer, headers={"Idempotent-Replayed": "true"}))

    result = client.instances.report_usage_detailed(
        "acme-production", "sources", 1, transaction_id="source-created:9f2c", resource_key="stigg"
    )

    assert recorder.only.url.path == f"{RESOURCES}/stigg/usage"
    assert recorder.only.headers["idempotency-key"] == "source-created:9f2c"
    assert result.replayed
    assert result.usage.resource_key == "stigg"


@pytest.mark.parametrize("key", ["", ".", "..", "a/b", "a b", "é", "x" * 129], ids=repr)
@pytest.mark.parametrize(
    "call",
    [
        lambda c, key: c.instances.report_usage("acme-production", "sources", 1, resource_key=key),
        lambda c, key: c.instances.report_usage_detailed(
            "acme-production", "sources", 1, resource_key=key
        ),
        lambda c, key: c.instances.get_resource_usage("acme-production", "sources", key),
        lambda c, key: c.instances.delete_entitlement_resource("acme-production", "sources", key),
    ],
    ids=["report", "report-detailed", "read", "delete"],
)
def test_a_malformed_resource_key_is_refused_before_anything_is_sent(
    make_client: Callable[..., Any], call: Callable[[Any, str], Any], key: str
) -> None:
    # ".." would be resolved away on the way out, and land on the entitlement's own counter.
    client, recorder = make_client(respond(200, USAGE))
    with pytest.raises(ValueError, match="resource key"):
        call(client, key)
    assert not recorder


@pytest.mark.parametrize("slug", [".", ".."])
@pytest.mark.parametrize(
    "call",
    [
        # ".." would resolve to DELETE /instances/acme-production: the instance itself.
        lambda c, slug: c.billing.instance_addons.detach("acme-production", slug),
        lambda c, slug: c.billing.instance_addons.detach(slug, "extra-seats"),
        lambda c, slug: c.instances.report_usage("acme-production", slug, 1),
        lambda c, slug: c.licenses.list_entitlements(slug),
    ],
    ids=["detach-addon", "detach-instance", "report", "list"],
)
def test_a_dot_segment_in_any_path_parameter_is_refused_before_anything_is_sent(
    make_client: Callable[..., Any], call: Callable[[Any, str], Any], slug: str
) -> None:
    client, recorder = make_client(respond(204))
    with pytest.raises(ValueError, match="path segment"):
        call(client, slug)
    assert not recorder


def test_a_slug_with_dots_inside_is_sent(make_client: Callable[..., Any]) -> None:
    client, recorder = make_client(respond(204))
    client.billing.instance_addons.detach("acme-production", "..x")
    assert recorder.only.url.raw_path == b"/api/instances/acme-production/addons/..x"


def test_the_longest_resource_key_is_accepted(make_client: Callable[..., Any]) -> None:
    key = "K._:-9" + "x" * 122
    client, recorder = make_client(respond(200, {**USAGE, "resourceKey": key}))
    assert (
        client.instances.get_resource_usage("acme-production", "sources", key).resource_key == key
    )
    assert recorder.only.url.path == f"{RESOURCES}/{key}/usage"


def resources(count: int) -> Callable[[httpx.Request], httpx.Response]:
    """The resources endpoint, paging by cursor as Kaiten does."""

    def handler(request: httpx.Request) -> httpx.Response:
        start = int(request.url.params.get("cursor") or 0)
        limit = int(request.url.params["limit"])
        keys = [f"r{n:04d}" for n in range(start, min(start + limit, count))]
        page: dict[str, Any] = {
            "items": [
                {"resourceKey": key, "value": {"type": "number", "value": 3}} for key in keys
            ],
            "hasMore": start + limit < count,
        }
        if page["hasMore"]:
            page["nextCursor"] = str(start + limit)
        return httpx.Response(200, json=page)

    return handler


def test_the_resources_of_an_entitlement_are_walked_page_after_page(
    make_client: Callable[..., Any],
) -> None:
    client, recorder = make_client(resources(450))

    rows = client.instances.list_entitlement_resources("acme-production", "sources")

    assert [row.resource_key for row in rows] == [f"r{n:04d}" for n in range(450)]
    assert rows[0].value.value == 3
    assert [request.url.params.get("cursor") for request in recorder] == [None, "200", "400"]
    assert {request.url.path for request in recorder} == {RESOURCES}


def test_the_resources_stop_at_their_ceiling(make_client: Callable[..., Any]) -> None:
    client, recorder = make_client(resources(450))
    rows = client.instances.list_entitlement_resources("acme-production", "sources", limit=3)
    assert len(rows) == 3
    assert recorder.only.url.params["limit"] == "3"


def test_deleting_a_resource_is_a_bodiless_delete(make_client: Callable[..., Any]) -> None:
    client, recorder = make_client(respond(204))
    assert (
        client.instances.delete_entitlement_resource("acme-production", "sources", "stigg") is None
    )
    assert (recorder.only.method, recorder.only.url.path) == ("DELETE", f"{RESOURCES}/stigg")
    assert not recorder.only.content


def test_deleting_a_resource_is_retried_because_it_converges(
    make_client: Callable[..., Any], delays: list[float]
) -> None:
    client, recorder = make_client(
        lambda request: httpx.Response(503 if len(recorder) == 1 else 204)
    )
    client.instances.delete_entitlement_resource("acme-production", "sources", "stigg")
    assert len(recorder) == 2


def test_the_usage_history_narrows_to_one_resource(make_client: Callable[..., Any]) -> None:
    client, recorder = make_client(respond(200, {"items": []}))
    client.instances.list_usage_reports("acme-production", "sources", resource_key="stigg")
    assert recorder.only.url.params["resourceKey"] == "stigg"

    client, recorder = make_client(respond(200, "reportSeq\n"))
    client.instances.export_usage_reports("acme-production", "sources", resource_key="stigg")
    assert recorder.only.url.params["resourceKey"] == "stigg"


def test_an_entitlements_usage_says_how_many_resources_count_and_are_full(
    make_client: Callable[..., Any],
) -> None:
    client, _ = make_client(respond(200, {**USAGE, "resources": {"count": 6, "atLimit": 2}}))

    meter = client.instances.get_usage("acme-production", "sources")

    assert meter.resources is not None
    assert (meter.resources.count, meter.resources.at_limit) == (6, 2)


def test_the_async_client_reads_and_reports_resources_too(
    make_async_client: Callable[..., Any],
) -> None:
    async def scenario() -> tuple[list[str], str | None]:
        client, recorder = make_async_client(resources(5))
        async with client:
            rows = await client.instances.list_entitlement_resources("acme-production", "sources")
        client, recorder = make_async_client(respond(200, {**USAGE, "resourceKey": "stigg"}))
        async with client:
            usage = await client.instances.report_usage(
                "acme-production", "sources", 1, resource_key="stigg"
            )
        assert recorder.only.url.path == f"{RESOURCES}/stigg/usage"
        return [row.resource_key for row in rows], usage.resource_key

    keys, key = asyncio.run(scenario())
    assert keys == ["r0000", "r0001", "r0002", "r0003", "r0004"]
    assert key == "stigg"


# -- combined entitlements ----------------------------------------------------------------------


def test_a_combined_entitlement_sends_its_sources_with_exact_weights(
    make_client: Callable[..., Any],
) -> None:
    client, recorder = make_client(respond(201, ENTITLEMENT))

    client.entitlements.create(
        name="Research credits",
        type="NUMBER",
        usage_source="COMBINED_USAGE",
        sources=[
            {"entitlementSlug": "firecrawl-credits", "weight": "0.4"},
            {"entitlementSlug": "exa-credits", "weight": Decimal("1.250")},
            {"entitlementSlug": "serp-calls", "weight": 2},
            {"entitlementSlug": "news-calls"},
        ],
    )

    sent = body(recorder.only)
    assert sent["usageSource"] == "COMBINED_USAGE"
    assert sent["sources"] == [
        {"entitlementSlug": "firecrawl-credits", "weight": "0.4"},
        {"entitlementSlug": "exa-credits", "weight": "1.250"},
        {"entitlementSlug": "serp-calls", "weight": "2"},
        {"entitlementSlug": "news-calls"},
    ]
    assert "limitScope" not in sent


def test_an_update_sends_the_sources_it_replaces(make_client: Callable[..., Any]) -> None:
    client, recorder = make_client(respond(204))

    client.entitlements.update(
        "research-credits",
        name="Research credits",
        sources=[{"entitlementSlug": "exa-credits", "weight": "0.0000000001"}],
    )

    assert body(recorder.only)["sources"] == [
        {"entitlementSlug": "exa-credits", "weight": "0.0000000001"}
    ]


def test_an_entitlements_sources_can_be_sent_back_as_read(make_client: Callable[..., Any]) -> None:
    read = {
        **ENTITLEMENT,
        "usageSource": "COMBINED_USAGE",
        "sources": [{"entitlementSlug": "exa-credits", "weight": "0.4"}],
    }
    client, recorder = make_client(respond(200, read))
    entitlement = client.entitlements.get("research-credits")

    client, recorder = make_client(respond(204))
    client.entitlements.update(
        "research-credits",
        name=entitlement.name,
        usage_source=entitlement.usage_source,
        sources=entitlement.to_dict()["sources"],
    )

    assert body(recorder.only)["sources"] == read["sources"]
    assert body(recorder.only)["usageSource"] == "COMBINED_USAGE"


def test_an_entitlements_source_models_can_be_sent_back_as_they_are(
    make_client: Callable[..., Any],
) -> None:
    read = {
        **ENTITLEMENT,
        "usageSource": "COMBINED_USAGE",
        "sources": [
            {"entitlementSlug": "exa-credits", "weight": "0.4"},
            {"entitlementSlug": "crawl-credits"},
        ],
    }
    client, _ = make_client(respond(200, read))
    entitlement = client.entitlements.get("research-credits")

    client, recorder = make_client(respond(204))
    client.entitlements.update(
        "research-credits", name=entitlement.name, sources=entitlement.sources
    )

    assert body(recorder.only)["sources"] == read["sources"]


@pytest.mark.parametrize(
    "weight",
    [0.4, True, "0", "0.0", "-1", "1e3", "123456789", "0.12345678901", "", Decimal("NaN")],
    ids=repr,
)
def test_a_weight_the_api_would_refuse_is_refused_before_sending(
    make_client: Callable[..., Any], weight: Any
) -> None:
    client, recorder = make_client(respond(201, ENTITLEMENT))
    with pytest.raises(ValueError, match="weight"):
        client.entitlements.create(
            name="Research credits",
            usage_source="COMBINED_USAGE",
            sources=[{"entitlementSlug": "exa-credits", "weight": weight}],
        )
    assert not recorder


def test_a_combined_entitlements_usage_details_each_source(
    make_client: Callable[..., Any],
) -> None:
    sources = [
        {"entitlementSlug": "firecrawl-credits", "weight": "0.4", "usage": 300, "limit": 1000},
        {"entitlementSlug": "exa-credits", "weight": "1", "usage": 20, "limit": -1},
    ]
    client, _ = make_client(respond(200, {**USAGE, "sources": sources}))

    meter = client.instances.get_usage("acme-production", "research-credits")

    assert meter.sources is not None
    assert [(s.entitlement_slug, s.weight, s.usage, s.limit) for s in meter.sources] == [
        ("firecrawl-credits", "0.4", 300, 1000),
        ("exa-credits", "1", 20, -1),
    ]


def test_an_entitlement_reads_its_scope_and_source() -> None:
    entitlement = Entitlement.model_validate(
        {**ENTITLEMENT, "limitScope": "RESOURCE", "usageSource": "CALCULATED_USAGE"}
    )
    assert (entitlement.limit_scope, entitlement.usage_source) == ("RESOURCE", "CALCULATED_USAGE")
    older = {
        key: value
        for key, value in ENTITLEMENT.items()
        if key not in {"limitScope", "usageSource", "sources"}
    }
    assert Entitlement.model_validate(older).limit_scope is None


# -- typed errors -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "call"),
    [
        (
            "ReportEntitlementUsageMetric.EntitlementIsCombined",
            lambda c: c.instances.report_usage("acme-production", "research-credits", 1),
        ),
        (
            "ListUsageReports.EntitlementIsCombined",
            lambda c: c.instances.list_usage_reports("acme-production", "research-credits"),
        ),
        (
            "AssociateEntitlementToLicense.EntitlementIsCombined",
            lambda c: c.licenses.associate_entitlement("growth", "research-credits", 10),
        ),
    ],
    ids=["report", "history", "grant"],
)
def test_an_operation_refusing_a_combined_entitlement_raises_its_typed_error(
    make_client: Callable[..., Any], code: str, call: Callable[[Any], Any]
) -> None:
    client, _ = make_client(respond(422, problem(422, code)))
    with pytest.raises(EntitlementIsCombinedError) as raised:
        call(client)
    assert isinstance(raised.value, UnprocessableEntityError)
    assert raised.value.code == code


def test_a_report_past_the_ceiling_of_resources_raises_its_typed_error(
    make_client: Callable[..., Any],
) -> None:
    code = "ReportEntitlementUsageMetric.ResourceLimitReached"
    client, recorder = make_client(respond(422, problem(422, code)))
    with pytest.raises(ResourceLimitReachedError):
        client.instances.report_usage("acme-production", "sources", 1, resource_key="new-one")
    assert len(recorder) == 1


@pytest.mark.parametrize(
    ("code", "error", "call"),
    [
        (
            "ListEntitlementResources.NotPerResource",
            NotPerResourceError,
            lambda c: c.instances.list_entitlement_resources("acme-production", "seats"),
        ),
        (
            "GetEntitlementResourceUsage.InvalidResourceKey",
            InvalidResourceKeyError,
            lambda c: c.instances.get_resource_usage("acme-production", "sources", "workspace:42"),
        ),
        (
            "ReportEntitlementUsageMetric.ResourceKeyRequired",
            ResourceKeyRequiredError,
            lambda c: c.instances.report_usage("acme-production", "sources", 1),
        ),
        (
            "ReportEntitlementUsageMetric.ResourceKeyNotAllowed",
            ResourceKeyNotAllowedError,
            lambda c: c.instances.report_usage("acme-production", "seats", 1, resource_key="x"),
        ),
    ],
    ids=["not-per-resource", "invalid-key", "key-required", "key-not-allowed"],
)
def test_the_refusals_of_a_per_resource_entitlement_raise_their_typed_errors(
    make_client: Callable[..., Any], code: str, error: type[Exception], call: Callable[[Any], Any]
) -> None:
    client, _ = make_client(respond(422, problem(422, code)))
    with pytest.raises(error) as raised:
        call(client)
    assert isinstance(raised.value, UnprocessableEntityError)
    assert raised.value.code == code


def test_a_report_at_the_cap_of_one_resource_is_still_a_threshold(
    make_client: Callable[..., Any],
) -> None:
    code = "ReportEntitlementUsageMetric.ThresholdExceeded"
    client, _ = make_client(respond(409, problem(409, code)))
    with pytest.raises(ThresholdExceededError):
        client.instances.report_usage("acme-production", "sources", 1, resource_key="stigg")


def test_a_version_with_cells_to_decide_is_not_published(make_client: Callable[..., Any]) -> None:
    refusal = problem(
        409,
        "PublishLicense.CellsToDecide",
        errors=[
            {"location": "entitlements[0]", "value": "premium-support"},
            {"location": "entitlements[1]", "value": "sso"},
        ],
    )
    client, _ = make_client(respond(409, refusal))

    with pytest.raises(CellsToDecideError) as raised:
        client.licenses.publish("growth-v2")

    assert isinstance(raised.value, ConflictError)
    assert raised.value.entitlement_slugs == ["premium-support", "sso"]


@pytest.mark.parametrize(
    ("status", "code", "error"),
    [
        (422, "ReportEntitlementUsageMetric.AiIdempotencyKeyUnsupported", UnprocessableEntityError),
        (409, "Something.EntitlementIsCombined", ConflictError),
        (409, "PublishLicense.NotADraft", ConflictError),
    ],
)
def test_a_code_without_a_typed_error_keeps_its_status_error(
    make_client: Callable[..., Any], status: int, code: str, error: type[Exception]
) -> None:
    client, _ = make_client(respond(status, problem(status, code)))
    with pytest.raises(error) as raised:
        client.licenses.publish("growth-v2")
    assert type(raised.value) is error


# -- a license version's entitlement notes ------------------------------------------------------

NOTES = [
    {
        "entitlementSlug": "premium-support",
        "note": "Ask sales whether this tier keeps priority support",
        "toDecide": True,
        "createdBy": {"id": "u1"},
        "createdAt": "2026-12-01T12:00:00Z",
        "updatedBy": {"id": "u2"},
        "updatedAt": "2026-12-02T12:00:00Z",
    },
    {
        "entitlementSlug": "seats",
        "note": "Matches the 2026 price list",
        "toDecide": False,
        "createdBy": {"id": "u1"},
        "createdAt": "2026-12-01T12:00:00Z",
        "updatedBy": {"id": "u1"},
        "updatedAt": "2026-12-01T12:00:00Z",
    },
]


def test_the_notes_say_which_cells_are_still_to_decide(make_client: Callable[..., Any]) -> None:
    client, recorder = make_client(respond(200, NOTES))

    notes = client.licenses.get_entitlement_notes("growth-v2")

    assert (recorder.only.method, recorder.only.url.path) == (
        "GET",
        "/api/licenses/growth-v2/entitlement-notes",
    )
    assert [note.entitlement_slug for note in notes if note.to_decide] == ["premium-support"]
    assert notes[0].updated_by.id == "u2"
    assert notes[1].to_dict() == NOTES[1]


def test_a_version_without_notes_has_none(make_client: Callable[..., Any]) -> None:
    client, _ = make_client(respond(200, []))
    assert client.licenses.get_entitlement_notes("growth-v2") == []


def test_the_async_client_reads_the_notes_too(make_async_client: Callable[..., Any]) -> None:
    async def scenario() -> list[str]:
        client, recorder = make_async_client(respond(200, NOTES))
        async with client:
            notes = await client.licenses.get_entitlement_notes("growth-v2")
        assert recorder.only.url.path == "/api/licenses/growth-v2/entitlement-notes"
        return [note.entitlement_slug for note in notes if note.to_decide]

    assert asyncio.run(scenario()) == ["premium-support"]
