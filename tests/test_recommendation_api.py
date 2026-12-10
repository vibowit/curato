from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.models.taste import TasteProfile
from app.schemas.recommendation import CandidateItem
from app.schemas.taste import TasteProfileContent, WeightedFeature


def seed_active_profile(db: Session):
    content = TasteProfileContent(
        summary="Miłośnik kina neo-noir, thrillerów i dramatów psychologicznych.",
        genres=[
            WeightedFeature(name="Crime", weight=0.9, confidence=0.85),
            WeightedFeature(name="Drama", weight=0.85, confidence=0.8),
        ],
        themes=[
            WeightedFeature(name="Moral ambiguity", weight=0.85, confidence=0.8),
        ],
        directors_or_creators=["Denis Villeneuve", "David Fincher"],
        anti_preferences=["Superbohaterowie", "Animacje dla dzieci"],
        temporary_interests=[],
        metadata={"model": "test"},
    )
    profile = TasteProfile(
        version="v1.0-gemini",
        active=True,
        profile_json=content.model_dump_json(),
    )
    db.add(profile)
    db.commit()


def test_create_run_no_active_profile(app_client: TestClient):
    response = app_client.post(
        "/api/recommendation-runs",
        json={"movie_limit": 10, "show_limit": 5, "mode": "weekly"},
    )
    assert response.status_code == 400
    data = response.json()
    assert data["error_code"] == "INVALID_STATE"


def test_create_and_get_recommendation_run(app_client: TestClient, db_session: Session):
    seed_active_profile(db_session)

    mock_candidates = [
        CandidateItem(
            tmdb_id=101,
            media_type="movie",
            title="Prisoners",
            year=2013,
            genres=["Crime", "Drama"],
            director_or_creator="Denis Villeneuve",
            vote_average=8.1,
            overview="A dark thriller.",
            source_strategy="similar_to_favorites",
        ),
        CandidateItem(
            tmdb_id=201,
            media_type="show",
            title="Mindhunter",
            year=2017,
            genres=["Crime", "Drama"],
            director_or_creator="David Fincher",
            vote_average=8.6,
            overview="FBI agents profile serial killers.",
            source_strategy="director",
        ),
    ]

    mock_llm_output = {
        "evaluations": [
            {
                "candidate_index": 0,
                "match_score": 93.0,
                "confidence": 0.9,
                "positive_factors": ["Gęsta atmosfera neo-noir", "Znakomite aktorstwo"],
                "risks": [],
                "reason": "Znakomicie wpisuje się w preferencje mrocznych dramatów proceduralnych.",
            },
            {
                "candidate_index": 1,
                "match_score": 95.0,
                "confidence": 0.92,
                "positive_factors": ["Psychologia kryminalna", "Reżyseria Fincher"],
                "risks": [],
                "reason": "Wzorcowy serial psychologiczno-kryminalny.",
            },
        ]
    }

    test_session_factory = sessionmaker(
        autocommit=False, autoflush=False, bind=db_session.get_bind()
    )

    with (
        patch(
            "app.api.v1.recommendations.SessionLocal",
            new=test_session_factory,
        ),
        patch(
            "app.services.discovery.DiscoveryService.discover_candidates",
            new=AsyncMock(return_value=mock_candidates),
        ),
        patch(
            "app.integrations.llm.gemini.GeminiLLMClient.generate_structured",
            new=AsyncMock(return_value=mock_llm_output),
        ),
    ):
        res = app_client.post(
            "/api/recommendation-runs",
            json={"movie_limit": 1, "show_limit": 1, "mode": "weekly"},
        )
        assert res.status_code == 202
        data = res.json()
        assert data["status"] == "pending"
        assert data["profile_version"] == "v1.0-gemini"
        assert data["progress_step"] == 0
        assert data["progress_total"] == 3
        assert data["is_fallback"] is False

        run_id = data["id"]

        # Test GET /api/recommendation-runs/{run_id} (polling after background task)
        get_res = app_client.get(f"/api/recommendation-runs/{run_id}")
        assert get_res.status_code == 200
        get_data = get_res.json()
        assert get_data["id"] == run_id
        assert get_data["status"] == "completed"
        assert get_data["progress_step"] == 3
        assert get_data["progress_total"] == 3
        assert get_data["is_fallback"] is False
        assert len(get_data["recommendations"]) == 2

        rec1 = get_data["recommendations"][0]
        assert rec1["status"] == "pending"
        assert rec1["match_score"] > 90.0
        assert "is_wildcard" in rec1
        assert rec1["media_item"]["title"] in ["Prisoners", "Mindhunter"]

        # Test GET /api/recommendation-runs list
        list_res = app_client.get("/api/recommendation-runs")
        assert list_res.status_code == 200
        list_data = list_res.json()
        assert len(list_data) == 1
        assert list_data[0]["id"] == run_id
        assert list_data[0]["is_fallback"] is False
        assert list_data[0]["recommendations_count"] == 2


def test_create_recommendation_run_fallback_mode(app_client: TestClient, db_session: Session):
    seed_active_profile(db_session)

    mock_candidates = [
        CandidateItem(
            tmdb_id=301,
            media_type="movie",
            title="Se7en",
            year=1995,
            genres=["Crime", "Drama"],
            director_or_creator="David Fincher",
            vote_average=8.4,
            overview="Two detectives hunt a serial killer.",
            source_strategy="director",
        ),
        CandidateItem(
            tmdb_id=401,
            media_type="show",
            title="True Detective",
            year=2014,
            genres=["Crime", "Drama"],
            director_or_creator="Nic Pizzolatto",
            vote_average=8.9,
            overview="Anthology crime drama.",
            source_strategy="profile_genres",
        ),
    ]

    test_session_factory = sessionmaker(
        autocommit=False, autoflush=False, bind=db_session.get_bind()
    )

    with (
        patch(
            "app.api.v1.recommendations.SessionLocal",
            new=test_session_factory,
        ),
        patch(
            "app.services.discovery.DiscoveryService.discover_candidates",
            new=AsyncMock(return_value=mock_candidates),
        ),
        patch(
            "app.integrations.llm.gemini.GeminiLLMClient.generate_structured",
            new=AsyncMock(side_effect=RuntimeError("503 Service Unavailable")),
        ),
    ):
        res = app_client.post(
            "/api/recommendation-runs",
            json={"movie_limit": 1, "show_limit": 1, "mode": "ondemand"},
        )
        assert res.status_code == 202
        run_id = res.json()["id"]

        get_res = app_client.get(f"/api/recommendation-runs/{run_id}")
        assert get_res.status_code == 200
        get_data = get_res.json()
        assert get_data["status"] == "completed"
        assert get_data["is_fallback"] is True
        assert len(get_data["recommendations"]) == 2

        list_res = app_client.get("/api/recommendation-runs")
        assert list_res.status_code == 200
        assert list_res.json()[0]["is_fallback"] is True


def test_recommendation_run_polling_progress_fields(app_client: TestClient, db_session: Session):
    from app.models.recommendation import RecommendationRun

    run = RecommendationRun(
        status="running",
        progress_step=2,
        progress_total=3,
        progress_message="2/3 Analiza AI...",
        is_fallback=False,
    )
    db_session.add(run)
    db_session.commit()

    res = app_client.get(f"/api/recommendation-runs/{run.id}")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "running"
    assert data["progress_step"] == 2
    assert data["progress_total"] == 3
    assert data["progress_message"] == "2/3 Analiza AI..."
    assert data["is_fallback"] is False


def test_get_recommendation_run_not_found(app_client: TestClient):
    res = app_client.get("/api/recommendation-runs/99999")
    assert res.status_code == 404
    assert res.json()["error_code"] == "NOT_FOUND"


def test_get_recommendation_trailer_endpoint(app_client: TestClient, db_session: Session):
    import json

    from app.models.media import MediaItem
    from app.models.recommendation import Recommendation, RecommendationRun

    run = RecommendationRun(status="completed")
    db_session.add(run)
    db_session.flush()

    media = MediaItem(
        media_type="movie",
        title="Dune",
        year=2021,
        tmdb_id=438631,
        metadata_json=json.dumps(
            {
                "trailer_key": "n9xhJrPXop4",
                "trailer_url": "https://www.youtube.com/watch?v=n9xhJrPXop4",
            }
        ),
    )
    db_session.add(media)
    db_session.flush()

    rec = Recommendation(
        run_id=run.id,
        media_item_id=media.id,
        match_score=90.0,
        confidence=0.85,
        reason="Epic sci-fi",
        status="pending",
    )
    db_session.add(rec)
    db_session.commit()

    # 1. Test existing trailer in metadata
    res = app_client.get(f"/api/recommendations/{rec.id}/trailer")
    assert res.status_code == 200
    data = res.json()
    assert data["recommendation_id"] == rec.id
    assert data["title"] == "Dune"
    assert data["trailer_key"] == "n9xhJrPXop4"
    assert data["trailer_url"] == "https://www.youtube.com/watch?v=n9xhJrPXop4"
    assert "youtube.com/results" in data["fallback_search_url"]

    # 2. Test 404 for non-existent recommendation
    res_404 = app_client.get("/api/recommendations/999999/trailer")
    assert res_404.status_code == 404


def test_create_recommendation_run_tonight_mode_and_validation(app_client, db_session):
    """Verifies Tonight Mode fields in POST /api/recommendation-runs and year range validation."""
    import json
    from unittest.mock import AsyncMock, patch

    from app.models.taste import TasteProfile

    profile = TasteProfile(
        version="v-api-tonight",
        profile_json=json.dumps(
            {
                "summary": "Sci-Fi fan",
                "genres": [{"name": "Sci-Fi", "weight": 0.9, "confidence": 0.9}],
                "themes": [],
                "directors_or_creators": [],
                "anti_preferences": [],
                "temporary_interests": [],
            }
        ),
        active=True,
    )
    db_session.add(profile)
    db_session.commit()

    # 1. Invalid year range -> 422
    res_invalid = app_client.post(
        "/api/recommendation-runs",
        json={"year_min": 2022, "year_max": 2010},
    )
    assert res_invalid.status_code == 422

    # 2. Valid Tonight Mode payload -> 202 with parameters echoed
    with patch(
        "app.api.v1.recommendations._run_recommendation_pipeline",
        new_callable=AsyncMock,
    ):
        res_ok = app_client.post(
            "/api/recommendation-runs",
            json={
                "movie_limit": 5,
                "show_limit": 3,
                "mood_prompt": "lekka komedia",
                "max_runtime_minutes": 120,
                "year_min": 2015,
                "year_max": 2024,
                "media_type": "movie",
            },
        )
    assert res_ok.status_code == 202
    data = res_ok.json()
    assert data["parameters"]["mood_prompt"] == "lekka komedia"
    assert data["parameters"]["max_runtime_minutes"] == 120
    assert data["parameters"]["year_min"] == 2015
    assert data["parameters"]["year_max"] == 2024
    assert data["parameters"]["media_type"] == "movie"
