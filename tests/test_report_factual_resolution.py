"""Pending hypotheses enter discussion but cannot become final scores."""
import pytest

from app.team.post_initial_protocol import PROTOCOL_V2
from app.team.protocol_models import leader_batch_schema
from tests.test_post_initial import PostInitialModel


def test_final_schema_enforces_fact_dependency():
    assert "allOf" not in leader_batch_schema(final=False)["$defs"]["LeaderItem"]
    rule = leader_batch_schema(final=True)["$defs"]["LeaderItem"]["allOf"][0]
    assert rule["then"]["properties"]["finding"]["properties"] == {
        "status": {"const": "NOT_EVALUABLE"}, "score": {"type": "null"}}


@pytest.mark.parametrize("never_resolved", [False, True])
async def test_pending_p0_cannot_become_early_consensus(make_service, session, never_resolved):
    model = PostInitialModel(selected=["D1.1", "D2.1"])
    original = model.json

    async def conflicting(system, payload, schema):
        result = await original(system, payload, schema)
        if payload["purpose"].startswith("leader_") and "items" in result:
            for item in result["items"]:
                if (item["finding"]["metric_id"] == "D1.1"
                        and (payload["purpose"] == "leader_preliminary" or never_resolved)):
                    item["factual_resolution"] = "unresolved"
        return result

    model.json = conflicting
    service, repo = await make_service(model, team_protocol=PROTOCOL_V2)
    report = await service.evaluate(session)
    state = await repo.get_run(report["evaluation_id"])
    p0 = state["team"]["reports"][0]["items"]["D1.1"]
    assert p0["factual_resolution"] == "unresolved"
    assert p0["finding"]["score"] == 4
    assert "待核对候选" in p0["question"]
    assert sum(p["purpose"] == "leader_preliminary" for p in model.payloads) == 1
    assert any(p["purpose"] == "leader_revision" for p in model.payloads)
    if never_resolved:
        assert report["team"]["stop_reason"] == "metric_submission_rejected"
        assert report["quality_profile"]["overall_score"] is None
        assert state["team"]["final_findings"]["D1.1"]["score"] is None
    else:
        assert report["status"] == "completed"
        assert report["quality_profile"]["overall_score"] == 4
        assert report["collaboration"]["round_count"] == 2


async def test_revision_step_budget_is_per_version(make_service, session):
    model = PostInitialModel(selected=["D1.1"])
    model.mode = "dissent"
    service, _ = await make_service(model, team_protocol=PROTOCOL_V2, max_steps=1)
    report = await service.evaluate(session)
    assert report["status"] == "completed"
    assert report["collaboration"]["round_count"] == 3


@pytest.mark.parametrize("stage", ["leader_preliminary", "leader_revision", "leader_final"])
async def test_leader_repeated_absence_with_incomplete_observation_keeps_empty_score(make_service, session, stage):
    model = PostInitialModel(selected=["D1.1"])
    model.mode = "dissent"
    original = model.json
    attempts = 0

    async def absence(system, payload, schema):
        nonlocal attempts
        result = await original(system, payload, schema)
        if payload["purpose"] == stage:
            attempts += 1
            for item in result["items"]:
                item["finding"]["claims"][0]["polarity"] = "absent"
        return result

    model.json = absence
    service, repo = await make_service(model, team_protocol=PROTOCOL_V2)
    report = await service.evaluate(session.model_copy(update={"observation_complete": False}))
    state = await repo.get_run(report["evaluation_id"])
    assert report["team"]["stop_reason"] == "completed"
    events = [e for e in state["team"]["events"] if e["action"] == "finding_review_normalized"
              and e["actor"] == "team_lead" and e["detail"].get("purpose") == stage]
    assert events and all(e["detail"]["purpose"] == stage for e in events)
    assert attempts in (1, 2)
    empty = [r["items"]["D1.1"] for r in state["team"]["reports"]
             if r["items"]["D1.1"]["finding"]["status"] == "NOT_EVALUABLE"]
    assert empty and all(r["finding"]["score"] is None and not r["finding"]["claims"] for r in empty)
    if stage == "leader_final":
        assert state["team"]["final_findings"]["D1.1"]["score"] is None


@pytest.mark.parametrize("stage", ["leader_preliminary", "leader_final"])
async def test_alternating_not_applicable_and_absence_errors_share_uncertainty_handling(make_service, session, stage):
    from tests.test_leader_protocol import finding
    model = PostInitialModel(selected=["D1.1"])
    model.mode = "dissent"
    original = model.json
    attempts = 0
    async def alternating(system, payload, schema):
        nonlocal attempts
        result = await original(system, payload, schema)
        if payload["purpose"] == stage:
            attempts += 1
            for item in result["items"]:
                if attempts % 2:
                    item["finding"] = finding("D1.1", None, status="NOT_APPLICABLE", evidence_ids=[], claims=[])
                else:
                    item["finding"]["claims"][0]["polarity"] = "absent"
        return result
    model.json = alternating
    service, repo = await make_service(model, team_protocol=PROTOCOL_V2)
    report = await service.evaluate(session.model_copy(update={"observation_complete": False}))
    state = await repo.get_run(report["evaluation_id"])
    assert report["team"]["stop_reason"] == "completed"
    assert attempts == 1
    item = state["team"]["reports"][0 if stage == "leader_preliminary" else -1]["items"]["D1.1"]
    assert item["finding"]["status"] == "NOT_EVALUABLE"
    assert item["finding"]["score"] is None
    assert item["finding"]["review_rule_ids"] == ["source_incomplete"]


async def test_missing_p0_phase_fields_are_conservative_and_cannot_finalize_score(make_service, session):
    model = PostInitialModel(selected=["D1.1"])
    original = model.json
    async def omitted(system, payload, schema):
        result = await original(system, payload, schema)
        if payload["purpose"] == "leader_preliminary":
            for item in result["items"]:
                for field in ("factual_resolution", "decision_method", "responses"):
                    item.pop(field)
        return result
    model.json = omitted
    service, repo = await make_service(model, team_protocol=PROTOCOL_V2)
    report = await service.evaluate(session)
    state = await repo.get_run(report["evaluation_id"])
    first = state["team"]["reports"][0]["items"]["D1.1"]
    assert first["factual_resolution"] == "unresolved"
    assert first["decision_method"] == "provisional" and first["responses"] == []
    assert report["team"]["stop_reason"] == "completed"
    assert report["collaboration"]["round_count"] == 2
    assert any(e["action"] == "leader_stage_fields_defaulted" for e in state["team"]["events"])
