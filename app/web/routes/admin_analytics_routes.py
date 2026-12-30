from fastapi import APIRouter, Depends, Query, Request

from ..dependencies import AdminCtx, AnalyticsSvc, require_permission
from ..rendering import render_admin

router = APIRouter()


@router.get("/analytics", dependencies=[Depends(require_permission("reports:view"))])
def admin_analytics(request: Request, ctx: AdminCtx, analytics: AnalyticsSvc,
                    day: str | None = Query(None, alias="date"), month: str | None = Query(None)):
    data = analytics.get_analytics(day, month, ctx.settings)
    return render_admin(request, ctx, "admin_analytics.html", {"a": data})
