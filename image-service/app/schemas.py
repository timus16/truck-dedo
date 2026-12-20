"""Pydantic v2 request/response schemas for the image-service API."""


from pydantic import BaseModel, Field


class SelectImageRequest(BaseModel):
    """Request body for POST /select_image.

    vehicle_id takes precedence; if absent, query does a keyword match;
    if both are absent, a random available vehicle is chosen.
    """

    vehicle_id: str | None = None
    query: str | None = None
    count: int = Field(default=3)


class ImageItem(BaseModel):
    """A single photo offered for a vehicle."""

    url: str
    caption: str | None = None
    price_usd: float | None = None


class SelectImageResponse(BaseModel):
    """Vehicle metadata plus its selected photo gallery."""

    vehicle_id: str
    make: str
    model: str
    images: list[ImageItem]


class VehicleOut(BaseModel):
    """Compact catalog row returned by GET /vehicles."""

    id: str
    make: str
    model: str
    year: int
    price_usd: float
    status: str
    location: str | None = None
    primary_photo_url: str | None = None
