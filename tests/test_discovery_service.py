import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.integrations.tmdb import TMDBClient
from app.models.base import Base
from app.models.history import WatchHistory
from app.models.media import MediaItem
from app.schemas.taste import TasteProfileContent, WeightedFeature
from app.services.discovery import DiscoveryService


@pytest.fixture
def test_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    session = session_factory()
    yield session
    session.close()


@pytest.mark.asyncio
async def test_get_favorites_from_db_balanced(test_db: Session):
    # Add 6 movies and 3 shows with high ratings
    for i in range(1, 7):
        m = MediaItem(media_type="movie", title=f"Top Movie {i}", year=2020 + i, tmdb_id=100 + i)
        test_db.add(m)
        test_db.flush()
        w = WatchHistory(media_item_id=m.id, status="completed", user_rating=10.0)
        test_db.add(w)

    for i in range(1, 4):
        s = MediaItem(media_type="show", title=f"Top Show {i}", year=2015 + i, tmdb_id=200 + i)
        test_db.add(s)
        test_db.flush()
        w = WatchHistory(media_item_id=s.id, status="completed", user_rating=9.5)
        test_db.add(w)

    test_db.commit()

    service = DiscoveryService()
    # Requesting limit=6 should balance 3 movies and 3 shows (not 6 movies)
    favs = await service.get_favorites_from_db(test_db, limit=6)
    assert len(favs) == 6
    movies = [f for f in favs if f.media_type == "movie"]
    shows = [f for f in favs if f.media_type == "show"]
    assert len(movies) == 3
    assert len(shows) == 3

    # Test backfill: when shows are fewer than allocated
    # Request limit=10 targets 5 movies and 5 shows, but only 3 shows exist -> backfills
    favs_backfilled = await service.get_favorites_from_db(test_db, limit=10)
    assert len(favs_backfilled) == 9
    assert len([f for f in favs_backfilled if f.media_type == "show"]) == 3
    assert len([f for f in favs_backfilled if f.media_type == "movie"]) == 6


@pytest.mark.asyncio
async def test_discover_candidates_creator_movies_and_shows(test_db: Session):
    # Setup mock TMDB handler that handles search/person, discover/movie, and person/{id}/tv_credits
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/search/person" in path:
            return httpx.Response(200, json={"results": [{"id": 7467, "name": "David Fincher"}]})
        elif "/discover/movie" in path:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 550,
                            "title": "Fight Club",
                            "release_date": "1999-10-15",
                            "overview": "An insomniac office worker...",
                            "genre_ids": [18, 53],
                            "vote_average": 8.4,
                            "vote_count": 25000,
                            "popularity": 70.0,
                        }
                    ]
                },
            )
        elif "/person/7467/tv_credits" in path:
            return httpx.Response(
                200,
                json={
                    "id": 7467,
                    "crew": [
                        {
                            "id": 82856,
                            "name": "Mindhunter",
                            "first_air_date": "2017-10-13",
                            "overview": "FBI agents interview serial killers...",
                            "genre_ids": [18, 80],
                            "job": "Executive Producer",
                            "department": "Production",
                            "vote_average": 8.1,
                            "vote_count": 2100,
                            "popularity": 55.0,
                        }
                    ],
                },
            )
        elif "/discover/tv" in path:
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, json={"results": []})

    transport = httpx.MockTransport(handler)
    client = TMDBClient(api_key="test_key", transport=transport)
    service = DiscoveryService(tmdb_client=client)

    profile = TasteProfileContent(
        summary="Kryminały i thrillery psychologiczne",
        genres=[],
        themes=[],
        directors_or_creators=["David Fincher"],
        anti_preferences=[],
        temporary_interests=[],
        metadata={},
    )

    candidates = await service.discover_candidates(test_db, profile=profile)
    creator_candidates = [c for c in candidates if c.source_strategy == "director"]

    # Verify both movie and show are discovered for the creator
    assert any(c.title == "Fight Club" and c.media_type == "movie" for c in creator_candidates)
    assert any(c.title == "Mindhunter" and c.media_type == "show" for c in creator_candidates)


@pytest.mark.asyncio
async def test_discover_candidates_compound_genres(test_db: Session):
    captured_urls = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        path = request.url.path
        if "/discover/tv" in path:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 1399,
                            "name": "Action TV Show",
                            "first_air_date": "2020-01-01",
                            "genre_ids": [10759],
                            "vote_average": 8.0,
                            "vote_count": 500,
                        }
                    ]
                },
            )
        elif "/discover/movie" in path:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 100,
                            "title": "Action Thriller Movie",
                            "release_date": "2021-01-01",
                            "genre_ids": [28, 53],
                            "vote_average": 7.5,
                            "vote_count": 800,
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"results": []})

    transport = httpx.MockTransport(handler)
    client = TMDBClient(api_key="test_key", transport=transport)
    service = DiscoveryService(tmdb_client=client)

    profile = TasteProfileContent(
        summary="Test",
        genres=[
            WeightedFeature(name="Action/Thriller", weight=0.9, confidence=0.9),
            WeightedFeature(name="History/War", weight=0.8, confidence=0.8),
        ],
        themes=[],
        directors_or_creators=[],
        anti_preferences=[],
        temporary_interests=[],
        metadata={},
    )

    candidates = await service.discover_candidates(test_db, profile=profile)
    # Check that TMDB discover was called with pipe-separated genres
    # Action/Thriller -> Movie 28|53, TV 10759|9648
    assert any("with_genres=28%7C53" in u or "with_genres=28|53" in u for u in captured_urls)
    assert any(
        "with_genres=10759%7C9648" in u or "with_genres=10759|9648" in u for u in captured_urls
    )

    # Check candidates exist
    genre_candidates = [c for c in candidates if c.source_strategy == "profile_genres"]
    assert len(genre_candidates) >= 2
    assert any(c.media_type == "show" for c in genre_candidates)
    assert any(c.media_type == "movie" for c in genre_candidates)


@pytest.mark.asyncio
async def test_discover_candidates_exploration_sets_wildcard(test_db: Session):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/discover/movie" in path:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 999,
                            "title": "Exploration Masterpiece",
                            "genre_ids": [18],
                            "release_date": "2023-01-01",
                            "vote_average": 8.5,
                            "vote_count": 500,
                        }
                    ]
                },
            )
        elif "/discover/tv" in path:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 888,
                            "name": "Exploration Show",
                            "genre_ids": [18],
                            "first_air_date": "2023-01-01",
                            "vote_average": 8.7,
                            "vote_count": 300,
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"results": []})

    transport = httpx.MockTransport(handler)
    client = TMDBClient(api_key="test_key", transport=transport)
    service = DiscoveryService(tmdb_client=client)

    profile = TasteProfileContent(
        summary="Test",
        genres=[],
        themes=[],
        directors_or_creators=[],
        anti_preferences=[],
        temporary_interests=[],
        metadata={},
    )

    candidates = await service.discover_candidates(test_db, profile=profile)
    exploration = [c for c in candidates if c.source_strategy == "exploration"]
    assert len(exploration) >= 2
    assert all(c.is_wildcard is True for c in exploration)



@pytest.mark.asyncio
async def test_discover_candidates_paginates_when_excluded_ids_exhaust_page_1(test_db: Session):
    from app.schemas.taste import WeightedFeature

    requested_pages: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        page = request.url.params.get("page", "1")
        if "/discover/movie" in path and request.url.params.get("with_genres"):
            requested_pages.append(page)
            if page == "1":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": 1001,
                                "title": "Already Watched Movie",
                                "genre_ids": [18],
                                "release_date": "2020-01-01",
                                "vote_average": 8.0,
                                "vote_count": 500,
                            }
                        ]
                    },
                )
            if page == "2":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": 1002,
                                "title": "Fresh Page 2 Movie",
                                "genre_ids": [18],
                                "release_date": "2021-01-01",
                                "vote_average": 8.2,
                                "vote_count": 600,
                            }
                        ]
                    },
                )
        return httpx.Response(200, json={"results": []})

    transport = httpx.MockTransport(handler)
    client = TMDBClient(api_key="test_key", transport=transport)
    service = DiscoveryService(tmdb_client=client)

    profile = TasteProfileContent(
        summary="Drama lover",
        genres=[WeightedFeature(name="Drama", weight=0.9, confidence=0.9)],
        themes=[],
        directors_or_creators=[],
        anti_preferences=[],
        temporary_interests=[],
        metadata={},
    )

    candidates = await service.discover_candidates(
        test_db,
        profile=profile,
        target_movies_pool=1,
        excluded_tmdb_ids={1001},
        max_pages=2,
    )
    assert "1" in requested_pages
    assert "2" in requested_pages
    titles = {c.title for c in candidates}
    assert "Fresh Page 2 Movie" in titles


@pytest.mark.asyncio
async def test_hydrate_missing_overviews_fetches_en_us_fallback():
    from app.schemas.recommendation import CandidateItem

    requested_langs: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        lang = request.url.params.get("language", "")
        requested_langs.append((request.url.path, lang))
        if "/movie/501" in request.url.path:
            return httpx.Response(
                200,
                json={"id": 501, "overview": "A gripping English description of the movie."},
            )
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(handler)
    client = TMDBClient(api_key="test_key", transport=transport)
    service = DiscoveryService(tmdb_client=client)

    cands = [
        CandidateItem(
            tmdb_id=501,
            media_type="movie",
            title="Missing Overview",
            overview="",
            source_strategy="profile_genres",
        ),
        CandidateItem(
            tmdb_id=502,
            media_type="movie",
            title="Has Overview",
            overview="Ten film ma już pełny, wystarczająco długi opis po polsku.",
            source_strategy="profile_genres",
        ),
    ]

    await service.hydrate_missing_overviews(cands, fallback_language="en-US")
    assert cands[0].overview == "A gripping English description of the movie."
    assert cands[1].overview == "Ten film ma już pełny, wystarczająco długi opis po polsku."
    assert requested_langs == [("/3/movie/501", "en-US")]


@pytest.mark.asyncio
async def test_discover_candidates_tonight_mode_filters():
    """Verifies Tonight Mode ad-hoc filters: media_type='movie', runtime, year range, mood."""
    from app.schemas.taste import TasteProfileContent

    sample_profile = TasteProfileContent.model_validate(
        {
            "summary": "Crime & Sci-Fi fan",
            "genres": [{"name": "Thriller", "weight": 0.9, "confidence": 0.9}],
            "themes": [],
            "directors_or_creators": [],
            "anti_preferences": [],
            "temporary_interests": [],
        }
    )
    captured_requests: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        captured_requests.append((request.url.path, params))
        if request.url.path == "/3/discover/movie":
            if params.get("with_genres") == "35":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": 9002,
                                "title": "Light Crime Comedy",
                                "release_date": "2018-05-10",
                                "genre_ids": [35, 80],
                                "vote_average": 7.6,
                                "vote_count": 300,
                                "popularity": 25.0,
                                "overview": "A light and funny caper.",
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 9001,
                            "title": "Profile Thriller",
                            "release_date": "2019-03-15",
                            "genre_ids": [53],
                            "vote_average": 7.9,
                            "vote_count": 400,
                            "popularity": 30.0,
                            "overview": "A tense thriller.",
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"results": []})

    transport = httpx.MockTransport(handler)
    client = TMDBClient(api_key="test_key", transport=transport)
    service = DiscoveryService(tmdb_client=client)

    candidates = await service.discover_candidates(
        db=None,
        profile=sample_profile,
        media_type="movie",
        max_runtime_minutes=110,
        year_min=2015,
        year_max=2022,
        mood_prompt="lekka komedia",
        max_pages=1,
    )

    assert len(candidates) >= 1
    assert all(c.media_type == "movie" for c in candidates)
    assert any(c.source_strategy == "ad_hoc_mood" for c in candidates)

    # Ensure no TV endpoints were called when media_type='movie'
    assert all("/tv" not in path for path, _ in captured_requests)

    discover_movie_calls = [p for path, p in captured_requests if path == "/3/discover/movie"]
    assert len(discover_movie_calls) >= 1
    for params in discover_movie_calls:
        assert params.get("with_runtime.lte") == "110"
        assert params.get("primary_release_date.gte") == "2015-01-01"
        assert params.get("primary_release_date.lte") == "2022-12-31"
