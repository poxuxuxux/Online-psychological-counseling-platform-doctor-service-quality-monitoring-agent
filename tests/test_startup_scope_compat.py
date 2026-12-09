"""Old local databases must still boot after adding per-run evaluation scope."""
from dataclasses import replace

import httpx
import pytest

from app.config import Settings
from app.context.service import preprocess
from app.demo import sessions
from app.infrastructure.repository import Repository
from app.main import create_app
from tests.conftest import ScriptedModel


async def test_existing_demo_database_starts_twice_without_rewriting_inputs(tmp_path, catalog):
    settings = replace(Settings(), database_url="sqlite:///" + str(tmp_path / "old.sqlite3"))
    repo = Repository(settings.database_url)
    await repo.initialize()
    originals = []
    for sample in sessions():
        old = preprocess(sample)
        old.pop("evaluation_scope")  # The exact shape before this field existed.
        await repo.save_session(old)
        originals.append(old)
    for _ in range(2):
        app = create_app(settings=settings, repository=repo, model=ScriptedModel(), catalog=catalog)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                assert (await client.get("/health")).status_code == 200
                assert (await client.get("/")).status_code == 200
            # Starting an evaluation of a seeded sample must not clash with seeding.
            run_id = await app.state.container.service.create(sessions()[0])
            state = await repo.get_run(run_id)
            assert state["session"]["service_context"]["evaluation_scope"] == "provided_dialogue"
        for original in originals:
            assert await repo.session(original["session_id"]) == original


async def test_scoped_run_preserves_source_input_on_repeated_evaluation(make_service, session):
    service, repo = await make_service(team_protocol="leader-review-v2")
    sample = session.model_copy(deep=True, update={"evaluation_scope": "provided_dialogue", "observation_complete": False})
    original = preprocess(sample)
    legacy = {key: value for key, value in original.items() if key != "evaluation_scope"}
    await repo.save_session(legacy)
    for _ in range(2):
        run_id = await service.create(sample)
        state = await repo.get_run(run_id)
        assert state["session"]["observation_complete"] is True
        assert state["session"]["service_context"]["source_observation_complete"] is False
        assert await repo.session(sample.session_id) == legacy
        assert preprocess(sample) == original


@pytest.mark.parametrize("change", [
    {"doctor_id": "different"},
    {"observation_complete": True},
    {"evaluation_scope": "service_window"},
    {"service_context": {"changed": True}},
])
async def test_scope_compatibility_still_rejects_changed_immutable_inputs(make_service, session, change):
    _, repo = await make_service()
    original = preprocess(session.model_copy(update={"evaluation_scope": "provided_dialogue", "observation_complete": False}))
    original.pop("evaluation_scope")
    await repo.save_session(original)
    incoming = {**original, "evaluation_scope": "provided_dialogue", **change}
    with pytest.raises(ValueError, match="immutable"):
        await repo.save_session(incoming)
    assert await repo.session(session.session_id) == original
