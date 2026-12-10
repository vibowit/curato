import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import InvalidStateException
from app.integrations.llm.base import LLMProvider
from app.integrations.llm.gemini import GeminiLLMClient
from app.models.base import Base
from app.models.history import WatchHistory
from app.models.media import MediaItem
from app.models.recommendation import Recommendation, RecommendationRun
from app.models.taste import TasteProfile
from app.schemas.recommendation import CandidateItem, RecommendationRunCreateRequest
from app.schemas.taste import TasteProfileContent, WeightedFeature
from app.services.discovery import DiscoveryService
from app.services.recommendations import (
    AntiRecommendationFilter,
    DiversificationService,
    RecommendationService,
    RuleBasedRanker,
)


class MockLLM(LLMProvider):
    def __init__(self, response: Optional[Dict[str, Any]] = None):
        self._response = response or {
            "evaluations": [
                {
                    "candidate_index": 0,
                    "match_score": 92.5,
                    "confidence": 0.88,
                    "positive_factors": ["Świetny klimat neo-noir", "Znakomite aktorstwo"],
                    "risks": [],
                    "reason": "Film idealnie wpisuje się w preferencje mrocznych kryminałów.",
                },
                {
                    "candidate_index": 1,
                    "match_score": 88.0,
                    "confidence": 0.82,
                    "positive_factors": ["Głęboka analiza psychologiczna"],
                    "risks": ["Wolne tempo"],
                    "reason": "Znakomity dramat psychologiczny w reżyserii ulubionego twórcy.",
                },
                {
                    "candidate_index": 2,
                    "match_score": 95.0,
                    "confidence": 0.90,
                    "positive_factors": ["Psychologia kryminalna", "Znakomity reżyser"],
                    "risks": [],
                    "reason": "Wzorcowy serial kryminalny skupiony na profilowaniu.",
                },
            ]
        }

    @property
    def provider_name(self) -> str:
        return "mock_gemini"

    @property
    def model_name(self) -> str:
        return "gemini-2.5-flash-mock"

    async def generate_structured(
        self, prompt: str, system_instruction: Optional[str] = None
    ) -> Dict[str, Any]:
        return self._response


@pytest.fixture
def test_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    session = session_factory()
    yield session
    session.close()


@pytest.fixture
def sample_profile_content() -> TasteProfileContent:
    return TasteProfileContent(
        summary="Miłośnik kina neo-noir, thrillerów i dramatów psychologicznych.",
        genres=[
            WeightedFeature(name="Crime", weight=0.9, confidence=0.85),
            WeightedFeature(name="Drama", weight=0.85, confidence=0.8),
            WeightedFeature(name="Thriller", weight=0.8, confidence=0.8),
        ],
        themes=[
            WeightedFeature(name="Moral ambiguity and corruption", weight=0.85, confidence=0.8),
        ],
        directors_or_creators=["Denis Villeneuve", "David Fincher"],
        anti_preferences=["Superbohaterowie", "Animacje dla dzieci"],
        temporary_interests=[],
        metadata={"model": "test"},
    )


def test_anti_recommendation_filter_exclusions(test_db: Session):
    # Setup database with watched, plantowatch, rejected, and recent
    # 1. Watched item
    m1 = MediaItem(media_type="movie", title="Sicario", year=2015, tmdb_id=273481)
    test_db.add(m1)
    test_db.flush()
    w1 = WatchHistory(media_item_id=m1.id, status="completed", user_rating=9.0)
    test_db.add(w1)

    # 2. Plan to watch item
    m2 = MediaItem(media_type="movie", title="Dune: Part Two", year=2024, tmdb_id=693134)
    test_db.add(m2)
    test_db.flush()
    w2 = WatchHistory(media_item_id=m2.id, status="plantowatch")
    test_db.add(w2)

    # 3. Rejected recommendation
    m3 = MediaItem(media_type="movie", title="Bad Movie", year=2020, tmdb_id=999999)
    test_db.add(m3)
    test_db.flush()
    run = RecommendationRun(status="completed")
    test_db.add(run)
    test_db.flush()
    rec3 = Recommendation(
        run_id=run.id,
        media_item_id=m3.id,
        match_score=50.0,
        confidence=0.5,
        reason="Test",
        status="rejected",
    )
    test_db.add(rec3)

    # 4. Recently recommended item (status pending, created 2 days ago)
    m4 = MediaItem(media_type="movie", title="Recent Rec", year=2023, tmdb_id=888888)
    test_db.add(m4)
    test_db.flush()
    rec4 = Recommendation(
        run_id=run.id,
        media_item_id=m4.id,
        match_score=85.0,
        confidence=0.8,
        reason="Test",
        status="pending",
        created_at=datetime.now(timezone.utc) - timedelta(days=2),
    )
    test_db.add(rec4)
    test_db.commit()

    # Load filter
    anti_filter = AntiRecommendationFilter.load_from_db(test_db, exclude_animation=True)

    # Candidates
    cand_watched = CandidateItem(
        tmdb_id=273481, media_type="movie", title="Sicario", year=2015, source_strategy="test"
    )
    cand_plantowatch = CandidateItem(
        tmdb_id=693134,
        media_type="movie",
        title="Dune: Part Two",
        year=2024,
        source_strategy="test",
    )
    cand_rejected = CandidateItem(
        tmdb_id=999999, media_type="movie", title="Bad Movie", year=2020, source_strategy="test"
    )
    cand_recent = CandidateItem(
        tmdb_id=888888, media_type="movie", title="Recent Rec", year=2023, source_strategy="test"
    )
    cand_animation = CandidateItem(
        tmdb_id=500000,
        media_type="movie",
        title="Anime Film",
        year=2022,
        genre_ids=[16],
        genres=["Animation"],
        source_strategy="test",
    )
    cand_valid = CandidateItem(
        tmdb_id=111111,
        media_type="movie",
        title="Prisoners",
        year=2013,
        genres=["Crime", "Drama"],
        source_strategy="test",
    )

    filtered = anti_filter.filter(
        [
            cand_watched,
            cand_plantowatch,
            cand_rejected,
            cand_recent,
            cand_animation,
            cand_valid,
        ]
    )

    assert len(filtered) == 1
    assert filtered[0].title == "Prisoners"


def test_rule_based_ranker(sample_profile_content: TasteProfileContent):
    c1 = CandidateItem(
        tmdb_id=1,
        media_type="movie",
        title="Generic Comedy",
        vote_average=6.0,
        popularity=10.0,
        genres=["Comedy"],
        overview="A silly comedy about friends.",
        source_strategy="exploration",
    )
    c2 = CandidateItem(
        tmdb_id=2,
        media_type="movie",
        title="Zodiac",
        vote_average=7.9,
        popularity=45.0,
        genres=["Crime", "Drama", "Mystery"],
        director_or_creator="David Fincher",
        overview=(
            "Detectives investigate a series of mysterious killings full of "
            "moral ambiguity and corruption."
        ),
        source_strategy="similar_to_favorites",
    )

    ranker = RuleBasedRanker()
    s1 = ranker.score_candidate(c1, sample_profile_content)
    s2 = ranker.score_candidate(c2, sample_profile_content)

    assert s2 > s1
    top_m, top_s = ranker.select_top_candidates([c1, c2], sample_profile_content, movie_limit=1)
    assert len(top_m) == 1
    assert top_m[0].title == "Zodiac"


def test_diversification_service():
    from app.schemas.recommendation import LLMRecommendationEvaluation

    items = []
    # 3 movies by Denis Villeneuve
    for i in range(3):
        cand = CandidateItem(
            tmdb_id=100 + i,
            media_type="movie",
            title=f"Villeneuve Film {i}",
            director_or_creator="Denis Villeneuve",
            source_strategy="test",
        )
        ev = LLMRecommendationEvaluation(
            candidate_index=i,
            match_score=95.0 - i,
            confidence=0.9,
            reason="Good",
        )
        items.append((cand, ev))

    # 1 movie by David Fincher
    cand_fincher = CandidateItem(
        tmdb_id=200,
        media_type="movie",
        title="Fincher Film",
        director_or_creator="David Fincher",
        source_strategy="test",
    )
    ev_fincher = LLMRecommendationEvaluation(
        candidate_index=3,
        match_score=90.0,
        confidence=0.85,
        reason="Good",
    )
    items.append((cand_fincher, ev_fincher))

    # Diversify with limit 3, max 2 per director
    diversified = DiversificationService.diversify(items, limit=3, max_per_director=2)
    assert len(diversified) == 3

    directors = [cand.director_or_creator for cand, _ in diversified]
    assert directors.count("Denis Villeneuve") == 2
    assert directors.count("David Fincher") == 1


@pytest.mark.asyncio
async def test_recommendation_service_full_run(
    test_db: Session, sample_profile_content: TasteProfileContent
):
    # Add active taste profile
    profile = TasteProfile(
        version="v1.0-gemini",
        active=True,
        profile_json=sample_profile_content.model_dump_json(),
    )
    test_db.add(profile)
    test_db.commit()

    # Mock discovery returning 2 movies and 1 show
    class MockDiscovery(DiscoveryService):
        def __init__(self):
            super().__init__(tmdb_client=None)

        async def discover_candidates(self, db, profile, exclude_genres=None, **kwargs):
            return [
                CandidateItem(
                    tmdb_id=101,
                    media_type="movie",
                    title="Prisoners",
                    year=2013,
                    genres=["Crime", "Drama"],
                    director_or_creator="Denis Villeneuve",
                    vote_average=8.1,
                    overview="A dark thriller about kidnapped children.",
                    source_strategy="similar_to_favorites",
                ),
                CandidateItem(
                    tmdb_id=102,
                    media_type="movie",
                    title="Se7en",
                    year=1995,
                    genres=["Crime", "Mystery"],
                    director_or_creator="David Fincher",
                    vote_average=8.3,
                    overview="Two detectives hunt a serial killer.",
                    source_strategy="director",
                ),
                CandidateItem(
                    tmdb_id=201,
                    media_type="show",
                    title="Mindhunter",
                    year=2017,
                    genres=["Crime", "Drama"],
                    director_or_creator="David Fincher",
                    vote_average=8.6,
                    overview="FBI agents delve into the psychology of murder.",
                    source_strategy="director",
                ),
            ]

    service = RecommendationService(
        discovery_service=MockDiscovery(),
        llm_provider=MockLLM(),
    )

    req = RecommendationRunCreateRequest(movie_limit=2, show_limit=1)
    run = await service.create_recommendation_run(test_db, req)

    assert run.status == "completed"
    assert run.profile_version == "v1.0-gemini"
    assert len(run.recommendations) == 3

    # Check persistence in database
    db_items = test_db.query(MediaItem).all()
    assert len(db_items) == 3
    titles = [item.title for item in db_items]
    assert "Prisoners" in titles
    assert "Mindhunter" in titles

    # Convert to read schema
    schema = service.to_read_schema(run)
    assert schema.status == "completed"
    assert len(schema.recommendations) == 3
    assert schema.recommendations[0].match_score > 0
    assert schema.recommendations[0].reason != ""


@pytest.mark.asyncio
async def test_recommendation_service_no_profile_fails(test_db: Session):
    service = RecommendationService(llm_provider=MockLLM())
    with pytest.raises(InvalidStateException) as exc_info:
        await service.create_recommendation_run(test_db)
    assert exc_info.value.error_code == "INVALID_STATE"


@pytest.mark.asyncio
async def test_recommendation_trailer_hydration_and_get_or_fetch(
    test_db: Session, sample_profile_content
):
    import json
    from unittest.mock import AsyncMock, MagicMock

    profile = TasteProfile(
        version="v1.0-gemini",
        active=True,
        profile_json=sample_profile_content.model_dump_json(),
    )
    test_db.add(profile)
    test_db.commit()

    mock_tmdb = MagicMock()
    mock_tmdb.get_movie_videos = AsyncMock(
        return_value={
            "results": [
                {
                    "site": "YouTube",
                    "key": "test_trailer_key_101",
                    "type": "Trailer",
                    "official": True,
                }
            ]
        }
    )
    mock_tmdb.get_show_videos = AsyncMock(
        return_value={
            "results": [
                {
                    "site": "YouTube",
                    "key": "test_trailer_key_201",
                    "type": "Trailer",
                    "official": True,
                }
            ]
        }
    )
    mock_tmdb.extract_best_trailer.side_effect = lambda res: {
        "trailer_key": res["results"][0]["key"],
        "trailer_url": f"https://www.youtube.com/watch?v={res['results'][0]['key']}",
        "name": "Trailer",
        "site": "YouTube",
    } if res.get("results") else None

    class MockDiscovery(DiscoveryService):
        def __init__(self):
            super().__init__(tmdb_client=mock_tmdb)

        async def discover_candidates(self, db, profile, exclude_genres=None, **kwargs):
            return [
                CandidateItem(
                    tmdb_id=101,
                    media_type="movie",
                    title="Prisoners",
                    year=2013,
                    genres=["Crime", "Drama"],
                    director_or_creator="Denis Villeneuve",
                    vote_average=8.1,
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
                    source_strategy="director",
                ),
            ]

    service = RecommendationService(
        discovery_service=MockDiscovery(),
        llm_provider=MockLLM(),
    )

    req = RecommendationRunCreateRequest(movie_limit=1, show_limit=1)
    run = await service.create_recommendation_run(test_db, req)

    # Verify run succeeded
    assert run.status == "completed"
    schema = service.to_read_schema(run)
    assert len(schema.recommendations) == 2

    rec1 = schema.recommendations[0]
    assert rec1.trailer_key is not None
    assert "https://www.youtube.com/watch?v=" in rec1.trailer_url

    # Check database media_item metadata_json
    media_item = test_db.query(MediaItem).filter(MediaItem.tmdb_id == 101).one()
    meta = json.loads(media_item.metadata_json)
    assert meta["trailer_key"] == "test_trailer_key_101"

    # Test get_or_fetch_trailer
    trailer_res = await service.get_or_fetch_trailer(test_db, rec1.id)
    assert trailer_res.recommendation_id == rec1.id
    assert trailer_res.trailer_key == rec1.trailer_key
    assert trailer_res.trailer_url == rec1.trailer_url


@pytest.mark.asyncio
async def test_create_recommendation_run_with_english_language(test_db: Session):
    taste_profile = TasteProfile(
        version="v1.0-mock",
        profile_json=json.dumps(
            {
                "summary": "Fan of mystery and psychological thrillers.",
                "genres": [{"name": "Mystery", "weight": 0.9, "confidence": 0.85}],
                "themes": [{"name": "Puzzle", "weight": 0.8, "confidence": 0.8}],
                "directors_or_creators": ["David Fincher"],
                "anti_preferences": [],
                "temporary_interests": [],
            }
        ),
        active=True,
    )
    test_db.add(taste_profile)
    test_db.commit()

    class MockDiscovery(DiscoveryService):
        def __init__(self):
            pass

        async def discover_candidates(self, *args, **kwargs):
            return [
                CandidateItem(
                    tmdb_id=201,
                    media_type="movie",
                    title="Se7en",
                    year=1995,
                    genres=["Mystery", "Thriller"],
                    director_or_creator="David Fincher",
                    vote_average=8.3,
                    source_strategy="director",
                ),
            ]

    service = RecommendationService(
        discovery_service=MockDiscovery(),
        llm_provider=MockLLM(),
    )

    req = RecommendationRunCreateRequest(movie_limit=1, show_limit=1, language="en")
    run = await service.create_recommendation_run(test_db, req)
    assert run.status == "completed"
    assert "Successfully generated" in run.summary
    assert "v1.0-mock" in run.summary


def test_rule_based_ranker_wildcard_pool_separation(sample_profile_content: TasteProfileContent):
    ranker = RuleBasedRanker()

    # 3 profile movies
    profile_movies = [
        CandidateItem(
            tmdb_id=i,
            media_type="movie",
            title=f"Profile Movie {i}",
            vote_average=7.5,
            popularity=20.0,
            genres=["Crime", "Drama"],
            source_strategy="profile_genres",
            is_wildcard=False,
        )
        for i in range(1, 4)
    ]
    # 2 wildcard movies
    wildcard_movies = [
        CandidateItem(
            tmdb_id=100 + i,
            media_type="movie",
            title=f"Wildcard Movie {i}",
            vote_average=8.2,
            popularity=15.0,
            genres=["Western"],
            source_strategy="exploration",
            is_wildcard=True,
        )
        for i in range(1, 3)
    ]

    selected_movies, selected_shows = ranker.select_top_candidates(
        candidates=profile_movies + wildcard_movies,
        profile=sample_profile_content,
        movie_limit=2,
        wildcard_movie_limit=1,
    )
    # 2 profile + 1 wildcard = 3 movies
    assert len(selected_movies) == 3
    wildcards = [m for m in selected_movies if m.is_wildcard]
    profiles = [m for m in selected_movies if not m.is_wildcard]
    assert len(wildcards) == 1
    assert len(profiles) == 2


def test_diversification_guarantees_wildcard_slot():
    from app.schemas.recommendation import LLMRecommendationEvaluation

    items = []
    # 10 profile movies
    for i in range(10):
        cand = CandidateItem(
            tmdb_id=i,
            media_type="movie",
            title=f"Movie {i}",
            vote_average=7.5,
            source_strategy="profile_genres",
            is_wildcard=False,
        )
        ev = LLMRecommendationEvaluation(
            candidate_index=i,
            match_score=95.0 - i,
            confidence=0.9,
            reason="Good fit",
        )
        items.append((cand, ev))

    # 2 wildcard movies
    for i in range(2):
        cand = CandidateItem(
            tmdb_id=100 + i,
            media_type="movie",
            title=f"Wildcard {i}",
            vote_average=8.5,
            source_strategy="exploration",
            is_wildcard=True,
        )
        ev = LLMRecommendationEvaluation(
            candidate_index=10 + i,
            match_score=80.0 - i,  # lower score than profile items
            confidence=0.85,
            reason="Horizon broadener",
        )
        items.append((cand, ev))

    # Diversify for 10 movies with include_wildcards=True
    diversified = DiversificationService.diversify(
        items, limit=10, max_per_director=2, include_wildcards=True
    )
    assert len(diversified) == 10
    wildcards = [c for c, _ in diversified if c.is_wildcard]
    profiles = [c for c, _ in diversified if not c.is_wildcard]
    assert len(wildcards) == 1
    assert len(profiles) == 9
    assert wildcards[0].title == "Wildcard 0"


@pytest.mark.asyncio
async def test_create_recommendation_run_persists_is_wildcard(test_db: Session):
    taste_profile = TasteProfile(
        version="v2.0-wildcard-test",
        profile_json=json.dumps(
            {
                "summary": "Lover of crime and thrillers.",
                "genres": [{"name": "Crime", "weight": 0.9, "confidence": 0.9}],
                "themes": [],
                "directors_or_creators": [],
                "anti_preferences": [],
                "temporary_interests": [],
            }
        ),
        active=True,
    )
    test_db.add(taste_profile)
    test_db.commit()

    class MockDiscoveryWithWildcard(DiscoveryService):
        def __init__(self):
            pass

        async def discover_candidates(self, *args, **kwargs):
            return [
                CandidateItem(
                    tmdb_id=10,
                    media_type="movie",
                    title="Profile Movie 1",
                    genres=["Crime"],
                    vote_average=8.0,
                    source_strategy="profile_genres",
                    is_wildcard=False,
                ),
                CandidateItem(
                    tmdb_id=20,
                    media_type="movie",
                    title="Wildcard Movie",
                    genres=["Comedy"],
                    vote_average=8.5,
                    source_strategy="exploration",
                    is_wildcard=True,
                ),
                CandidateItem(
                    tmdb_id=30,
                    media_type="show",
                    title="Profile Show 1",
                    genres=["Crime"],
                    vote_average=8.2,
                    source_strategy="profile_genres",
                    is_wildcard=False,
                ),
                CandidateItem(
                    tmdb_id=40,
                    media_type="show",
                    title="Wildcard Show",
                    genres=["Documentary"],
                    vote_average=8.6,
                    source_strategy="exploration",
                    is_wildcard=True,
                ),
            ]

    service = RecommendationService(
        discovery_service=MockDiscoveryWithWildcard(),
        llm_provider=MockLLM(),
    )

    req = RecommendationRunCreateRequest(movie_limit=2, show_limit=2, include_wildcards=True)
    run = await service.create_recommendation_run(test_db, req)
    assert run.status == "completed"

    schema = service.to_read_schema(run)
    assert len(schema.recommendations) == 4

    movies = [r for r in schema.recommendations if r.media_item.media_type == "movie"]
    shows = [r for r in schema.recommendations if r.media_item.media_type == "show"]

    assert len([m for m in movies if m.is_wildcard]) == 1
    assert len([m for m in movies if not m.is_wildcard]) == 1
    assert len([s for s in shows if s.is_wildcard]) == 1
    assert len([s for s in shows if not s.is_wildcard]) == 1


@pytest.mark.asyncio
async def test_semantic_scorer_batches_candidates_with_mock_transport(
    sample_profile_content: TasteProfileContent,
):
    from app.services.recommendations import SemanticScorer

    candidates = [
        CandidateItem(
            tmdb_id=1000 + i,
            media_type="movie",
            title=f"Movie {i}",
            genres=["Crime"],
            vote_average=7.5,
            source_strategy="profile_genres",
        )
        for i in range(25)
    ]

    batch_sizes_seen = []

    def mock_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        prompt_text = body["contents"][0]["parts"][0]["text"]
        # Count how many candidates were included in this batch prompt
        count = prompt_text.count('"media_type": "movie"')
        batch_sizes_seen.append(count)
        evals = [
            {
                "candidate_index": idx,
                "match_score": 80.0 + idx,
                "confidence": 0.9,
                "positive_factors": ["Good fit"],
                "risks": [],
                "reason": f"Batch reason {idx}",
            }
            for idx in range(count)
        ]
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps({"evaluations": evals})}]}}
                ]
            },
        )

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(mock_handler))
    gemini = GeminiLLMClient(api_key="fake_key", client=mock_client)
    scorer = SemanticScorer(llm_provider=gemini, batch_size=10)

    evals_map, used_fallback = await scorer.evaluate_candidates_with_status(
        candidates=candidates,
        profile=sample_profile_content,
        language="en",
    )

    assert batch_sizes_seen == [10, 10, 5]
    assert used_fallback is False
    assert len(evals_map) == 25
    assert all(evals_map[i].candidate_index == i for i in range(25))


@pytest.mark.asyncio
async def test_semantic_scorer_partial_error_and_fail_fast_with_mock_transport(
    sample_profile_content: TasteProfileContent,
    monkeypatch,
):
    from app.services.recommendations import SemanticScorer

    monkeypatch.setattr(GeminiLLMClient, "_cached_working_model", None)

    async def no_sleep(_):
        return None

    monkeypatch.setattr("app.integrations.llm.gemini.asyncio.sleep", no_sleep)

    candidates = [
        CandidateItem(
            tmdb_id=2000 + i,
            media_type="movie",
            title=f"Movie {i}",
            genres=["Drama"],
            vote_average=8.0,
            source_strategy="profile_genres",
        )
        for i in range(15)
    ]

    # Case 1: Batch 1 returns schema-invalid payload, Batch 2 succeeds
    call_num = 0

    def partial_error_handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_num
        call_num += 1
        if call_num == 1:
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": '{"evaluations": "bad"}'}]}}]},
            )
        evals = [
            {
                "candidate_index": idx,
                "match_score": 88.0,
                "confidence": 0.9,
                "positive_factors": ["Strong match"],
                "risks": [],
                "reason": "LLM batch 2",
            }
            for idx in range(5)
        ]
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps({"evaluations": evals})}]}}
                ]
            },
        )

    scorer1 = SemanticScorer(
        llm_provider=GeminiLLMClient(
            api_key="fake_key",
            client=httpx.AsyncClient(transport=httpx.MockTransport(partial_error_handler)),
        ),
        batch_size=10,
    )
    res1, fallback1 = await scorer1.evaluate_candidates_with_status(
        candidates, sample_profile_content, language="en"
    )
    assert fallback1 is True
    assert call_num == 2
    assert len(res1) == 15
    assert res1[10].reason == "LLM batch 2"

    # Case 2: Batch 1 hits upstream 503 across all models -> fail-fast skips Batch 2
    upstream_calls = 0

    def upstream_503_handler(request: httpx.Request) -> httpx.Response:
        nonlocal upstream_calls
        upstream_calls += 1
        return httpx.Response(503, json={"error": {"message": "Unavailable"}})

    scorer2 = SemanticScorer(
        llm_provider=GeminiLLMClient(
            api_key="fake_key",
            client=httpx.AsyncClient(transport=httpx.MockTransport(upstream_503_handler)),
        ),
        batch_size=10,
    )
    res2, fallback2 = await scorer2.evaluate_candidates_with_status(
        candidates, sample_profile_content, language="pl"
    )
    assert fallback2 is True
    assert len(res2) == 15
    # Only Batch 1 attempted Gemini models; Batch 2 was skipped via fail-fast
    assert upstream_calls == len(GeminiLLMClient.DEFAULT_MODELS) * 2


@pytest.mark.asyncio
async def test_create_recommendation_run_sets_is_fallback_on_llm_failure(
    test_db: Session,
    monkeypatch,
):
    monkeypatch.setattr(GeminiLLMClient, "_cached_working_model", None)

    async def no_sleep(_):
        return None

    monkeypatch.setattr("app.integrations.llm.gemini.asyncio.sleep", no_sleep)

    taste_profile = TasteProfile(
        version="v1_fallback",
        profile_json=json.dumps(
            {
                "summary": "Crime fan",
                "genres": [{"name": "Crime", "weight": 0.9, "confidence": 0.9}],
                "themes": [],
                "directors_or_creators": [],
                "anti_preferences": [],
                "temporary_interests": [],
            }
        ),
        active=True,
    )
    test_db.add(taste_profile)
    test_db.commit()

    class MockDisc(DiscoveryService):
        def __init__(self):
            pass

        async def discover_candidates(self, *args, **kwargs):
            return [
                CandidateItem(
                    tmdb_id=111,
                    media_type="movie",
                    title="Fallback Movie",
                    genres=["Crime"],
                    vote_average=8.1,
                    source_strategy="profile_genres",
                ),
                CandidateItem(
                    tmdb_id=222,
                    media_type="show",
                    title="Fallback Show",
                    genres=["Crime"],
                    vote_average=8.4,
                    source_strategy="profile_genres",
                ),
            ]

    mock_client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(503, json={"error": {"message": "Down"}})
        )
    )
    service = RecommendationService(
        discovery_service=MockDisc(),
        llm_provider=GeminiLLMClient(api_key="fake_key", client=mock_client),
    )

    run = await service.create_recommendation_run(
        test_db, RecommendationRunCreateRequest(movie_limit=1, show_limit=1)
    )
    assert run.status == "completed"
    assert run.is_fallback is True
    assert run.progress_step == 3
    assert run.progress_total == 3

    schema = service.to_read_schema(run)
    assert schema.is_fallback is True
    assert len(schema.recommendations) == 2


@pytest.mark.asyncio
async def test_init_and_execute_recommendation_run_short_sessions(tmp_path):
    db_path = tmp_path / "bg_run.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)

    with session_factory() as db:
        db.add(
            TasteProfile(
                version="v1_bg",
                profile_json=json.dumps(
                    {
                        "summary": "Crime fan",
                        "genres": [{"name": "Crime", "weight": 0.9, "confidence": 0.9}],
                        "themes": [],
                        "directors_or_creators": [],
                        "anti_preferences": [],
                        "temporary_interests": [],
                    }
                ),
                active=True,
            )
        )
        db.commit()

    class MockDisc(DiscoveryService):
        def __init__(self):
            pass

        async def get_favorites_from_db(self, db: Session, limit: int = 10):
            return []

        async def discover_candidates(self, *args, **kwargs):
            return [
                CandidateItem(
                    tmdb_id=333,
                    media_type="movie",
                    title="BG Movie",
                    genres=["Crime"],
                    vote_average=8.2,
                    source_strategy="profile_genres",
                ),
                CandidateItem(
                    tmdb_id=444,
                    media_type="show",
                    title="BG Show",
                    genres=["Crime"],
                    vote_average=8.5,
                    source_strategy="profile_genres",
                ),
            ]

    service = RecommendationService(
        discovery_service=MockDisc(),
        llm_provider=MockLLM(),
    )
    req = RecommendationRunCreateRequest(movie_limit=1, show_limit=1)

    with session_factory() as db:
        pending_run = service.init_recommendation_run(db, req)
        assert pending_run.status == "pending"
        assert pending_run.progress_step == 0
        run_id = pending_run.id

    completed_run = await service.execute_recommendation_run(
        run_id=run_id,
        request=req,
        session_factory=session_factory,
    )
    assert completed_run.status == "completed"
    assert completed_run.is_fallback is False
    assert completed_run.progress_step == 3
    assert completed_run.progress_total == 3


@pytest.mark.asyncio
async def test_execute_recommendation_run_detaches_orm_favorites_safely(tmp_path):
    """Regression test: ORM MediaItem favorites must stay readable after short session closes."""
    from app.models.history import WatchHistory
    from app.models.media import MediaItem

    db_path = tmp_path / "bg_favs.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)

    with session_factory() as db:
        db.add(
            TasteProfile(
                version="v1_favs",
                profile_json=json.dumps(
                    {
                        "summary": "Crime fan",
                        "genres": [{"name": "Crime", "weight": 0.9, "confidence": 0.9}],
                        "themes": [],
                        "directors_or_creators": [],
                        "anti_preferences": [],
                        "temporary_interests": [],
                    }
                ),
                active=True,
            )
        )
        fav_movie = MediaItem(
            media_type="movie",
            title="Heat",
            tmdb_id=949,
            year=1995,
        )
        db.add(fav_movie)
        db.flush()
        db.add(
            WatchHistory(
                media_item_id=fav_movie.id,
                status="completed",
                user_rating=9.0,
            )
        )
        db.commit()

    observed_favorites = []

    class RealFavsDiscovery(DiscoveryService):
        def __init__(self):
            pass

        async def discover_candidates(self, *args, favorites=None, **kwargs):
            for fav in favorites or []:
                observed_favorites.append((fav.tmdb_id, fav.media_type, fav.title))
            return [
                CandidateItem(
                    tmdb_id=333,
                    media_type="movie",
                    title="BG Movie",
                    genres=["Crime"],
                    vote_average=8.2,
                    source_strategy="profile_genres",
                ),
                CandidateItem(
                    tmdb_id=444,
                    media_type="show",
                    title="BG Show",
                    genres=["Crime"],
                    vote_average=8.5,
                    source_strategy="profile_genres",
                ),
            ]

    service = RecommendationService(
        discovery_service=RealFavsDiscovery(),
        llm_provider=MockLLM(),
    )
    req = RecommendationRunCreateRequest(movie_limit=1, show_limit=1)

    with session_factory() as db:
        pending_run = service.init_recommendation_run(db, req)
        run_id = pending_run.id

    completed_run = await service.execute_recommendation_run(
        run_id=run_id,
        request=req,
        session_factory=session_factory,
    )
    assert completed_run.status == "completed"
    assert observed_favorites == [(949, "movie", "Heat")]



def test_diversify_enforces_min_score_thresholds():
    from app.schemas.recommendation import LLMRecommendationEvaluation

    items = [
        (
            CandidateItem(
                tmdb_id=1,
                media_type="movie",
                title="Strong Match",
                source_strategy="profile_genres",
            ),
            LLMRecommendationEvaluation(
                candidate_index=0, match_score=82.0, confidence=0.9, reason="Great fit"
            ),
        ),
        (
            CandidateItem(
                tmdb_id=2,
                media_type="movie",
                title="Weak Filler",
                source_strategy="profile_genres",
            ),
            LLMRecommendationEvaluation(
                candidate_index=1, match_score=35.0, confidence=0.7, reason="Weak fit"
            ),
        ),
        (
            CandidateItem(
                tmdb_id=3,
                media_type="movie",
                title="Weak Wildcard",
                source_strategy="exploration",
                is_wildcard=True,
            ),
            LLMRecommendationEvaluation(
                candidate_index=2, match_score=42.0, confidence=0.7, reason="Weak wildcard"
            ),
        ),
    ]

    selected = DiversificationService.diversify(
        items,
        limit=5,
        include_wildcards=True,
        min_profile_score=55.0,
        min_wildcard_score=50.0,
    )
    assert len(selected) == 1
    assert selected[0][0].title == "Strong Match"


def test_anti_recommendation_filter_pending_vs_accepted_window(test_db: Session):
    from datetime import datetime, timedelta, timezone

    from app.models.recommendation import Recommendation, RecommendationRun

    now = datetime.now(timezone.utc)
    run = RecommendationRun(
        profile_version="v1.0",
        model_provider="gemini",
        model_name="gemini-3.1-flash-lite",
        status="completed",
    )
    test_db.add(run)
    test_db.flush()

    m_old_pending = MediaItem(simkl_id=9001, tmdb_id=9001, media_type="movie", title="Old Pending")
    m_recent_pending = MediaItem(
        simkl_id=9002, tmdb_id=9002, media_type="movie", title="Recent Pending"
    )
    m_old_accepted = MediaItem(
        simkl_id=9003, tmdb_id=9003, media_type="movie", title="Old Accepted"
    )
    test_db.add_all([m_old_pending, m_recent_pending, m_old_accepted])
    test_db.flush()

    test_db.add_all(
        [
            Recommendation(
                run_id=run.id,
                media_item_id=m_old_pending.id,
                match_score=80.0,
                confidence=0.8,
                reason="Test",
                status="pending",
                created_at=now - timedelta(days=15),
            ),
            Recommendation(
                run_id=run.id,
                media_item_id=m_recent_pending.id,
                match_score=80.0,
                confidence=0.8,
                reason="Test",
                status="pending",
                created_at=now - timedelta(days=5),
            ),
            Recommendation(
                run_id=run.id,
                media_item_id=m_old_accepted.id,
                match_score=85.0,
                confidence=0.9,
                reason="Test",
                status="accepted",
                created_at=now - timedelta(days=15),
            ),
        ]
    )
    test_db.commit()

    anti_filter = AntiRecommendationFilter.load_from_db(
        test_db, recent_days=28, pending_days=10
    )
    # 15-day-old pending should be allowed again; 5-day-old pending & 15-day-old accepted excluded
    assert 9001 not in anti_filter.excluded_tmdb_ids
    assert 9002 in anti_filter.excluded_tmdb_ids
    assert 9003 in anti_filter.excluded_tmdb_ids


@pytest.mark.asyncio
async def test_semantic_scorer_does_not_fail_fast_on_parse_error(
    sample_profile_content: TasteProfileContent,
):
    from app.core.errors import UpstreamErrorException
    from app.services.recommendations import SemanticScorer

    class ParseOnceLLM:
        provider_name = "gemini"
        model_name = "gemini-3.5-flash-lite"

        def __init__(self) -> None:
            self.calls = 0

        async def generate_structured(self, prompt: str, system_instruction: str | None = None):
            self.calls += 1
            if self.calls == 1:
                raise UpstreamErrorException(
                    message="LLM returned response that could not be parsed as JSON object",
                    details={"provider": "gemini", "parse_error": True},
                )
            return {
                "evaluations": [
                    {
                        "candidate_index": 0,
                        "match_score": 88.0,
                        "confidence": 0.9,
                        "positive_factors": ["Strong match"],
                        "risks": [],
                        "reason": "Recovered on batch 2",
                    }
                ]
            }

    candidates = [
        CandidateItem(
            tmdb_id=1, media_type="movie", title="Batch 1 Movie", source_strategy="profile_genres"
        ),
        CandidateItem(
            tmdb_id=2, media_type="movie", title="Batch 2 Movie", source_strategy="profile_genres"
        ),
    ]
    llm = ParseOnceLLM()
    scorer = SemanticScorer(llm_provider=llm, batch_size=1)

    evals, used_fallback = await scorer.evaluate_candidates_with_status(
        candidates=candidates,
        profile=sample_profile_content,
        language="pl",
    )
    assert llm.calls == 2
    assert used_fallback is True
    assert evals[1].match_score == 88.0
    assert evals[1].reason == "Recovered on batch 2"


def test_anti_recommendation_filter_year_and_media_type():
    """Verifies AntiRecommendationFilter enforces ad-hoc media_type and year_min/year_max."""
    from app.services.recommendations import AntiRecommendationFilter

    flt = AntiRecommendationFilter(
        known_tmdb_ids=set(),
        known_titles_years=set(),
        rejected_tmdb_ids=set(),
        rejected_titles=set(),
        recent_recommended_tmdb_ids=set(),
        media_type="movie",
        year_min=2010,
        year_max=2020,
    )

    c_ok = CandidateItem(
        tmdb_id=1, media_type="movie", title="Valid", year=2015, source_strategy="profile_genres"
    )
    c_show = CandidateItem(
        tmdb_id=2, media_type="show", title="Show", year=2015, source_strategy="profile_genres"
    )
    c_old = CandidateItem(
        tmdb_id=3, media_type="movie", title="Old", year=1999, source_strategy="profile_genres"
    )
    c_new = CandidateItem(
        tmdb_id=4, media_type="movie", title="New", year=2024, source_strategy="profile_genres"
    )
    c_noyear = CandidateItem(
        tmdb_id=5, media_type="movie", title="No Year", year=None, source_strategy="profile_genres"
    )

    filtered = flt.filter([c_ok, c_show, c_old, c_new, c_noyear])
    assert [c.tmdb_id for c in filtered] == [1]


def test_semantic_scorer_prompt_includes_tonight_mode_context(
    sample_profile_content: TasteProfileContent,
):
    """Verifies SemanticScorer._create_prompt includes Tonight Mode mood & constraints."""
    from app.services.recommendations import SemanticScorer

    scorer = SemanticScorer(llm_provider=MockLLM())
    candidates = [
        CandidateItem(
            tmdb_id=10,
            media_type="movie",
            title="Game Night",
            year=2018,
            genres=["Comedy", "Crime"],
            source_strategy="ad_hoc_mood",
        )
    ]
    prompt, _ = scorer._create_prompt(
        candidates=candidates,
        profile=sample_profile_content,
        language="pl",
        mood_prompt="lekka komedia kryminalna",
        max_runtime_minutes=120,
        year_min=2010,
        year_max=2024,
    )
    assert "Tonight Mode" in prompt
    assert "lekka komedia kryminalna" in prompt
    assert '"max_runtime_minutes": 120' in prompt
    assert '"min": 2010' in prompt


@pytest.mark.asyncio
async def test_execute_recommendation_run_tonight_mode_movie_only(test_db):
    """Verifies Tonight Mode run with media_type='movie' skips shows and stores parameters."""
    from sqlalchemy.orm import sessionmaker

    from app.models.taste import TasteProfile
    from app.services.recommendations import RecommendationService

    taste_profile = TasteProfile(
        version="v2.1-tonight",
        profile_json=json.dumps(
            {
                "summary": "Lover of thrillers and sci-fi.",
                "genres": [{"name": "Thriller", "weight": 0.9, "confidence": 0.9}],
                "themes": [],
                "directors_or_creators": [],
                "anti_preferences": [],
                "temporary_interests": [],
            }
        ),
        active=True,
    )
    test_db.add(taste_profile)
    test_db.commit()

    class MockTonightDiscovery(DiscoveryService):
        def __init__(self):
            pass

        async def get_favorites_from_db(self, *args, **kwargs):
            return []

        async def discover_candidates(self, *args, **kwargs):
            return [
                CandidateItem(
                    tmdb_id=501,
                    media_type="movie",
                    title="Funny Movie 2019",
                    year=2019,
                    genres=["Comedy"],
                    vote_average=7.8,
                    source_strategy="ad_hoc_mood",
                ),
                CandidateItem(
                    tmdb_id=502,
                    media_type="show",
                    title="Should Be Excluded Show",
                    year=2019,
                    genres=["Comedy"],
                    vote_average=8.5,
                    source_strategy="profile_genres",
                ),
            ]

    session_factory = sessionmaker(bind=test_db.get_bind(), expire_on_commit=False)
    service = RecommendationService(
        discovery_service=MockTonightDiscovery(),
        llm_provider=MockLLM(),
    )
    req = RecommendationRunCreateRequest(
        movie_limit=1,
        show_limit=2,
        include_wildcards=False,
        media_type="movie",
        mood_prompt="lekka komedia",
        max_runtime_minutes=120,
        year_min=2015,
        year_max=2023,
        language="pl",
    )
    pending = service.init_recommendation_run(test_db, req)
    completed = await service.execute_recommendation_run(
        run_id=pending.id, request=req, session_factory=session_factory
    )

    assert completed.status == "completed"
    assert "Na dziś wieczór" in (completed.summary or "")
    with session_factory() as db:
        reloaded = service.get_run(db, completed.id)
        schema = service.to_read_schema(reloaded)
        assert len(schema.recommendations) == 1
        assert schema.recommendations[0].media_item.media_type == "movie"
        assert schema.parameters["mood_prompt"] == "lekka komedia"
        assert schema.parameters["media_type"] == "movie"
        assert schema.parameters["max_runtime_minutes"] == 120
