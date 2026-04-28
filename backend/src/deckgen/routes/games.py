"""Game routes (§12.4.7–12.4.11)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from deckgen.auth.dependencies import current_user, require_client_header
from deckgen.db import get_async_session
from deckgen.engine import game as engine_game
from deckgen.engine.persistence import game_state_to_response
from deckgen.generation import pipeline as generation_pipeline
from deckgen.middleware.rate_limit import (
    require_deck_gen_rate_limit,
    require_narrative_rate_limit,
)
from deckgen.models.user import User
from deckgen.schemas.api import (
    CreateGameRequest,
    CreateGameResponse,
    EndTurnResponse,
    GameStateResponse,
    RollDiceResponse,
)
from deckgen.schemas.game import GamePhase, GameStatus

router = APIRouter()


@router.post("/api/games", status_code=202)
async def create_game(
    req: CreateGameRequest,
    background_tasks: BackgroundTasks,
    user: Annotated[User, Depends(current_user)],
    _csrf: Annotated[None, Depends(require_client_header)],
    _rl: Annotated[None, Depends(require_deck_gen_rate_limit)],
) -> CreateGameResponse:
    game_id = await generation_pipeline.create_game(
        theme_input=req.theme,
        user_id=user.id,
        player_name=req.player_name,
    )
    background_tasks.add_task(generation_pipeline.run_generation, game_id)
    return CreateGameResponse(
        game_id=game_id,
        status=GameStatus.GENERATING,
        stream_url=f"/api/games/{game_id}/deck-stream",
    )


@router.get("/api/games/{game_id}")
async def get_game(
    game_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_async_session)],
) -> GameStateResponse:
    state = await engine_game.load_game_for_user(db, game_id, user.id)
    return game_state_to_response(state)


@router.post("/api/games/{game_id}/roll-dice")
async def roll_dice(
    game_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_async_session)],
    _csrf: Annotated[None, Depends(require_client_header)],
) -> RollDiceResponse:
    dice = await engine_game.roll_dice(db, game_id, user.id)
    return RollDiceResponse(dice_roll=dice, phase=GamePhase.CARD)


@router.post("/api/games/{game_id}/end-turn")
async def end_turn(
    game_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_async_session)],
    _csrf: Annotated[None, Depends(require_client_header)],
    _rl: Annotated[None, Depends(require_narrative_rate_limit)],
) -> EndTurnResponse:
    return await engine_game.commit_turn(db, game_id, user.id)
