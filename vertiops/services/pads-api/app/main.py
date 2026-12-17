"""pads-api: vertiport pads and landing/take-off slot bookings.

Uses PostgreSQL when DATABASE_URL is set, otherwise an in-memory store
(handy for local development and tests).
"""
import logging
import os
from datetime import datetime
from typing import Literal

from fastapi import FastAPI, HTTPException, Response
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, Field, model_validator

from .store import BookingClash, MemoryStore, NotFound, PadClosed, PostgresStore

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("pads-api")

PadStatus = Literal["available", "occupied", "closed"]


class BookingIn(BaseModel):
    pad_id: str = Field(examples=["KUL-SEN-A"])
    callsign: str = Field(min_length=2, max_length=12, examples=["9M-VTX"])
    start_utc: datetime
    end_utc: datetime

    @model_validator(mode="after")
    def check_window(self):
        if self.start_utc.tzinfo is None or self.end_utc.tzinfo is None:
            raise ValueError("start_utc and end_utc must include a timezone, e.g. 2026-12-18T09:00:00Z")
        if self.end_utc <= self.start_utc:
            raise ValueError("end_utc must be after start_utc")
        return self


class PadStatusIn(BaseModel):
    status: PadStatus


database_url = os.getenv("DATABASE_URL")
store = PostgresStore(database_url) if database_url else MemoryStore()

app = FastAPI(title="VertiOps pads-api", version=os.getenv("APP_VERSION", "dev"))
Instrumentator().instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)


@app.on_event("startup")
def startup() -> None:
    store.init()
    log.info("store ready: %s", type(store).__name__)


@app.get("/healthz", include_in_schema=False)
def healthz():
    # Liveness: the process is up. Never check dependencies here.
    return {"status": "ok"}


@app.get("/readyz", include_in_schema=False)
def readyz(response: Response):
    # Readiness: only take traffic if the database answers.
    if store.ping():
        return {"status": "ready"}
    response.status_code = 503
    return {"status": "not ready", "reason": "database unreachable"}


@app.get("/api/pads")
def list_pads():
    return store.list_pads()


@app.patch("/api/pads/{pad_id}")
def set_pad_status(pad_id: str, body: PadStatusIn):
    try:
        return store.set_pad_status(pad_id, body.status)
    except NotFound as e:
        raise HTTPException(404, str(e))


@app.get("/api/bookings")
def list_bookings():
    return store.list_bookings()


@app.post("/api/bookings", status_code=201)
def create_booking(body: BookingIn):
    try:
        booking = store.create_booking(body.pad_id, body.callsign.upper(), body.start_utc, body.end_utc)
    except NotFound as e:
        raise HTTPException(404, str(e))
    except PadClosed as e:
        raise HTTPException(422, str(e))
    except BookingClash as e:
        raise HTTPException(409, str(e))
    log.info("booking created pad=%s callsign=%s", body.pad_id, body.callsign)
    return booking


@app.delete("/api/bookings/{booking_id}", status_code=204)
def delete_booking(booking_id: int):
    try:
        store.delete_booking(booking_id)
    except NotFound as e:
        raise HTTPException(404, str(e))
