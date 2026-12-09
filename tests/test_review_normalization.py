"""Replay the observed contradictory proposals through every evaluation phase."""
import json
from pathlib import Path

import pytest

from app.config import Settings
from app.domain.models import Session
from app.rubrics.catalog import SkillCatalog, SkillKnowledgeSource
from app.team.post_initial_protocol import PROTOCOL_V2
from app.team.tools import TeamTools
from tests.test_post_initial import PostInitialModel
from tests.test_scoring_recovery import finding, real_state


def test_review_normalization_keeps_original_proposal_and_still_rejects_bad_references():
    state = real_state()
    state["team"]["grouped_initial"] = True
    state["session"]["observation_complete"] = False
    proposal = finding("D3.2", review_rule_ids=["source_incomplete"])
    proposal["claims"][0]["polarity"] = "absent"
    result = TeamTools(Settings(), None).submit(state, "evaluator:D1", {"findings": [proposal]})
    assert not result["rejected"]
    stored = state["team"]["tasks"]["evaluator:D1"]["findings"]["D3.2"]
    assert stored["score"] is None and stored["status"] == "NOT_EVALUABLE"
    assert stored["original_proposal"] == proposal
    assert stored["original_proposal"]["score"] == 4
    assert stored["claims"] == []
    tools = TeamTools(Settings(), None)
    assert "Unknown evidence" in tools.submit(state, "evaluator:D1", {"findings": [
        finding("D3.1", evidence_ids=["invented"], review_rule_ids=["source_incomplete"])
    ]})["rejected"][0]["error"]
    assert "Unknown manual review rule" in tools.submit(state, "evaluator:D1", {"findings": [
        finding("D3.1", review_rule_ids=["invented"])
    ]})["rejected"][0]["error"]
    blocked = tools.submit(state, "evaluator:D2", {"findings": [finding("D2.1")]})
    assert not blocked["rejected"]
    timing = state["team"]["tasks"]["evaluator:D2"]["findings"]["D2.1"]
    assert timing["score"] is None and timing["review_rule_ids"] == ["timing_policy_pending"]


@pytest.mark.parametrize("stage", ["initial_evaluation", "leader_preliminary", "leader_revision",
                                  "leader_final", "evaluator_feedback_1"])
async def test_numeric_review_conflict_is_consistent_in_all_phases(make_service, session, stage):
    model = PostInitialModel(selected=["D1.1"])
    model.mode = "dissent"
    original = model.json
    async def conflicting(system, payload, schema):
        result = await original(system, payload, schema)
        if payload["purpose"] == stage:
            for row in result.get("findings", []):
                row["review_rule_ids"] = ["source_incomplete"]
            for item in result.get("items", []):
                item["finding"]["review_rule_ids"] = ["source_incomplete"]
            for item in result.get("feedback", []):
                item["revised_finding"] = finding(item["metric_id"], review_rule_ids=["source_incomplete"])
        return result
    model.json = conflicting
    service, repo = await make_service(model, team_protocol=PROTOCOL_V2)
    report = await service.evaluate(session)
    state = await repo.get_run(report["evaluation_id"])
    assert report["team"]["stop_reason"] == "completed"
    normalized = [f for f in state["team"]["finding_history"] if f.get("review_normalization")]
    assert normalized and all(f["score"] is None for f in normalized)
    if stage == "leader_final":
        assert state["team"]["final_findings"]["D1.1"]["score"] is None


class HistoricalFailureModel(PostInitialModel):
    """Reproduces recorded failure types, not real model quality or clinical judgment."""
    async def json(self, system, payload, schema):
        result = await super().json(system, payload, schema)
        eid = next(m["evidence_id"] for m in payload["dialogue"]["messages"]
                   if m["role"] == "doctor" and m["evidence_id"])
        if payload["purpose"] == "initial_evaluation":
            for row in result["findings"]:
                if row["metric_id"] in {"D3.2", "D5.1", "D5.2", "D5.3", "D5.4"}:
                    row["claims"][0]["polarity"] = "absent"
                if row["metric_id"] in {"D6.1", "D6.2"}:
                    row.update(status="NOT_APPLICABLE", score=None, claims=[], evidence_ids=[])
        if payload["purpose"].startswith("leader_") and "items" in result:
            for item in result["items"]:
                if item["finding"]["metric_id"] == "D3.2":
                    item["finding"]["review_rule_ids"] = ["source_incomplete"]
                if item["finding"]["metric_id"] == "D6.1":
                    item["finding"].update(status="NOT_APPLICABLE", score=None, claims=[], evidence_ids=[])
                if item["finding"]["metric_id"] == "D3.4" and payload["purpose"] == "leader_preliminary":
                    for field in ("factual_resolution", "decision_method", "responses"):
                        item.pop(field)
        return json.loads(json.dumps(result).replace('"e-m1"', json.dumps(eid)))


@pytest.mark.parametrize("sample", sorted(Path("examples/private/real-tests-20261208").glob("*.json")),
                         ids=lambda path: path.name.split(".")[0])
async def test_real_sample_entrypoints_with_historical_failures(make_service, sample):
    session = Session.model_validate_json(sample.read_text(encoding="utf-8"))
    model = HistoricalFailureModel(selected=list(SkillCatalog(Settings().skill_dir).metrics))
    service, _ = await make_service(model, team_protocol=PROTOCOL_V2)
    service.catalog = SkillCatalog(Settings().skill_dir)
    service.knowledge = SkillKnowledgeSource(service.catalog)
    report = await service.evaluate(session)
    assert report["team"]["stop_reason"] == "completed"
    assert report["status"] != "failed"
    assert report["collaboration"]["round_count"] >= 1
    assert report["collaboration"]["round_count"] <= 3
    assert report["team"]["model_call_count"] <= 180
