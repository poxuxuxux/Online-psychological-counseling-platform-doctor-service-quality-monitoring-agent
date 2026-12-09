import json
from collections import Counter
from pathlib import Path

import pytest

from app.config import Settings
from app.domain.models import Session
from app.rubrics.catalog import SkillCatalog, SkillKnowledgeSource
from app.team.lead_protocol import LeaderProtocol
from app.team.post_initial_protocol import PROTOCOL_V2, initialize_post_initial
from tests.test_post_initial import PostInitialModel
from tests.test_review_normalization import HistoricalFailureModel


def test_batch_recovers_and_resets_on_new_phase():
    skills = SkillCatalog(Settings().skill_dir).snapshot()
    data = {"team": initialize_post_initial(skills, "test")}
    agent = "evaluator:effectiveness"
    runtime = LeaderProtocol(Settings(), None, None, None)
    assert runtime._batch_size(data, agent, "initial_evaluation") == 2
    runtime._error(data, agent, "initial_evaluation", "D3.1", ValueError("test"))
    assert runtime._batch_size(data, agent, "initial_evaluation") == 1
    assert runtime._batch_size(data, agent, "evaluator_feedback_1", 0) == 6
    runtime._error(data, agent, "evaluator_feedback_1", "D3.1", ValueError("test"))
    assert runtime._batch_size(data, agent, "evaluator_feedback_1", 0) == 3
    for _ in range(2):
        runtime._consume(data, agent, "evaluator_feedback_1",
                         {"report_version": 0, "feedback": [{"metric_id": "D3.1"}]},
                         "feedback", ["D3.1"], lambda mid, item: None, 0)
    assert runtime._batch_size(data, agent, "evaluator_feedback_1", 0) == 6
    runtime._error(data, agent, "evaluator_feedback_1", "D3.2", ValueError("test"))
    assert runtime._batch_size(data, agent, "evaluator_feedback_2", 1) == 6


SAMPLES = sorted(Path("examples/private/real-tests-20261208").glob("real-test-001*.json"))


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda path: path.stem)
async def test_full_three_round_real_input_replay_has_bounded_calls_and_preserves_all_reviews(make_service, sample):
    class Replay(HistoricalFailureModel):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.input_characters = 0
            self.error_stages = set()
        async def json(self, system, payload, schema):
            assert "finding_schema" not in payload
            assert "original_proposal" not in json.dumps(payload)
            self.input_characters += (len(system) + len("\nReturn JSON matching this schema:\n")
                                      + len(json.dumps(schema, ensure_ascii=False, separators=(",", ":")))
                                      + len(json.dumps(payload, ensure_ascii=False, separators=(",", ":"))))
            result = await super().json(system, payload, schema)
            purpose = payload["purpose"]
            if (purpose.startswith("evaluator_feedback_") and purpose not in self.error_stages
                    and payload["task"]["assigned_agent"] == "evaluator:effectiveness"):
                self.error_stages.add(purpose)
                result["feedback"][-1].pop("issue_type")
            if purpose == "leader_final":
                for item in result["items"]:
                    if item["finding"]["status"] == "NOT_EVALUABLE":
                        item["decision_method"] = "not_evaluable"
                    elif item["finding"]["status"] == "NOT_APPLICABLE":
                        item["decision_method"] = "not_applicable"
            return result

    catalog = SkillCatalog(Settings().skill_dir)
    model = Replay(selected=list(catalog.metrics))
    model.mode = "dissent"
    service, repo = await make_service(model, team_protocol=PROTOCOL_V2)
    service.catalog = catalog
    service.knowledge = SkillKnowledgeSource(catalog)
    report = await service.evaluate(Session.model_validate_json(sample.read_text(encoding="utf-8")))
    assert report["team"]["stop_reason"] == "completed"
    assert report["collaboration"]["round_count"] == 3
    assert report["team"]["model_call_count"] <= 90
    assert model.input_characters < 3_000_000
    phases = Counter(p["purpose"] for p in model.payloads)
    assert sum(count for purpose, count in phases.items() if purpose.startswith("evaluator_feedback_")) <= 40
    state = await repo.get_run(report["evaluation_id"])
    for feedback in state["team"]["feedback"].values():
        assert len(feedback) == 3
        assert all(set(items) == set(catalog.metrics) for items in feedback.values())
    assert any(f.get("original_proposal") for f in state["team"]["finding_history"])
    print("Replay calls:", report["team"]["model_call_count"], "input characters:", model.input_characters,
          "feedback calls:", sum(count for purpose, count in phases.items() if purpose.startswith("evaluator_feedback_")))


async def test_only_disputed_metric_needs_leader_revision_and_final_model_calls(make_service, session):
    class SelectiveReview(HistoricalFailureModel):
        async def json(self, system, payload, schema):
            result = await super().json(system, payload, schema)
            for item in result.get("feedback", []):
                if item["metric_id"] != "D3.4":
                    item.update(decision="agree", issue_type="none", revised_finding=None)
            return result
    catalog = SkillCatalog(Settings().skill_dir)
    model = SelectiveReview(selected=list(catalog.metrics))
    model.mode = "dissent"
    service, repo = await make_service(model, team_protocol=PROTOCOL_V2)
    service.catalog = catalog
    service.knowledge = SkillKnowledgeSource(catalog)
    report = await service.evaluate(session)
    assert report["team"]["stop_reason"] == "completed"
    requests = [p for p in model.payloads if p["purpose"] in {"leader_revision", "leader_final"}]
    assert len(requests) == 3
    assert all(p["requested_metric_ids"] == ["D3.4"] for p in requests)
    state = await repo.get_run(report["evaluation_id"])
    assert len(state["team"]["final_findings"]) == 18
    assert state["team"]["final_findings"]["D3.1"]["decision_method"] == "consensus"
    for feedback in state["team"]["feedback"].values():
        assert all(set(items) == set(catalog.metrics) for items in feedback.values())
    print("Selective-dispute total calls:", report["team"]["model_call_count"])


async def test_carried_consensus_is_reopened_when_later_feedback_disagrees(make_service, session):
    model = PostInitialModel(selected=["D1.1", "D3.1"])
    model.mode = "dissent"
    original = model.json
    async def feedback(system, payload, schema):
        result = await original(system, payload, schema)
        for item in result.get("feedback", []):
            if item["metric_id"] == "D1.1" and payload["round"] != 2:
                item.update(decision="agree", issue_type="none", revised_finding=None)
        return result
    model.json = feedback
    service, _ = await make_service(model, team_protocol=PROTOCOL_V2)
    service.catalog = SkillCatalog(Settings().skill_dir)
    service.knowledge = SkillKnowledgeSource(service.catalog)
    report = await service.evaluate(session)
    assert report["team"]["stop_reason"] == "completed"
    revisions = [p for p in model.payloads if p["purpose"] == "leader_revision"]
    assert revisions[0]["requested_metric_ids"] == ["D3.1"]
    assert set(revisions[1]["requested_metric_ids"]) == {"D1.1", "D3.1"}
