from __future__ import annotations

import math
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "cab_radar.db"

app = FastAPI(title="Cab Radar MVP", version="0.1.0")
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@contextmanager
def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with get_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS drivers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                email TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS zones (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                center_lat REAL NOT NULL,
                center_lng REAL NOT NULL,
                radius_m INTEGER NOT NULL DEFAULT 800,
                base_score INTEGER NOT NULL DEFAULT 40,
                current_score INTEGER NOT NULL DEFAULT 40,
                trend TEXT NOT NULL DEFAULT 'steady',
                reason TEXT NOT NULL DEFAULT 'Base score only',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS driver_signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                driver_name TEXT,
                driver_email TEXT,
                zone_id INTEGER NOT NULL,
                signal_type TEXT NOT NULL,
                lat REAL NOT NULL,
                lng REAL NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(zone_id) REFERENCES zones(id)
            );
            """
        )

        existing = conn.execute("SELECT COUNT(*) AS c FROM zones").fetchone()["c"]
        if existing == 0:
            now = utc_now_iso()
            zones = [
                ("Soho", 51.5138, -0.1310, 900, 62, 62, "steady", "Nightlife and central demand", now),
                ("Covent Garden", 51.5129, -0.1230, 850, 60, 60, "steady", "Theatres and restaurants", now),
                ("Paddington", 51.5154, -0.1755, 1000, 56, 56, "steady", "Station and hotel traffic", now),
                ("King's Cross", 51.5319, -0.1236, 1000, 55, 55, "steady", "Rail hub demand", now),
                ("Liverpool Street", 51.5178, -0.0823, 950, 57, 57, "steady", "Station and city flows", now),
                ("Waterloo", 51.5036, -0.1143, 950, 58, 58, "steady", "Station and South Bank demand", now),
                ("Victoria", 51.4965, -0.1447, 950, 54, 54, "steady", "Station and hotel traffic", now),
                ("Shoreditch", 51.5260, -0.0786, 1000, 52, 52, "steady", "Evening leisure demand", now),
                ("Canary Wharf", 51.5054, -0.0235, 1100, 48, 48, "steady", "Business district demand", now),
                ("Heathrow Approach", 51.4700, -0.4543, 1800, 59, 59, "steady", "Airport-related journeys", now),
            ]
            conn.executemany(
                """
                INSERT INTO zones
                (name, center_lat, center_lng, radius_m, base_score, current_score, trend, reason, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                zones,
            )


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def time_adjustment(zone_name: str, now: datetime) -> int:
    hour = now.hour
    weekday = now.weekday()

    nightlife = {"Soho", "Covent Garden", "Shoreditch"}
    stations = {"Paddington", "King's Cross", "Liverpool Street", "Waterloo", "Victoria"}
    business = {"Canary Wharf"}
    airport = {"Heathrow Approach"}

    adj = 0
    if zone_name in nightlife:
        if 18 <= hour <= 23:
            adj += 10
        if hour >= 23 or hour <= 2:
            adj += 16
        if 3 <= hour <= 6:
            adj -= 8
    if zone_name in stations:
        if 7 <= hour <= 10:
            adj += 12
        if 16 <= hour <= 20:
            adj += 10
        if 0 <= hour <= 5:
            adj -= 6
    if zone_name in business:
        if weekday < 5 and 7 <= hour <= 10:
            adj += 12
        elif weekday < 5 and 16 <= hour <= 19:
            adj += 8
        elif weekday >= 5:
            adj -= 8
    if zone_name in airport:
        if 5 <= hour <= 9:
            adj += 8
        if 16 <= hour <= 22:
            adj += 8
    return adj


def signal_weight(signal_type: str, age_minutes: float) -> float:
    if age_minutes > 60:
        return 0.0
    if age_minutes <= 10:
        decay = 1.0
    elif age_minutes <= 20:
        decay = 0.7
    elif age_minutes <= 30:
        decay = 0.4
    else:
        decay = 0.15
    base = {
        "picked_up_fare": 10,
        "no_fares_here": -8,
        "rank_full": -10,
        "rank_empty": 6,
    }[signal_type]
    return base * decay


def zone_trend(delta: float) -> str:
    if delta >= 6:
        return "rising"
    if delta <= -6:
        return "falling"
    return "steady"


def build_reason(time_adj: int, signals: list[sqlite3.Row]) -> str:
    counts = {"picked_up_fare": 0, "no_fares_here": 0, "rank_full": 0, "rank_empty": 0}
    for s in signals:
        counts[s["signal_type"]] += 1
    parts: list[str] = []
    if time_adj > 0:
        parts.append("time-of-day uplift")
    elif time_adj < 0:
        parts.append("weaker time-of-day period")
    if counts["picked_up_fare"]:
        parts.append(f"{counts['picked_up_fare']} recent pickups")
    if counts["no_fares_here"]:
        parts.append(f"{counts['no_fares_here']} no-fare reports")
    if counts["rank_full"]:
        parts.append(f"{counts['rank_full']} rank-full reports")
    if counts["rank_empty"]:
        parts.append(f"{counts['rank_empty']} rank-empty reports")
    return ", ".join(parts) if parts else "Base score only"


def all_zones(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM zones ORDER BY name").fetchall()


def nearest_zone(conn: sqlite3.Connection, lat: float, lng: float) -> sqlite3.Row:
    zones = all_zones(conn)
    if not zones:
        raise HTTPException(status_code=500, detail="No zones available")
    return min(zones, key=lambda z: haversine_m(lat, lng, z["center_lat"], z["center_lng"]))


def recalc_zone(conn: sqlite3.Connection, zone_id: int) -> dict[str, Any]:
    zone = conn.execute("SELECT * FROM zones WHERE id = ?", (zone_id,)).fetchone()
    if zone is None:
        raise HTTPException(status_code=404, detail="Zone not found")

    now = datetime.now(timezone.utc)
    since = (now - timedelta(minutes=60)).isoformat()
    signals = conn.execute(
        "SELECT * FROM driver_signals WHERE zone_id = ? AND created_at >= ? ORDER BY created_at DESC",
        (zone_id, since),
    ).fetchall()

    weighted = 0.0
    for s in signals:
        created = datetime.fromisoformat(s["created_at"])
        age_minutes = (now - created).total_seconds() / 60.0
        weighted += signal_weight(s["signal_type"], age_minutes)

    t_adj = time_adjustment(zone["name"], now)
    new_score = max(0, min(100, int(round(zone["base_score"] + t_adj + weighted))))
    trend = zone_trend(new_score - zone["current_score"])
    reason = build_reason(t_adj, signals)
    updated_at = utc_now_iso()

    conn.execute(
        "UPDATE zones SET current_score = ?, trend = ?, reason = ?, updated_at = ? WHERE id = ?",
        (new_score, trend, reason, updated_at, zone_id),
    )
    zone = conn.execute("SELECT * FROM zones WHERE id = ?", (zone_id,)).fetchone()
    return dict(zone)


def recalc_all(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [recalc_zone(conn, z["id"]) for z in all_zones(conn)]


def serialize_signal(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "driver_name": row["driver_name"],
        "driver_email": row["driver_email"],
        "zone_id": row["zone_id"],
        "signal_type": row["signal_type"],
        "lat": row["lat"],
        "lng": row["lng"],
        "created_at": row["created_at"],
    }


class SignalIn(BaseModel):
    driver_name: str | None = None
    driver_email: str | None = None
    signal_type: str = Field(pattern="^(picked_up_fare|no_fares_here|rank_full|rank_empty)$")
    lat: float
    lng: float


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/zones")
def get_zones() -> dict[str, Any]:
    with get_db() as conn:
        zones = recalc_all(conn)
        return {"zones": zones}


@app.get("/api/best-zone")
def get_best_zone() -> dict[str, Any]:
    with get_db() as conn:
        zones = recalc_all(conn)
        best = max(zones, key=lambda z: z["current_score"])
        return {"zone": best}


@app.get("/api/activity")
def get_activity(limit: int = 20) -> dict[str, Any]:
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT ds.*, z.name AS zone_name
            FROM driver_signals ds
            JOIN zones z ON z.id = ds.zone_id
            ORDER BY ds.created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        activity = []
        for row in rows:
            item = serialize_signal(row)
            item["zone_name"] = row["zone_name"]
            activity.append(item)
        return {"activity": activity}


@app.post("/api/signal")
def post_signal(payload: SignalIn) -> dict[str, Any]:
    with get_db() as conn:
        zone = nearest_zone(conn, payload.lat, payload.lng)
        created_at = utc_now_iso()
        cur = conn.execute(
            """
            INSERT INTO driver_signals
            (driver_name, driver_email, zone_id, signal_type, lat, lng, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.driver_name,
                payload.driver_email,
                zone["id"],
                payload.signal_type,
                payload.lat,
                payload.lng,
                created_at,
            ),
        )
        updated_zone = recalc_zone(conn, zone["id"])
        signal = conn.execute("SELECT * FROM driver_signals WHERE id = ?", (cur.lastrowid,)).fetchone()
        return {
            "message": "Signal recorded",
            "zone": updated_zone,
            "signal": serialize_signal(signal),
        }
