"""Exercise ownership, advisor assignment, and daily-job scoping over HTTP."""
import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base, get_db
from app.core.geo import default_ma001_geojson, geojson_to_text
from app.core.security import create_access_token
from app.domain.models import Farmer, Message, Plot, Recommendation
from app.main import app
from app.workers import daily
from app.api.v1 import ask, jobs, recommendations, plots
from app.services import explain


@pytest.fixture(autouse=True)
def disable_grok_by_default(monkeypatch):
    monkeypatch.setattr(settings, "grok_api", "")
    monkeypatch.setattr(settings, "llm_config", "")


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setattr(plots.settings, "last_stored_state_path", str(tmp_path / "snapshot.json"))
    monkeypatch.setattr(plots, "assess_plot_suitability", lambda geometry: {"status": "compatible"})
    monkeypatch.setattr(recommendations, "assess_plot_suitability", lambda geometry: {"status": "compatible"})
    monkeypatch.setattr(daily, "assess_plot_suitability", lambda geometry: {"status": "compatible"})
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory() as db:
        users = [Farmer(email=f"{i}@test.example", password_hash="unused", role=role)
                 for i, role in enumerate(["farmer", "farmer", "advisor", "advisor"])]
        db.add_all(users)
        db.flush()
        db.add_all([
            Plot(public_id="MA-001", owner_id=users[0].id, advisor_id=users[2].id,
                 geom=geojson_to_text(default_ma001_geojson())),
            Plot(public_id="PRIVATE", owner_id=users[1].id, advisor_id=users[3].id),
        ])
        db.commit()
    def override():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db] = override
    monkeypatch.setattr(daily, "SessionLocal", factory)
    with TestClient(app) as client:
        yield client, users, factory
    app.dependency_overrides.clear()
    engine.dispose()


def headers(user):
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


def test_advisors_only_see_linked_plots(setup):
    client, users, _ = setup
    response = client.get("/api/v1/advisor/plots", headers=headers(users[2]))
    assert response.status_code == 200
    assert [p["public_id"] for p in response.json()] == ["MA-001"]
    assert client.get("/api/v1/advisor/plots", headers=headers(users[0])).status_code == 403


def test_owner_controls_assignment_and_private_routes(setup):
    client, users, _ = setup
    route = "/api/v1/plots/MA-001/advisor"
    assert client.put(route, json={"advisor_id": users[3].id}, headers=headers(users[1])).status_code == 404
    assert client.put(route, json={"advisor_id": users[1].id}, headers=headers(users[0])).status_code == 422
    assert client.put(route, json={"advisor_id": users[3].id}, headers=headers(users[0])).status_code == 200
    assert client.put(route, json={}, headers=headers(users[0])).status_code == 422
    assert client.put(route, json={"advisor_email": "missing@example.com"}, headers=headers(users[0])).status_code == 422
    assert client.put(route, json={"advisor_id": None}, headers=headers(users[0])).json()["advisor_id"] is None
    users[3].email = "advisor@example.com"
    with setup[2]() as db:
        db.get(Farmer, users[3].id).email = users[3].email
        db.commit()
    assert client.put(route, json={"advisor_email": users[3].email}, headers=headers(users[0])).json()["advisor_id"] == users[3].id
    assert client.get("/api/v1/plots", headers=headers(users[0])).json()[0]["advisor_id"] == users[3].id
    assert client.get("/api/v1/advisor/plots", headers=headers(users[2])).json() == []
    assert client.get("/api/v1/plots/PRIVATE", headers=headers(users[0])).status_code == 404
    assert client.get("/api/v1/plots/PRIVATE/recommendations", headers=headers(users[0])).status_code == 404
    assert client.post("/api/v1/plots/PRIVATE/recommendation", headers=headers(users[0])).status_code == 404


def test_daily_endpoint_passes_authenticated_scope(setup, monkeypatch):
    client, users, _ = setup
    run = AsyncMock(return_value={"enqueued": 1, "processed": 1, "remaining": 0})
    monkeypatch.setattr(jobs, "run_once", run)
    assert client.post("/api/v1/jobs/daily").status_code == 401
    assert client.post("/api/v1/jobs/daily", headers=headers(users[0])).status_code == 200
    assert run.call_args.kwargs["user"].id == users[0].id


def test_plot_creation_requires_valid_geometry(setup):
    client, users, _ = setup
    route = "/api/v1/plots"
    for geometry in [None, {"type": "Point", "coordinates": [0, 0]},
                     {"type": "Polygon", "coordinates": [[]]}]:
        assert client.post(route, json={"public_id": "NEW", "geojson": geometry},
                           headers=headers(users[0])).status_code == 422
    assert client.post(route, json={"public_id": "NEW", "geojson": default_ma001_geojson()},
                       headers=headers(users[0])).status_code == 200


def test_scoped_enqueue_and_persistence(setup, monkeypatch):
    _, users, factory = setup
    queued = []
    monkeypatch.setattr(daily, "enqueue_many", lambda ids, queue: queued.extend(ids) or len(ids))
    assert daily.enqueue_all_plots("test", users[2]) == 1
    assert queued == ["MA-001"]
    async def recommendation(**kwargs):
        assert kwargs["geojson"] == default_ma001_geojson()
        return {"engine_version": "test", "status": "needs_check", "texts": {}}
    monkeypatch.setattr(daily, "run_recommendation", recommendation)
    assert asyncio.run(daily.process_one("PRIVATE", user=users[0])) is None
    asyncio.run(daily.process_one("MA-001", user=users[0]))
    with factory() as db:
        assert db.query(Recommendation).count() == 1


def test_queue_continues_after_failure(monkeypatch):
    items = iter(["bad", "good", "deleted", None])
    monkeypatch.setattr(daily, "pop_plot", lambda **kwargs: next(items))
    async def process(public_id, **kwargs):
        if public_id == "bad":
            raise RuntimeError("service unavailable")
        return {} if public_id == "good" else None
    monkeypatch.setattr(daily, "process_one", process)
    assert asyncio.run(daily.drain_queue()) == {"processed": 1, "failed": ["bad"], "skipped": 1}


def test_manual_recommendation_passes_polygon_and_stores_row(setup, monkeypatch):
    client, users, factory = setup
    async def run(**kwargs):
        assert kwargs["geojson"] == default_ma001_geojson()
        return {"engine_version": "test", "status": "needs_check", "texts": {}}
    monkeypatch.setattr(recommendations, "run_recommendation", run)
    response = client.post("/api/v1/plots/MA-001/recommendation", headers=headers(users[0]))
    assert response.status_code == 200
    with factory() as db:
        assert db.query(Recommendation).one().payload["status"] == "needs_check"


def test_manual_recommendation_notifies_every_opted_in_run(setup, monkeypatch):
    client, users, factory = setup
    with factory() as db:
        farmer = db.get(Farmer, users[0].id)
        farmer.notify_opt_in = True
        plot = db.query(Plot).filter_by(public_id="MA-001").one()
        db.add(Recommendation(
            plot_id=plot.id,
            engine_version="test",
            status="needs_check",
            payload={"status": "needs_check"},
        ))
        db.commit()

    texts = {"fr": "Instruction en français", "darija": "Tawsiya bddarija"}
    async def run(**kwargs):
        return {"engine_version": "test", "status": "needs_check", "texts": texts}

    notify = AsyncMock(return_value={
        "channel": "telegram",
        "delivered": True,
        "text": texts["darija"],
    })
    monkeypatch.setattr(recommendations, "run_recommendation", run)
    monkeypatch.setattr(recommendations.notification, "notify_farmer", notify)
    monkeypatch.setattr(recommendations, "save_last_stored_state", lambda state: None)

    response = client.post("/api/v1/plots/MA-001/recommendation", headers=headers(users[0]))

    assert response.status_code == 200
    notify.assert_awaited_once()
    with factory() as db:
        row = db.query(Message).one()
        assert row.body == texts["darija"]
        assert row.status == "delivered"


def test_daily_worker_notifies_every_opted_in_run(setup, monkeypatch):
    _, users, factory = setup
    with factory() as db:
        farmer = db.get(Farmer, users[0].id)
        farmer.notify_opt_in = True
        plot = db.query(Plot).filter_by(public_id="MA-001").one()
        db.add(Recommendation(
            plot_id=plot.id,
            engine_version="test",
            status="needs_check",
            payload={"status": "needs_check"},
        ))
        db.commit()

    texts = {"fr": "Instruction en français", "darija": "Tawsiya bddarija"}
    async def run(**kwargs):
        return {"engine_version": "test", "status": "needs_check", "texts": texts}

    notify = AsyncMock(return_value={
        "channel": "telegram",
        "delivered": True,
        "text": texts["darija"],
    })
    monkeypatch.setattr(daily, "run_recommendation", run)
    monkeypatch.setattr(daily.notification, "notify_farmer", notify)
    monkeypatch.setattr(daily, "save_last_stored_state", lambda state: None)

    asyncio.run(daily.process_one("MA-001"))

    notify.assert_awaited_once()
    with factory() as db:
        row = db.query(Message).one()
        assert row.body == texts["darija"]
        assert row.status == "delivered"


def test_ask_reports_model_source_and_renders_plot_values_locally(setup, monkeypatch):
    monkeypatch.setattr(settings, "gemini_model", "models/gemini-test")
    client, users, factory = setup
    state = {"status": "show_dose", "display_dose": 2.75, "spray_blocked": True}
    with factory() as db:
        plot = db.query(Plot).filter_by(public_id="MA-001").one()
        db.add(Recommendation(plot_id=plot.id, engine_version="test", status="show_dose", payload=state))
        db.commit()
    model = AsyncMock(side_effect=["Can I help with your plot?", "Pour cette parcelle, voici [DOSE]."])
    monkeypatch.setattr(settings, "llm_config", "gemini")
    monkeypatch.setattr("app.services.explain._llm_rephrase", model)
    route = "/api/v1/plots/MA-001/ask"
    for message in ("can u help me ?", "Pourquoi cette dose aujourd'hui ?"):
        response = client.post(route, headers=headers(users[0]), json={"question": message})
        body = response.json()
        result = response.json()["answer"]
        assert result["source"] == "gemini"
        assert body["generation_mode"] == result["generation_mode"] == "llm"
        assert body["sources"] is None and result["sources"] is None
        assert result[result["language"]] == result["answer"]
    assert "dose brute" in result["fr"] and "2.75 mm" in result["fr"]
    assert "2.75" not in str(model.await_args_list)
    assert model.await_args.args[2] == "[DOSE]"
    monkeypatch.setattr(settings, "gemini_model", "models/different-model")
    chat, dose = client.get(route + "/history", headers=headers(users[0])).json()
    assert chat["answer"]["model"] == "gemini-test" and chat["answer"]["evidence"] is None
    assert dose["answer"]["provider"] == "gemini" and dose["answer"]["evidence"] == "stored"
    assert dose["answer"]["model_lookup"] is False


def test_ask_uses_authorized_plot_payload_even_if_snapshot_changes(setup, monkeypatch):
    client, users, factory = setup
    payload = {"plot_id": "MA-001", "status": "needs_check"}
    with factory() as db:
        plot = db.query(Plot).filter(Plot.public_id == "MA-001").one()
        db.add(Recommendation(plot_id=plot.id, engine_version="test", status="needs_check", payload=payload))
        db.commit()
    monkeypatch.setattr(ask, "save_last_stored_state", lambda state: None)
    handler = AsyncMock(wraps=explain.ask_qatra)
    monkeypatch.setattr(explain, "ask_qatra", handler)
    response = client.post("/api/v1/plots/MA-001/ask", json={"question": "Water?"}, headers=headers(users[0]))
    assert response.status_code == 200
    assert response.json()["generation_mode"] == "template"
    assert response.json()["sources"] is None
    assert handler.call_args.kwargs["last_payload"] == payload
    assert client.post("/api/v1/plots/PRIVATE/ask", json={"question": "Water?"}, headers=headers(users[0])).status_code == 404


def test_agent_context_is_scoped_and_clearable(setup):
    client, users, factory = setup
    route = "/api/v1/plots/MA-001/ask"
    owner = headers(users[0])
    with factory() as db:
        plot = db.query(Plot).filter_by(public_id="MA-001").one()
        db.add(Recommendation(plot_id=plot.id, engine_version="test", status="show_dose",
                              payload={"status": "show_dose", "ndvi": 0.44, "ndwi": 0.22}))
        db.commit()
    assert client.post(route, headers=owner, json={"question": "   "}).status_code == 422
    response = client.post(route, headers=owner, json={"question": "Quel est le NDVI ?"}).json()
    assert response["from_recommendation_id"] is not None
    answer = response["answer"]
    assert all("0.44" in answer[key] for key in ("fr", "ar", "en", "darija"))
    assert answer["language"] == "fr" and answer["answer"] == answer["fr"]
    assert answer["provider"] is None and answer["evidence"] == "stored"
    independent = client.post(route, headers=owner, json={"question": "Why?", "use_context": False})
    assert "0.44" not in independent.text
    assert client.post(route + "/clear", headers=headers(users[1])).status_code == 404
    followup = client.post(route, headers=owner, json={"question": "Why?"}).json()["answer"]
    assert "0.44" in followup["answer"] and followup["language"] == "en"
    assert client.post(route + "/clear", headers=owner).status_code == 200
    assert "0.44" not in client.post(route, headers=owner, json={"question": "Why?"}).text


def test_private_ask_history_and_reset(setup):
    client, users, factory = setup
    route = "/api/v1/plots/MA-001/ask"
    owner = headers(users[0])
    with factory() as db:
        db.add(Plot(public_id="SECOND", owner_id=users[0].id))
        db.commit()

    def ask(question, path=route, context=True):
        response = client.post(path, headers=owner, json={"question": question, "use_context": context})
        return response.json()["answer"]["answer"]

    ask("My name is Zakaria")
    ask("NDVI?")
    assert "NDVI?" in ask("What was my last question?")
    assert "Zakaria" in ask("Quel est mon nom ?")
    assert "NDVI?" in ask("Mes questions précédentes")
    assert "Zakaria" not in ask("What is my name?", context=False)
    assert "Zakaria" not in ask("What is my name?", "/api/v1/plots/SECOND/ask")
    assert client.get(route + "/history", headers=headers(users[1])).status_code == 404
    history = client.get(route + "/history", headers=owner).json()
    assert len(history) == 5 and history[1]["question"] == "NDVI?"
    assert "Zakaria" in history[3]["answer"]["fr"]
    assert client.post(route + "/clear", headers=owner).status_code == 200
    assert client.get(route + "/history", headers=owner).json() == []
    assert "Zakaria" not in ask("What is my name?")
    assert "NDVI?" not in ask("What did I ask earlier?")


def test_ask_performance_privacy_feedback_and_reset(setup, monkeypatch):
    client, users, factory = setup
    route = "/api/v1/plots/MA-001/ask"
    owner, other = headers(users[0]), headers(users[1])
    with factory() as db:
        db.add(Plot(public_id="SECOND", owner_id=users[0].id))
        db.commit()
    monkeypatch.setattr(settings, "llm_config", "gemini")
    monkeypatch.setattr(settings, "api_key_gemini", "")
    first = client.post(route, headers=owner, json={"question": "My name is Secret"}).json()
    client.post(route, headers=owner, json={"question": "Hi"})
    report = route + "/performance"
    vote = route + f"/feedback/{first['metric_id']}"
    assert client.get(report, headers=other).status_code == 404
    assert client.get(report + "?days=0", headers=owner).status_code == 422
    for path, user in [(vote, other), (vote.replace("MA-001", "SECOND"), owner)]:
        assert client.put(path, headers=user, json={"helpful": True}).status_code == 404
    for value in [True, None, False]:
        assert client.put(vote, headers=owner, json={"helpful": value}).status_code == 200
        assert client.get(route + "/history", headers=owner).json()[0]["helpful"] is value
    assert client.post(route + "/clear", headers=owner).status_code == 200
    response = client.get(report, headers=owner)
    assert "Secret" not in response.text and "question" not in response.text
    failed, local = response.json()["samples"]
    assert failed["source"] == "fallback" and failed["reason"] == "configuration"
    assert local["helpful"] is False and local["latency_ms"] >= 0 and local["attempts"] == 0


def test_cli_reads_multilingual_api_response(setup):
    from agent_ai_ask import ask_qatra_async

    client, users, _ = setup
    token = headers(users[0])["Authorization"].split(" ", 1)[1]

    class Adapter:
        async def post(self, url, **kwargs):
            return client.post(url, **kwargs)

    result = asyncio.run(ask_qatra_async("http://testserver", token, "MA-001", "Bonjour", None, Adapter()))
    assert result.language == "fr" and result.answer.startswith("Bonjour")
    assert result.raw_response["answer"]["fr"] == result.answer


def test_owner_can_patch_plot_without_rewriting_history(setup):
    client, users, factory = setup
    with factory() as db:
        plot = db.query(Plot).filter_by(public_id="MA-001").one()
        db.add(Recommendation(plot_id=plot.id, engine_version="test", status="needs_check", payload={"stage": "fruit_growth"}))
        db.commit()
    route = "/api/v1/plots/MA-001"
    response = client.patch(route, headers=headers(users[0]), json={"stage": "flowering", "area_ha": 2.5, "last_irrigation_on": "2026-12-14"})
    assert response.status_code == 200
    assert response.json()["stage"] == "flowering"
    assert response.json()["last_irrigation_on"] == "2026-12-14"
    assert response.json()["geojson"] == default_ma001_geojson()
    assert client.get(route, headers=headers(users[0])).json()["area_ha"] == 2.5
    assert client.patch(route, headers=headers(users[0]), json={"last_irrigation_on": None}).json()["last_irrigation_on"] is None
    with factory() as db:
        assert db.query(Recommendation).one().payload == {"stage": "fruit_growth"}


def test_patch_plot_authorization_and_validation(setup):
    client, users, _ = setup
    route = "/api/v1/plots/MA-001"
    assert client.patch(route, json={"area_ha": 2}).status_code == 401
    for user in users[1:]:
        assert client.patch(route, headers=headers(user), json={"area_ha": 2}).status_code == 404
    for body in [{}, {"area_ha": 0}, {"stage": None}, {"crop": "   "}, {"owner_id": 2},
                 {"geojson": {}}, {"geojson": None}, {"coordinates": []},
                 {"geojson": {"type": "Point", "coordinates": [0, 0]}},
                 {"geojson": default_ma001_geojson(), "coordinates": []}]:
        assert client.patch(route, headers=headers(users[0]), json=body).status_code == 422
    assert client.get(route, headers=headers(users[0])).json()["area_ha"] == 0.0


def test_patch_geometry_is_persisted_and_used_by_analysis(setup, monkeypatch):
    client, users, _ = setup
    geometry = default_ma001_geojson()
    for coordinate in geometry["geometry"]["coordinates"][0]:
        coordinate[0] += 0.01
    response = client.patch("/api/v1/plots/MA-001", headers=headers(users[0]), json={"geojson": geometry})
    assert response.status_code == 200
    run = AsyncMock(return_value={"status": "no_data", "available_acquisitions": []})
    monkeypatch.setattr(plots.satellite_service, "build_satellite_analysis_report", run)
    body = {"start_date": "2026-11-01", "end_date": "2026-12-01"}
    response = client.post("/api/v1/plots/MA-001/satellite-analysis", headers=headers(users[0]), json=body)
    assert response.status_code == 200
    assert run.call_args.kwargs["geojson"] == geometry
    assert response.json()["plot_id"] == "MA-001"


def test_recalculation_uses_edited_parcel_profile(setup, monkeypatch):
    client, users, _ = setup
    response = client.patch("/api/v1/plots/MA-001", headers=headers(users[0]),
                            json={"stage": "flowering", "irrigation_method": "surface", "area_ha": 2.5})
    assert response.status_code == 200
    run = AsyncMock(return_value={"engine_version": "test", "status": "needs_check", "texts": {}})
    monkeypatch.setattr(recommendations, "run_recommendation", run)
    monkeypatch.setattr(recommendations, "save_last_stored_state", lambda payload: None)
    response = client.post("/api/v1/plots/MA-001/recommendation", headers=headers(users[0]))
    assert response.status_code == 200
    assert run.call_args.kwargs["stage"] == "flowering"
    assert run.call_args.kwargs["irrigation_method"] == "surface"
    assert run.call_args.kwargs["area_ha"] == 2.5


def test_satellite_analysis_scopes_access_before_provider_work(setup, monkeypatch):
    client, users, _ = setup
    run = AsyncMock(return_value={"status": "complete", "temporal_comparison": {"ndvi_change": 0.02}})
    monkeypatch.setattr(plots.satellite_service, "build_satellite_analysis_report", run)
    route = "/api/v1/plots/MA-001/satellite-analysis"
    body = {"start_date": "2026-11-01", "end_date": "2026-12-01"}
    assert client.post(route, json=body).status_code == 401
    for user in [users[1], users[3]]:
        assert client.post(route, json=body, headers=headers(user)).status_code == 404
    run.assert_not_called()
    for user in [users[0], users[2]]:
        response = client.post(route, json=body, headers=headers(user))
        assert response.status_code == 200
        assert response.json()["temporal_comparison"]["ndvi_change"] == 0.02


def test_satellite_analysis_rejects_invalid_windows_and_missing_geometry(setup, monkeypatch):
    client, users, _ = setup
    run = AsyncMock()
    monkeypatch.setattr(plots.satellite_service, "build_satellite_analysis_report", run)
    body = {"start_date": "2026-11-01", "end_date": "2026-12-01"}
    for changes in [{"end_date": "2026-10-01"}, {"start_date": "2024-01-01"},
                    {"max_acquisitions": 101}, {"max_acquisitions": 0},
                    {"earlier_scene_id": "one"}, {"earlier_scene_id": "one", "later_scene_id": "one"},
                    {"unsupported_field": True}]:
        response = client.post("/api/v1/plots/MA-001/satellite-analysis", headers=headers(users[0]), json={**body, **changes})
        assert response.status_code == 422
    assert client.post("/api/v1/plots/PRIVATE/satellite-analysis", headers=headers(users[1]), json=body).status_code == 422
    run.assert_not_called()


@pytest.mark.parametrize("status", ["unavailable", "no_data", "partial"])
def test_satellite_analysis_preserves_missing_data_states(setup, monkeypatch, status):
    client, users, _ = setup
    report = {"status": status, "available_acquisitions": [], "temporal_comparison": None,
              "missing_data_reasons": ["satellite_api_unavailable"]}
    monkeypatch.setattr(plots.satellite_service, "build_satellite_analysis_report", AsyncMock(return_value=report))
    response = client.post("/api/v1/plots/MA-001/satellite-analysis", headers=headers(users[0]),
                           json={"start_date": "2026-11-01", "end_date": "2026-12-01"})
    assert response.status_code == 200
    assert response.json() == {**report, "plot_id": "MA-001"}


def test_ask_reads_only_the_latest_saved_plot_analysis(setup, monkeypatch):
    client, users, factory = setup
    run = AsyncMock(side_effect=[
        {"status": "complete", "temporal_comparison": {"ndvi_change": 0.23, "ndmi_change": -0.04}},
        {"status": "no_data", "missing_data_reasons": ["no_valid_sentinel2_acquisitions"]},
    ])
    monkeypatch.setattr(plots.satellite_service, "build_satellite_analysis_report", run)
    route = "/api/v1/plots/MA-001"
    window = {"start_date": "2026-11-01", "end_date": "2026-12-01"}
    body = {"question": "NDVI?", "language": "darija"}

    # The plot can have satellite results before its first recommendation.
    assert client.post(route + "/satellite-analysis", headers=headers(users[2]), json=window).status_code == 200
    response = client.post(route + "/ask", headers=headers(users[0]), json=body).json()
    assert response["from_recommendation_id"] is None
    assert response["answer"]["language"] == "darija"
    assert "0.23" in response["answer"]["answer"]
    assert "-0.04" in response["answer"]["answer"]

    with factory() as db:
        plot = db.query(Plot).filter_by(public_id="MA-001").one()
        db.add(Recommendation(plot_id=plot.id, engine_version="test", status="needs_check",
                              payload={"plot_id": "MA-001", "status": "needs_check"}))
        db.commit()
    response = client.post(route + "/ask", headers=headers(users[0]), json=body).json()
    assert response["from_recommendation_id"] is not None
    assert "0.23" in response["answer"]["en"]
    other = client.post("/api/v1/plots/PRIVATE/ask", headers=headers(users[1]), json=body).json()
    assert "0.23" not in other["answer"]["en"]
    assert run.await_count == 1

    assert client.post(route + "/satellite-analysis", headers=headers(users[0]), json=window).status_code == 200
    offline = asyncio.run(explain.ask_qatra("NDVI?"))
    assert "0.23" not in offline["en"] and "No usable optical image" in offline["en"]
    result = client.post(route + "/ask", headers=headers(users[0]), json=body).json()["answer"]
    assert "0.23" not in result["en"] and "No usable optical image" in result["en"]
    assert run.await_count == 2
    with factory() as db:
        assert "satellite_analysis" not in db.query(Recommendation).one().payload


def test_new_geometry_invalidates_saved_comparison(setup, monkeypatch):
    client, users, factory = setup
    route = "/api/v1/plots/MA-001"
    report = {"status": "complete", "temporal_comparison": {"ndvi_change": 0.34}}
    monkeypatch.setattr(plots.satellite_service, "build_satellite_analysis_report", AsyncMock(return_value=report))
    response = client.post(route + "/satellite-analysis", headers=headers(users[0]),
                           json={"start_date": "2026-11-01", "end_date": "2026-12-01"})
    assert response.status_code == 200
    geometry = default_ma001_geojson()
    for point in geometry["geometry"]["coordinates"][0]:
        point[0] += 0.01
    assert client.patch(route, headers=headers(users[0]), json={"geojson": geometry}).status_code == 200
    with factory() as db:
        saved = db.query(Plot).filter_by(public_id="MA-001").one().satellite_analysis
        assert saved["analysis_id"] == response.json()["analysis_id"]
        assert saved["geometry_staleness"] == "stale"
    result = client.post(route + "/ask", headers=headers(users[0]), json={"question": "NDVI?"}).json()
    assert "0.34" not in result["answer"]["en"]


def test_incompatible_plot_can_be_saved_but_agricultural_analysis_is_blocked(setup, monkeypatch):
    client, users, _ = setup
    incompatible = {"status": "incompatible", "reason": "predominantly_built_up"}
    monkeypatch.setattr(plots, "assess_plot_suitability", lambda _geometry: incompatible)
    geometry = default_ma001_geojson()
    created = client.post("/api/v1/plots", headers=headers(users[0]), json={
        "public_id": "URBAN-DEMO", "geojson": geometry,
    })
    assert created.status_code == 200
    result = client.post("/api/v1/plots/URBAN-DEMO/satellite-analysis", headers=headers(users[0]), json={
        "start_date": "2026-11-01", "end_date": "2026-12-01",
        "confirm_uncertain_suitability": True,
    })
    assert result.status_code == 422
    assert result.json()["detail"]["code"] == "plot_not_agricultural"


def test_ma001_urban_demo_is_rejected_for_agricultural_analysis(setup, monkeypatch):
    client, users, _ = setup
    monkeypatch.setattr(plots, "assess_plot_suitability", lambda _geometry: {
        "status": "incompatible", "reason": "predominantly_built_up",
    })
    response = client.post("/api/v1/plots/MA-001/satellite-analysis", headers=headers(users[0]), json={
        "start_date": "2026-11-01", "end_date": "2026-12-01",
        "confirm_uncertain_suitability": True,
    })
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "plot_not_agricultural"


@pytest.mark.parametrize("index_type", ["ndvi", "ndmi", "ndvi_delta", "ndmi_delta"])
def test_analysis_layers_are_scoped_and_resolve_exact_artifacts(setup, monkeypatch, tmp_path, index_type):
    from app.services.satellite_service import _overlay_filename, _geometry_digest, validate_polygon
    client, users, factory = setup
    geometry = validate_polygon(default_ma001_geojson())
    monkeypatch.setattr(plots.settings, "satellite_overlay_dir", str(tmp_path))
    scene = "earlier__later" if index_type.endswith("delta") else "later"
    filename = _overlay_filename("2026-11-01", index_type=index_type, plot_id="MA-001", scene_id=scene, geometry_digest=_geometry_digest(geometry))
    image = tmp_path / (filename + ".png")
    image.write_bytes(b"\x89PNG\r\n\x1a\n")
    with factory() as db:
        plot = db.query(Plot).filter_by(public_id="MA-001").one()
        plot.satellite_analysis = {"analysis_id": "test-run", "overlays": {index_type: {"scene_id": scene, "observed_at": "2026-11-01"}}}
        db.commit()
    route = f"/api/v1/plots/MA-001/satellite-overlays/{index_type}?analysis_id=test-run"
    assert client.get(route).status_code == 401
    for user in [users[1], users[3]]:
        assert client.get(route, headers=headers(user)).status_code == 404
    for user in [users[0], users[2]]:
        response = client.get(route, headers=headers(user))
        assert response.status_code == 200
        assert response.content == image.read_bytes()
        assert response.headers["cache-control"] == "no-store"
    assert client.get(route.replace("test-run", "old-run"), headers=headers(users[0])).status_code == 409
    image.unlink()
    assert client.get(route, headers=headers(users[0])).status_code == 404


def test_analysis_flags_forward_plot_and_publish_layers_without_local_paths(setup, monkeypatch, tmp_path):
    client, users, factory = setup
    run = AsyncMock(return_value={
        "status": "complete", "missing_data_reasons": [],
        "available_acquisitions": [{"scene_id": "later", "observed_at": "2026-11-01"}],
        "temporal_comparison": {"earlier_scene_id": "earlier", "later_scene_id": "later"},
        "spatial_difference": {"earlier_scene_id": "earlier", "later_scene_id": "later", "later_observed_at": "2026-11-01",
            "overlay_paths": {"ndvi_delta": str(tmp_path / "delta.png")},
            "metadata": {"overlay_metadata": {"ndvi_delta": {"path": str(tmp_path / "delta.png")}}}},
    })
    generate = AsyncMock(return_value={"ndvi": str(tmp_path / "ndvi.png"), "ndmi": str(tmp_path / "ndmi.png")})
    monkeypatch.setattr(plots.satellite_service, "build_satellite_analysis_report", run)
    monkeypatch.setattr(plots.satellite_service, "generate_scene_overlays", generate)
    response = client.post("/api/v1/plots/MA-001/satellite-analysis", headers=headers(users[0]), json={
        "start_date": "2026-09-01", "end_date": "2026-11-11", "include_spatial_difference": True, "generate_overlays": True,
    })
    assert response.status_code == 200
    body = response.json()
    assert run.call_args.kwargs["plot_id"] == "MA-001"
    assert run.call_args.kwargs["include_spatial_difference"] is True
    assert generate.call_args.kwargs["scene_id"] == "later"
    assert set(body["overlays"]) == {"ndvi", "ndmi", "ndvi_delta"}
    assert str(tmp_path) not in response.text
    assert "overlay_paths" not in body["spatial_difference"]
    with factory() as db:
        saved = db.query(Plot).filter_by(public_id="MA-001").one().satellite_analysis
        assert saved["analysis_id"] == body["analysis_id"]
        assert saved["overlays"] == body["overlays"]


def test_ask_qwen_authorized_evidence_only(setup, monkeypatch):
    import json

    client, users, factory = setup
    monkeypatch.setattr(settings, "llm_config", "local")
    monkeypatch.setattr(settings, "ollama_model", "qwen3:8b")
    with factory() as db:
        for public_id, amount in (("MA-001", 2.75), ("PRIVATE", 91.23)):
            plot = db.query(Plot).filter_by(public_id=public_id).one()
            plot.satellite_analysis = {"status": "partial", "valid_pixel_pct": 95,
                                       "temporal_comparison": {"ndvi_change": 0.14,
                                           "earlier_observed_at": "2026-11-01",
                                           "later_observed_at": "2026-11-10"}}
            row = Recommendation(plot_id=plot.id, engine_version="test", status="show_dose",
                                 payload={"status": "show_dose", "display_dose": amount, "internal": "hidden"})
            db.add(row)
            db.flush()
            if public_id == "MA-001":
                authorized_id = row.id
        db.commit()

    async def provider(client, name, url, headers, body):
        message = body["messages"][1]["content"]
        assert "hidden" not in message and "91.23" not in message
        data = json.loads(message)
        assert data["profile"]["recommendation_id"] == authorized_id
        assert data["profile"]["crop"] == "citrus" and data["profile"]["created_at"]
        assert "2.75 mm" in data["result"] and "2026-11-10" in data["satellite"]
        assert data["valid_pixel_pct"] == 95
        note = data["notes"][0]
        draft = {"answer": note["answers"][1], "source_ids": [note["id"]]}
        return {"message": {"content": json.dumps(draft)}}

    mock = AsyncMock(side_effect=provider)
    monkeypatch.setattr("app.services.ask.qwen._request_draft", mock)
    route = "/api/v1/plots/MA-001/ask"
    query = {"language": "fr", "question": "Irrigation et pluie utile ?"}
    assert client.post(route, headers=headers(users[1]), json=query).status_code == 404
    body = client.post(route, headers=headers(users[0]), json=query).json()
    assert body["generation_mode"] == "llm" and body["from_recommendation_id"] == authorized_id
    assert body["sources"][0]["id"] == "fao/02_water_balance.md#effective-rain"
    assert "2.75 mm" in body["answer"]["answer"]
    assert "91.23" not in str(body)
    assert client.get(route + "/history", headers=headers(users[0])).json()[0]["answer"]["sources"] == body["sources"]
    mock.assert_awaited_once()
