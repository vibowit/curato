import logging
from typing import Annotated, List

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import SessionLocal, get_db
from app.schemas.recommendation import (
    RecommendationRunCreateRequest,
    RecommendationRunRead,
    RecommendationRunSummary,
)
from app.services.recommendations import RecommendationService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/recommendation-runs", tags=["recommendations"])


def get_recommendation_service() -> RecommendationService:
    """Dependency injector for RecommendationService."""
    return RecommendationService()


async def _run_recommendation_pipeline(
    service: RecommendationService,
    run_id: int,
    request: RecommendationRunCreateRequest,
) -> None:
    """Executes recommendation generation in background using short-lived DB sessions."""
    try:
        await service.execute_recommendation_run(
            run_id=run_id,
            request=request,
            session_factory=SessionLocal,
        )
    except Exception as exc:
        logger.exception("Background recommendation run %d failed: %s", run_id, exc)


@router.post(
    "",
    response_model=RecommendationRunRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start generating a new recommendation edition in the background",
)
async def create_recommendation_run(
    request: RecommendationRunCreateRequest,
    background_tasks: BackgroundTasks,
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
) -> RecommendationRunRead:
    """Initializes a recommendation run and schedules background generation."""
    run = service.init_recommendation_run(db=db, request=request)
    background_tasks.add_task(
        _run_recommendation_pipeline,
        service=service,
        run_id=run.id,
        request=request,
    )
    return service.to_read_schema(run)


@router.get(
    "/{run_id}",
    response_model=RecommendationRunRead,
    summary="Get recommendation run details and items",
)
def get_recommendation_run(
    run_id: int,
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
) -> RecommendationRunRead:
    """Retrieves full details of a recommendation run with all items."""
    run = service.get_run(db=db, run_id=run_id)
    return service.to_read_schema(run)


@router.get(
    "",
    response_model=List[RecommendationRunSummary],
    summary="List recommendation runs",
)
def list_recommendation_runs(
    db: Annotated[Session, Depends(get_db)],
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> List[RecommendationRunSummary]:
    """Lists historical recommendation runs."""
    runs = service.list_runs(db=db, limit=limit, offset=offset)
    return [
        RecommendationRunSummary(
            id=run.id,
            status=run.status,
            created_at=run.created_at,
            profile_version=run.profile_version,
            model_provider=run.model_provider,
            model_name=run.model_name,
            summary=run.summary,
            is_fallback=run.is_fallback,
            progress_step=run.progress_step,
            progress_total=run.progress_total,
            progress_message=run.progress_message,
            recommendations_count=len(run.recommendations),
        )
        for run in runs
    ]
