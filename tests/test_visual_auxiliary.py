import asyncio
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.context.visual import visual_context
from app.infrastructure import visual
from app.main import create_app
from tests.conftest import ScriptedModel
from tests.test_post_initial import PostInitialModel


def observation():
    return {"role": "patient", "role_confirmed": True, "duration_seconds": 60,
            "samples": [{"seconds": i, "emotion": "sad" if i < 30 else "neutral"} for i in range(60)],
            "discrepancy_note": "35秒分类与文字不一致，请核对。"}


def test_visual_context_only_aligns_verified_real_messages(session):
    sample = session.model_dump(mode="json")
    mid = sample["messages"][0]["message_id"]
    sample["service_context"] = {"visual_observations": [observation()], "dialogue_time_ranges": [
        {"message_id": mid, "start_seconds": 0, "end_seconds": 15, "verified_by_user": True},
        {"message_id": "invented", "start_seconds": 0, "end_seconds": 15, "verified_by_user": True},
        {"message_id": mid, "start_seconds": 20, "end_seconds": 10, "verified_by_user": True},
        {"message_id": mid, "start_seconds": 15, "end_seconds": 20, "verified_by_user": False},
    ]}
    output = visual_context(sample)[0]
    assert len(output["dialogue_time_ranges"]) == 1
    assert output["start_distribution"] == {"sad": 1}
    assert output["end_distribution"] == {"neutral": 1}
    assert len(output["segments"]) == 2
    assert output["discrepancy_note"]
    sample["service_context"].pop("dialogue_time_ranges")
    assert visual_context(sample)[0]["alignment"] == "video_overview_only"
    sample["service_context"]["visual_observations"][0]["role_confirmed"] = False
    assert visual_context(sample) == []
    sample["service_context"]["visual_observations"] = [None, {"invalid": True}]
    assert visual_context(sample) == []


async def test_disabled_module_does_not_spawn_or_import_deepface(monkeypatch):
    monkeypatch.delenv("VISUAL_ANALYSIS_ENABLED", raising=False)
    async def forbidden(*args, **kwargs):
        raise AssertionError("worker must not start")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
    assert (await visual.analyze_video(b"video", ".mp4", "full"))["reason"] == "disabled"


async def test_worker_timeout_kills_and_cleans_private_file(monkeypatch):
    monkeypatch.setenv("VISUAL_ANALYSIS_ENABLED", "true")
    class Process:
        returncode = None
        killed = False
        source = None
        async def wait(self):
            if self.killed:
                self.returncode = -1
                return -1
            raise asyncio.TimeoutError()
        def kill(self):
            self.killed = True
    process = Process()
    async def spawn(*args, **kwargs):
        from pathlib import Path
        process.source = Path(args[3])
        assert process.source.read_bytes() == b"video"
        assert "app.infrastructure.visual_worker" in args
        return process
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    assert (await visual.analyze_video(b"video", ".mp4", "full"))["reason"] == "timeout"
    assert process.killed and not process.source.exists()


async def test_missing_worker_executable_does_not_raise(monkeypatch):
    monkeypatch.setenv("VISUAL_ANALYSIS_ENABLED", "true")
    async def spawn(*args, **kwargs):
        raise FileNotFoundError()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    assert (await visual.analyze_video(b"video", ".mp4", "full"))["status"] == "unavailable"


def test_visual_endpoint_is_independent_of_asr_key(tmp_path, catalog, monkeypatch):
    monkeypatch.delenv("VISUAL_ANALYSIS_ENABLED", raising=False)
    settings = replace(Settings(), database_url="sqlite:///" + str(tmp_path / "visual.sqlite3"), seed_demo=False)
    with TestClient(create_app(settings=settings, model=ScriptedModel(), catalog=catalog)) as client:
        assert client.post("/api/v1/media/visual?format=.mp4", content=b"video").json()["reason"] == "disabled"
        assert client.post("/api/v1/media/visual?format=.wav", content=b"audio").status_code == 422
        assert client.post("/api/v1/media/visual?format=.mp4&region=guess", content=b"v").status_code == 422


async def test_visual_difference_never_automatically_blocks_text_score(make_service, session):
    model = PostInitialModel(selected=["D4.1"])
    original = model.json
    seen = []
    async def inspect(system, payload, schema):
        assert "visual_observations" not in payload["dialogue"]["service_context"]
        if payload.get("visual_auxiliary"):
            assert "数值评分" in system
            seen.append(payload["visual_auxiliary"])
        return await original(system, payload, schema)
    model.json = inspect
    service, repo = await make_service(model, team_protocol="leader-review-v2")
    from app.rubrics.catalog import SkillCatalog, SkillKnowledgeSource
    service.catalog = SkillCatalog(Settings().skill_dir)
    service.knowledge = SkillKnowledgeSource(service.catalog)
    sample = session.model_copy(deep=True)
    sample.service_context["visual_observations"] = [observation()]
    report = await service.evaluate(sample)
    assert seen and report["visual_auxiliary"][0]["discrepancy_note"]
    assert report["quality_profile"]["overall_score"] is not None
    assert report["review_required"] is False
    state = await repo.get_run(report["evaluation_id"])
    assert state["session"]["service_context"]["visual_observations"][0]["samples"]
