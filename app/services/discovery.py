import asyncio
import logging
import random
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.integrations.tmdb import (
    TMDB_GENRE_NAMES,
    TMDB_MOVIE_GENRES,
    TMDB_TV_GENRES,
    TMDBAuthError,
    TMDBClient,
    resolve_tmdb_genre_ids,
)
from app.models.history import WatchHistory
from app.models.media import MediaItem
from app.schemas.recommendation import CandidateItem
from app.schemas.taste import TasteProfileContent
from app.services.locale import locale_service

logger = logging.getLogger(__name__)

# Lightweight PL/EN keyword mapping for ad-hoc mood discovery
MOOD_GENRE_KEYWORDS: Dict[str, tuple[str, ...]] = {
    "comedy": (
        "comedy",
        "komedia",
        "komedii",
        "komedi",
        "funny",
        "śmieszn",
        "smieszn",
        "lekk",
        "light",
        "feel-good",
        "zabawn",
    ),
    "thriller": ("thriller", "napięci", "napieci", "mroczn", "dark", "suspense"),
    "action": ("action", "akcj", "adrenalin", "fast-paced"),
    "drama": ("drama", "dramat", "wzrusz", "emotional", "poruszaj"),
    "crime": ("crime", "kryminał", "kryminal", "detective", "detektyw", "noir"),
    "science fiction": ("sci-fi", "scifi", "science fiction", "kosmos", "space", "cyberpunk"),
    "horror": ("horror", "straszn", "scary", "groz"),
    "romance": ("romance", "romans", "romantyczn", "love", "miłość", "milosc"),
    "mystery": ("mystery", "tajemnic", "zagadk"),
    "adventure": ("adventure", "przygod"),
    "fantasy": ("fantasy", "fantasty", "magia", "magic"),
    "documentary": ("documentary", "dokument"),
}


def extract_mood_genres(mood_prompt: Optional[str]) -> List[str]:
    """Extracts up to 3 TMDB genre names matching keywords in an ad-hoc mood prompt."""
    if not mood_prompt or not mood_prompt.strip():
        return []
    text = mood_prompt.lower()
    matched: List[str] = []
    for genre_name, keywords in MOOD_GENRE_KEYWORDS.items():
        if any(kw in text for kw in keywords):
            matched.append(genre_name)
        if len(matched) >= 3:
            break
    return matched


class DiscoveryService:
    """Discovers and normalizes movie and TV show candidates from TMDB

    based on the user's taste profile, favorite items, and directors.
    """

    def __init__(self, tmdb_client: Optional[TMDBClient] = None):
        self.tmdb = tmdb_client or TMDBClient()

    @staticmethod
    def _extract_year(date_str: Optional[str]) -> Optional[int]:
        if not date_str or len(date_str) < 4:
            return None
        try:
            return int(date_str[:4])
        except ValueError:
            return None

    @staticmethod
    def _map_genre_ids(genre_ids: List[int]) -> List[str]:
        return [TMDB_GENRE_NAMES[gid] for gid in genre_ids if gid in TMDB_GENRE_NAMES]

    def _normalize_movie(
        self,
        raw: Dict[str, Any],
        strategy: str,
        director: Optional[str] = None,
        is_wildcard: bool = False,
    ) -> Optional[CandidateItem]:
        tmdb_id = raw.get("id")
        title = raw.get("title")
        if not tmdb_id or not title:
            return None

        genre_ids = raw.get("genre_ids") or []
        genres = self._map_genre_ids(genre_ids)
        year = self._extract_year(raw.get("release_date"))

        return CandidateItem(
            tmdb_id=tmdb_id,
            media_type="movie",
            title=title,
            year=year,
            overview=raw.get("overview") or "",
            genres=genres,
            genre_ids=genre_ids,
            director_or_creator=director,
            vote_average=float(raw.get("vote_average", 0.0)),
            vote_count=int(raw.get("vote_count", 0)),
            popularity=float(raw.get("popularity", 0.0)),
            poster_path=raw.get("poster_path"),
            source_strategy=strategy,
            is_wildcard=is_wildcard or (strategy == "exploration"),
        )

    def _normalize_show(
        self,
        raw: Dict[str, Any],
        strategy: str,
        creator: Optional[str] = None,
        is_wildcard: bool = False,
    ) -> Optional[CandidateItem]:
        tmdb_id = raw.get("id")
        title = raw.get("name")
        if not tmdb_id or not title:
            return None

        genre_ids = raw.get("genre_ids") or []
        genres = self._map_genre_ids(genre_ids)
        year = self._extract_year(raw.get("first_air_date"))

        return CandidateItem(
            tmdb_id=tmdb_id,
            media_type="show",
            title=title,
            year=year,
            overview=raw.get("overview") or "",
            genres=genres,
            genre_ids=genre_ids,
            director_or_creator=creator,
            vote_average=float(raw.get("vote_average", 0.0)),
            vote_count=int(raw.get("vote_count", 0)),
            popularity=float(raw.get("popularity", 0.0)),
            poster_path=raw.get("poster_path"),
            source_strategy=strategy,
            is_wildcard=is_wildcard or (strategy == "exploration"),
        )

    async def get_favorites_from_db(
        self,
        db: Session,
        limit: int = 15,
        movie_limit: Optional[int] = None,
        show_limit: Optional[int] = None,
    ) -> List[MediaItem]:
        """Fetches user's top-rated or completed items with TMDB IDs from local database,

        balancing movies and TV shows so neither starves the discovery pool.
        """
        if movie_limit is None and show_limit is None:
            movie_limit = max(1, limit // 2)
            show_limit = max(1, limit - movie_limit)
        elif movie_limit is None:
            movie_limit = max(0, limit - (show_limit or 0))
        elif show_limit is None:
            show_limit = max(0, limit - (movie_limit or 0))

        def query_type(m_type: str, sub_limit: int) -> List[MediaItem]:
            if sub_limit <= 0:
                return []
            pool_limit = max(25, sub_limit * 3)
            stmt = (
                select(MediaItem)
                .join(WatchHistory, MediaItem.id == WatchHistory.media_item_id)
                .where(
                    MediaItem.tmdb_id.is_not(None),
                    MediaItem.media_type == m_type,
                    (WatchHistory.user_rating >= 7.5) | (WatchHistory.status == "completed"),
                )
                .order_by(desc(WatchHistory.user_rating), desc(WatchHistory.watched_at))
                .limit(pool_limit)
            )
            pool = list(db.execute(stmt).scalars().all())
            if len(pool) <= sub_limit:
                return pool
            return random.sample(pool, sub_limit)

        fav_movies = query_type("movie", movie_limit)
        fav_shows = query_type("show", show_limit)

        # Backfill if one type has fewer items than allocated
        if len(fav_movies) < movie_limit and show_limit > 0:
            extra = movie_limit - len(fav_movies)
            additional_shows = query_type("show", show_limit + extra)
            fav_shows = additional_shows
        elif len(fav_shows) < show_limit and movie_limit > 0:
            extra = show_limit - len(fav_shows)
            additional_movies = query_type("movie", movie_limit + extra)
            fav_movies = additional_movies

        return fav_movies + fav_shows

    async def discover_candidates(
        self,
        db: Optional[Session],
        profile: TasteProfileContent,
        exclude_genres: Optional[List[str]] = None,
        target_movies_pool: int = 30,
        target_shows_pool: int = 20,
        language: Optional[str] = None,
        favorites: Optional[List[MediaItem]] = None,
        excluded_tmdb_ids: Optional[Set[int]] = None,
        max_pages: int = 5,
        media_type: str = "all",
        max_runtime_minutes: Optional[int] = None,
        year_min: Optional[int] = None,
        year_max: Optional[int] = None,
        mood_prompt: Optional[str] = None,
    ) -> List[CandidateItem]:
        """Harvests candidates across strategies concurrently, applying ad-hoc constraints

        (media_type, runtime, year range, mood) and rotating exploration pages.
        """
        candidates_map: Dict[tuple[str, int], CandidateItem] = {}
        excluded = excluded_tmdb_ids or set()
        sem = asyncio.Semaphore(5)

        include_movies = media_type in {"all", "movie"}
        include_shows = media_type in {"all", "show"}
        date_gte = f"{year_min}-01-01" if year_min is not None else None
        date_lte = f"{year_max}-12-31" if year_max is not None else None

        if language:
            self.tmdb.default_language = locale_service.get_tmdb_language(language)

        # 1. Determine without_genres (e.g. animation)
        without_genres_set: Set[str] = set()
        if exclude_genres:
            without_genres_set.update(g.lower() for g in exclude_genres)
        for anti in profile.anti_preferences:
            if "anim" in anti.lower():
                without_genres_set.add("animation")

        movie_without_ids = ",".join(
            str(TMDB_MOVIE_GENRES[g]) for g in without_genres_set if g in TMDB_MOVIE_GENRES
        )
        show_without_ids = ",".join(
            str(TMDB_TV_GENRES[g]) for g in without_genres_set if g in TMDB_TV_GENRES
        )

        tasks = []

        # 2. Strategy A: Similar to favorites (40%)
        if favorites is not None:
            fav_items = favorites
        elif db is not None:
            fav_items = await self.get_favorites_from_db(
                db,
                limit=10,
                movie_limit=None if include_movies else 0,
                show_limit=None if include_shows else 0,
            )
        else:
            fav_items = []

        async def fetch_fav_recommendations(fav: MediaItem) -> List[Optional[CandidateItem]]:
            if not fav.tmdb_id:
                return []
            if fav.media_type == "movie" and not include_movies:
                return []
            if fav.media_type == "show" and not include_shows:
                return []
            async with sem:
                try:
                    if fav.media_type == "movie":
                        res = await self.tmdb.get_movie_recommendations(fav.tmdb_id)
                        return [
                            self._normalize_movie(item, strategy="similar_to_favorites")
                            for item in res.get("results", [])[:8]
                        ]
                    elif fav.media_type == "show":
                        res = await self.tmdb.get_show_recommendations(fav.tmdb_id)
                        return [
                            self._normalize_show(item, strategy="similar_to_favorites")
                            for item in res.get("results", [])[:6]
                        ]
                except TMDBAuthError:
                    raise
                except Exception as e:
                    logger.debug(
                        "Failed getting recommendations for %s (%d): %s", fav.title, fav.tmdb_id, e
                    )
            return []

        for fav in fav_items:
            tasks.append(fetch_fav_recommendations(fav))

        # 3. Strategy B: Preferred genres from profile (35%) & Ad-hoc Mood genres
        sorted_genres = sorted(profile.genres, key=lambda g: g.weight * g.confidence, reverse=True)
        top_genres = sorted_genres[:3]

        async def fetch_genre_movies(
            g_name: str, g_id: str, page: int = 1, strategy: str = "profile_genres"
        ) -> List[Optional[CandidateItem]]:
            async with sem:
                try:
                    res_m = await self.tmdb.discover_movies(
                        with_genres=g_id,
                        without_genres=movie_without_ids or None,
                        vote_count_gte=100,
                        vote_average_gte=7.0,
                        with_runtime_lte=max_runtime_minutes,
                        release_date_gte=date_gte,
                        release_date_lte=date_lte,
                        page=page,
                    )
                    return [
                        self._normalize_movie(item, strategy=strategy)
                        for item in res_m.get("results", [])[:10]
                    ]
                except TMDBAuthError:
                    raise
                except Exception as e:
                    logger.debug(
                        "Error discovering movies for genre %s (page %d): %s", g_name, page, e
                    )
            return []

        async def fetch_genre_shows(
            g_name: str, g_id: str, page: int = 1, strategy: str = "profile_genres"
        ) -> List[Optional[CandidateItem]]:
            async with sem:
                try:
                    res_s = await self.tmdb.discover_shows(
                        with_genres=g_id,
                        without_genres=show_without_ids or None,
                        vote_count_gte=50,
                        vote_average_gte=7.0,
                        with_runtime_lte=max_runtime_minutes,
                        first_air_date_gte=date_gte,
                        first_air_date_lte=date_lte,
                        page=page,
                    )
                    return [
                        self._normalize_show(item, strategy=strategy)
                        for item in res_s.get("results", [])[:8]
                    ]
                except TMDBAuthError:
                    raise
                except Exception as e:
                    logger.debug(
                        "Error discovering shows for genre %s (page %d): %s", g_name, page, e
                    )
            return []

        movie_genre_queries: List[tuple[str, str]] = []
        show_genre_queries: List[tuple[str, str]] = []
        for genre in top_genres:
            if include_movies:
                movie_genre_ids = resolve_tmdb_genre_ids(genre.name, media_type="movie")
                if movie_genre_ids:
                    g_id = "|".join(str(gid) for gid in movie_genre_ids)
                    movie_genre_queries.append((genre.name, g_id))
                    tasks.append(fetch_genre_movies(genre.name, g_id, page=1))
            if include_shows:
                show_genre_ids = resolve_tmdb_genre_ids(genre.name, media_type="show")
                if show_genre_ids:
                    g_id = "|".join(str(gid) for gid in show_genre_ids)
                    show_genre_queries.append((genre.name, g_id))
                    tasks.append(fetch_genre_shows(genre.name, g_id, page=1))

        # 3b. Ad-hoc Mood discovery (if mood_prompt maps to TMDB genres)
        for mood_genre in extract_mood_genres(mood_prompt):
            if mood_genre in without_genres_set:
                continue
            if include_movies:
                m_ids = resolve_tmdb_genre_ids(mood_genre, media_type="movie")
                if m_ids:
                    g_id = "|".join(str(gid) for gid in m_ids)
                    tasks.append(
                        fetch_genre_movies(mood_genre, g_id, page=1, strategy="ad_hoc_mood")
                    )
            if include_shows:
                s_ids = resolve_tmdb_genre_ids(mood_genre, media_type="show")
                if s_ids:
                    g_id = "|".join(str(gid) for gid in s_ids)
                    tasks.append(
                        fetch_genre_shows(mood_genre, g_id, page=1, strategy="ad_hoc_mood")
                    )

        # 4. Strategy C: Favorite directors and creators (15%)
        async def fetch_creator_candidates(creator: str) -> List[Optional[CandidateItem]]:
            async with sem:
                try:
                    person_res = await self.tmdb.search_person(creator)
                    persons = person_res.get("results", [])
                    if not persons:
                        return []
                    person_id = persons[0]["id"]

                    creator_items: List[Optional[CandidateItem]] = []

                    # 4a. Movies directed/created by creator
                    if include_movies:
                        crew_res = await self.tmdb.discover_movies(
                            with_crew=str(person_id),
                            without_genres=movie_without_ids or None,
                            vote_count_gte=30,
                            with_runtime_lte=max_runtime_minutes,
                            release_date_gte=date_gte,
                            release_date_lte=date_lte,
                        )
                        creator_items.extend(
                            self._normalize_movie(item, strategy="director", director=creator)
                            for item in crew_res.get("results", [])[:5]
                        )

                    # 4b. TV shows created/written/directed/executive-produced by creator
                    if include_shows:
                        tv_credits = await self.tmdb.get_person_tv_credits(person_id)
                        crew = tv_credits.get("crew", [])
                        relevant_jobs = {
                            "creator",
                            "director",
                            "writer",
                            "executive producer",
                            "showrunner",
                        }
                        relevant_depts = {"directing", "writing", "production", "creator"}

                        shows_by_id: Dict[int, Dict[str, Any]] = {}
                        for item in crew:
                            job = str(item.get("job", "")).lower()
                            dept = str(item.get("department", "")).lower()
                            if job in relevant_jobs or dept in relevant_depts:
                                s_id = item.get("id")
                                if (
                                    s_id
                                    and s_id not in shows_by_id
                                    and item.get("vote_count", 0) >= 20
                                ):
                                    g_ids = item.get("genre_ids", [])
                                    if without_genres_set and any(
                                        TMDB_GENRE_NAMES.get(gid, "").lower()
                                        in without_genres_set
                                        for gid in g_ids
                                    ):
                                        continue
                                    shows_by_id[s_id] = item

                        sorted_shows = sorted(
                            shows_by_id.values(),
                            key=lambda x: (
                                float(x.get("vote_average", 0.0)),
                                float(x.get("popularity", 0.0)),
                            ),
                            reverse=True,
                        )
                        creator_items.extend(
                            self._normalize_show(item, strategy="director", creator=creator)
                            for item in sorted_shows[:5]
                        )
                    return creator_items
                except TMDBAuthError:
                    raise
                except Exception as e:
                    logger.debug("Error searching creator %s: %s", creator, e)
            return []

        for creator in profile.directors_or_creators[:4]:
            tasks.append(fetch_creator_candidates(creator))

        # 5. Strategy D: Exploration (10%) - high quality items with page rotation
        def _rotated_pages() -> List[int]:
            total_pages = max(1, max_pages)
            start_page = random.randint(1, total_pages)
            return [((start_page - 1 + offset) % total_pages) + 1 for offset in range(total_pages)]

        async def fetch_exploration_movies() -> List[Optional[CandidateItem]]:
            pages_to_try = _rotated_pages()
            collected: List[Optional[CandidateItem]] = []
            async with sem:
                for page in pages_to_try:
                    try:
                        exp_m = await self.tmdb.discover_movies(
                            without_genres=movie_without_ids or None,
                            sort_by="vote_average.desc",
                            vote_count_gte=250,
                            vote_average_gte=7.8,
                            with_runtime_lte=max_runtime_minutes,
                            release_date_gte=date_gte,
                            release_date_lte=date_lte,
                            page=page,
                        )
                        items = [
                            self._normalize_movie(item, strategy="exploration", is_wildcard=True)
                            for item in exp_m.get("results", [])[:10]
                        ]
                        collected.extend(items)
                        if any(c and c.tmdb_id not in excluded for c in items) or not items:
                            break
                    except TMDBAuthError:
                        raise
                    except Exception as e:
                        logger.debug("Error during exploration movies discovery: %s", e)
                        break
            return collected

        async def fetch_exploration_shows() -> List[Optional[CandidateItem]]:
            pages_to_try = _rotated_pages()
            collected: List[Optional[CandidateItem]] = []
            async with sem:
                for page in pages_to_try:
                    try:
                        exp_s = await self.tmdb.discover_shows(
                            without_genres=show_without_ids or None,
                            sort_by="vote_average.desc",
                            vote_count_gte=150,
                            vote_average_gte=8.0,
                            with_runtime_lte=max_runtime_minutes,
                            first_air_date_gte=date_gte,
                            first_air_date_lte=date_lte,
                            page=page,
                        )
                        items = [
                            self._normalize_show(item, strategy="exploration", is_wildcard=True)
                            for item in exp_s.get("results", [])[:8]
                        ]
                        collected.extend(items)
                        if any(c and c.tmdb_id not in excluded for c in items) or not items:
                            break
                    except TMDBAuthError:
                        raise
                    except Exception as e:
                        logger.debug("Error during exploration shows discovery: %s", e)
                        break
            return collected

        if include_movies:
            tasks.append(fetch_exploration_movies())
        if include_shows:
            tasks.append(fetch_exploration_shows())

        # Execute initial discovery tasks concurrently
        results = await asyncio.gather(*tasks)
        for batch in results:
            for cand in batch:
                if cand and (cand.media_type, cand.tmdb_id) not in candidates_map:
                    candidates_map[(cand.media_type, cand.tmdb_id)] = cand

        # Paginate genre discovery if excluded_tmdb_ids leaves too few clean candidates
        def _count_clean(m_type: str) -> int:
            return sum(
                1
                for (ct, tid) in candidates_map
                if ct == m_type and tid not in excluded
            )

        for page in range(2, max_pages + 1):
            need_movies = (
                include_movies
                and _count_clean("movie") < target_movies_pool
                and bool(movie_genre_queries)
            )
            need_shows = (
                include_shows
                and _count_clean("show") < target_shows_pool
                and bool(show_genre_queries)
            )
            if not need_movies and not need_shows:
                break

            page_tasks = []
            if need_movies:
                for g_name, g_id in movie_genre_queries:
                    page_tasks.append(fetch_genre_movies(g_name, g_id, page=page))
            if need_shows:
                for g_name, g_id in show_genre_queries:
                    page_tasks.append(fetch_genre_shows(g_name, g_id, page=page))

            page_results = await asyncio.gather(*page_tasks)
            added_any = False
            for batch in page_results:
                for cand in batch:
                    if cand and (cand.media_type, cand.tmdb_id) not in candidates_map:
                        candidates_map[(cand.media_type, cand.tmdb_id)] = cand
                        added_any = True
            if not added_any:
                break

        return list(candidates_map.values())

    async def hydrate_missing_overviews(
        self,
        candidates: List[CandidateItem],
        fallback_language: str = "en-US",
        min_length: int = 20,
    ) -> None:
        """Backfills missing or very short overviews using fallback_language (e.g. en-US)."""
        targets = [c for c in candidates if len((c.overview or "").strip()) < min_length]
        if not targets:
            return

        sem = asyncio.Semaphore(5)

        async def _hydrate_one(cand: CandidateItem) -> None:
            async with sem:
                try:
                    if cand.media_type == "movie":
                        details = await self.tmdb.get_movie_details(
                            cand.tmdb_id, append_to_response="", language=fallback_language
                        )
                    else:
                        details = await self.tmdb.get_show_details(
                            cand.tmdb_id, append_to_response="", language=fallback_language
                        )
                    en_overview = (details.get("overview") or "").strip()
                    if len(en_overview) > len((cand.overview or "").strip()):
                        cand.overview = en_overview
                except Exception as e:
                    logger.debug(
                        "Failed hydrating %s overview for %s (%d): %s",
                        fallback_language,
                        cand.title,
                        cand.tmdb_id,
                        e,
                    )

        await asyncio.gather(*[_hydrate_one(c) for c in targets])
