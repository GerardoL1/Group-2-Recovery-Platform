"""
Muscle tests (Layer 2): upload one test's raw samples from the USB sensor, list a person's tests, and link a
before test to its workout or save what they plan to train. The work is in app/services/muscle_tests.py.
"""

from typing import Annotated

from fastapi import APIRouter, File, Form, Query, UploadFile

from app.core.urls import USER
from app.schemas.muscle_tests import MuscleTest, MuscleTestChange, MuscleTestUpload, ZipRecording
from app.services import muscle_tests, muscle_zip

router = APIRouter(prefix=USER, tags=["muscle tests"])


@router.post("/muscle-tests", response_model=MuscleTest)
def upload_muscle_test(user_id: str, body: MuscleTestUpload):
    """Stores the raw samples and the result, good or not. quality_ok and quality_note say which."""
    return muscle_tests.save_upload(user_id, body)


@router.get("/muscle-tests", response_model=list[MuscleTest])
def list_muscle_tests(user_id: str, workout_id: str | None = Query(None, max_length=80)):
    return muscle_tests.list_tests(user_id, workout_id)


@router.post("/muscle-tests/zip/preview", response_model=list[ZipRecording])
def preview_muscle_zip(user_id: str, file: Annotated[UploadFile, File()]):
    """Lists the recordings in a zip, so the app can ask which one when there's more than one. Saves nothing."""
    return muscle_zip.preview(file.file.read())


@router.post("/muscle-tests/zip", response_model=MuscleTest)
def upload_muscle_zip(
    user_id: str,
    file: Annotated[UploadFile, File()],
    test: Annotated[str, Form(max_length=2000, description="The test's details as JSON, like the live upload")],
    recording: Annotated[str | None, Form(max_length=200)] = None,
    hold_seconds: Annotated[float, Form(gt=0, le=60)] = 6,
):
    """Saves one recording from the zip as a muscle test, processed the same way as a live one."""
    return muscle_zip.save(user_id, file.file.read(), recording, test, hold_seconds)


@router.patch("/muscle-tests/{test_id}", response_model=MuscleTest)
def change_muscle_test(user_id: str, test_id: str, body: MuscleTestChange):
    return muscle_tests.change(user_id, test_id, body)
