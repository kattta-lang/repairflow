from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Query, Request

from app.core.errors import ApiError
from app.core.security import Principal, require_role
from app.handlers import TITLES

router = APIRouter()


@router.get("/my")
async def mine(request: Request, limit: int = Query(default=50, ge=1, le=100),
               user: Principal = Depends(require_role("client", "master", "dispatcher"))):
    if user.role == "client":
        # Власник заявки перевіряється через Requests API, без доступу до чужої БД.
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                response = await client.get("http://requests:8000/requests/my",
                                            headers={"Authorization": request.headers["Authorization"]})
        except httpx.HTTPError:
            raise ApiError(503, "requests_unavailable", "Не вдалося перевірити власника заявок") from None
        if response.status_code != 200:
            raise ApiError(503, "requests_unavailable", "Не вдалося перевірити власника заявок")
        ids = [UUID(item["id"]) for item in response.json()]
        rows = await request.app.state.pool.fetch("SELECT * FROM notification WHERE request_id=ANY($1::uuid[]) ORDER BY created_at DESC,id DESC LIMIT $2", ids, limit)
    elif user.role == "master":
        rows = await request.app.state.pool.fetch("SELECT * FROM notification WHERE master_id=$1 ORDER BY created_at DESC,id DESC LIMIT $2", user.id, limit)
    else:
        rows = await request.app.state.pool.fetch("SELECT * FROM notification ORDER BY created_at DESC,id DESC LIMIT $1", limit)
    return [{"id": str(r["id"]), "request_id": str(r["request_id"]), "attempt": r["attempt"],
             "event_type": r["event_type"], "title": TITLES[r["event_type"]], "created_at": r["created_at"]} for r in rows]
