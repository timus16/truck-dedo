"""FastAPI application for the Truck Dede image-service."""

import uuid

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy.orm import Session
from truckde_shared.observability import add_observability

from app.deps import get_session
from app.repo import (
    get_random_available_vehicle,
    get_vehicle_by_id,
    get_vehicle_photos,
    list_vehicles,
    search_vehicles,
)
from app.schemas import (
    ImageItem,
    SelectImageRequest,
    SelectImageResponse,
    VehicleOut,
)

SERVICE_NAME = "image-service"

_NOT_FOUND_DETAIL = {"detail": "vehicle not found"}


def create_app() -> FastAPI:
    """Build and configure the image-service FastAPI application."""
    app = FastAPI(title="Truck Dede image-service", version="1.0.0")
    add_observability(app, SERVICE_NAME)

    @app.post("/select_image", response_model=SelectImageResponse)
    def select_image(
        payload: SelectImageRequest,
        session: Session = Depends(get_session),
    ) -> SelectImageResponse:
        """Pick a vehicle (by id, keyword query, or random) and return photos."""
        count = max(1, min(10, payload.count))

        vehicle = None
        if payload.vehicle_id is not None:
            try:
                vehicle_uuid = uuid.UUID(payload.vehicle_id)
            except (ValueError, AttributeError, TypeError):
                raise HTTPException(status_code=404, detail=_NOT_FOUND_DETAIL["detail"])
            vehicle = get_vehicle_by_id(session, vehicle_uuid)
        elif payload.query is not None and payload.query.strip() != "":
            keywords = [w for w in payload.query.lower().split() if w]
            matches = search_vehicles(session, keywords)
            vehicle = matches[0] if matches else None

        if vehicle is None and payload.vehicle_id is None:
            vehicle = get_random_available_vehicle(session)

        if vehicle is None:
            raise HTTPException(status_code=404, detail=_NOT_FOUND_DETAIL["detail"])

        photos = get_vehicle_photos(session, vehicle.id)[:count]
        images = [
            ImageItem(
                url=photo.url,
                caption=photo.caption,
                price_usd=(
                    float(photo.price_usd)
                    if photo.price_usd is not None
                    else float(vehicle.price_usd)
                ),
            )
            for photo in photos
        ]
        return SelectImageResponse(
            vehicle_id=str(vehicle.id),
            make=vehicle.make,
            model=vehicle.model,
            images=images,
        )

    @app.get("/vehicles", response_model=list[VehicleOut])
    def vehicles(
        status: str | None = None,
        limit: int = 50,
        session: Session = Depends(get_session),
    ) -> list[VehicleOut]:
        """List the vehicle catalog, optionally filtered by status."""
        limit = max(1, min(1000, limit))
        rows = list_vehicles(session, status=status, limit=limit)
        return [
            VehicleOut(
                id=str(vehicle.id),
                make=vehicle.make,
                model=vehicle.model,
                year=vehicle.year,
                price_usd=float(vehicle.price_usd),
                status=vehicle.status,
                location=vehicle.location,
                primary_photo_url=primary_photo_url,
            )
            for vehicle, primary_photo_url in rows
        ]

    return app


app = create_app()
