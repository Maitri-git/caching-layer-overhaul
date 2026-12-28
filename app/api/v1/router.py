"""API v1 router aggregating domain endpoints."""

from fastapi import APIRouter

from app.api.v1.courses import router as courses_router
from app.api.v1.materials import router as materials_router

api_v1_router = APIRouter()
api_v1_router.include_router(courses_router)
api_v1_router.include_router(materials_router)
