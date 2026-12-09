import pytest

from app.config import Settings
from app.context.service import preprocess, provided_dialogue_window
from app.rubrics.catalog import SkillCatalog, SkillKnowledgeSource
from app.team.post_initial_protocol import PROTOCOL_V2
from tests.test_post_initial import PostInitialModel


def test_provided_text_window_preserves_original_flag_and_rejects_missing_content(session):
    sample = session.model_copy(deep=True, update={"evaluation_scope": "provided_dialogue", "observation_complete": False})
    normalized = provided_dialogue_window(preprocess(sample))
    assert normalized["observation_complete"] is True
    assert normalized["service_context"]["source_observation_complete"] is False
    assert normalized["evaluation_scope"] == "provided_dialogue"
    for context in ({"input_truncated": True}, {"missing_segments": True}):
        sample.service_context = context
        assert not provided_dialogue_window(preprocess(sample))["observation_complete"]
    sample.service_context = {}
    sample.messages[0].modality = "audio"
    assert not provided_dialogue_window(preprocess(sample))["observation_complete"]
    sample.messages[0].modality = "text"
    sample.messages[0].role = "unknown"
    assert not provided_dialogue_window(preprocess(sample))["observation_complete"]
    window = session.model_copy(update={"evaluation_scope": "service_window", "observation_complete": False})
    assert not provided_dialogue_window(preprocess(window))["observation_complete"]


@pytest.mark.parametrize("mid,rules,has_score", [
    ("D6.1", ["urgent_safety_review"], True),
    ("D6.1", ["safety_response_gap"], True),
    ("D6.1", ["urgent_safety_review", "special_population_protocol"], False),
    ("D6.1", ["context_ambiguous"], False),
    ("D6.2", ["referral_need_uncertain"], False),
])
async def test_review_reminders_and_true_score_blockers_are_distinct(make_service, session, mid, rules, has_score):
    model = PostInitialModel(selected=[mid])
    original = model.json
    async def tagged(system, payload, schema):
        result = await original(system, payload, schema)
        for row in result.get("findings", []):
            if row["metric_id"] == mid:
                row["review_rule_ids"] = rules
        for item in result.get("items", []):
            if item["finding"]["metric_id"] == mid:
                item["finding"]["review_rule_ids"] = rules
        return result
    model.json = tagged
    service, repo = await make_service(model, team_protocol=PROTOCOL_V2)
    service.catalog = SkillCatalog(Settings().skill_dir)
    service.knowledge = SkillKnowledgeSource(service.catalog)
    sample = session.model_copy(update={"evaluation_scope": "provided_dialogue", "observation_complete": False})
    report = await service.evaluate(sample)
    state = await repo.get_run(report["evaluation_id"])
    assert state["session"]["observation_complete"]
    assert not state["session"]["service_context"]["source_observation_complete"]
    assert report["team"]["stop_reason"] == "completed"
    assert report["review_required"]
    assert (report["quality_profile"]["overall_score"] is not None) == has_score
    row = next(f for a in report["agent_results"] for f in a["findings"] if f["metric_id"] == mid)
    assert (row["score"] == 4) == has_score
    assert row["review_flags"] == [r for r in rules if r in {"urgent_safety_review", "safety_response_gap"}]
    assert set(row["limitations"]) == set(rules)
