"""
Export my data and Delete my data, from Profile. Export gives one CSV per table in a zip. Delete removes every row
about the person, so the app starts over for them.
"""

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from app.core import db
from app.core.urls import USER
from app.schemas.account import Deleted
from app.services import import_jobs, processing
from app.services.users import delete_user_data, export_user_zip, require_user

router = APIRouter(prefix=USER, tags=["account"])


@router.get(
    "/export",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}, "description": "A zip with one CSV per table."}},
)
def export_my_data(user_id: str):
    with db.connect() as conn:
        require_user(conn, user_id)
        data = export_user_zip(conn, user_id)
    # A fixed file name, since the user id comes from the URL and could hold anything.
    return Response(
        data, media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="recovery-data.zip"'}
    )


@router.delete("", response_model=Deleted)
def delete_my_data(user_id: str):
    # An import still running would write readings back in after the delete.
    if import_jobs.is_busy() and import_jobs.IMPORT_STATUS.get("user_id") == user_id:
        raise HTTPException(409, "An Apple Health import is still running. Wait for it to finish, then delete.")
    # The processing lock, so a run that's halfway through can't save nights again afterwards.
    with processing._lock(user_id), db.connect() as conn:
        require_user(conn, user_id)
        delete_user_data(conn, user_id)
    return {"user_id": user_id, "deleted": True}
