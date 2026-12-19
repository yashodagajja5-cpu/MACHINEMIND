import os
import re
import uuid
import logging
import sqlite3

from pathlib import Path
from datetime import datetime, timezone
from contextlib import contextmanager
from typing import Optional

from dotenv import load_dotenv

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ROOT.parent

load_dotenv(PROJECT_ROOT / ".env")

DB_PATH = Path(
    os.getenv(
        "MACHINEMIND_DB",
        str(PROJECT_ROOT / "machinemind.db")
    )
)

PRIVATE_BANK_PREFIX = "machinemind_factory_"
COLLECTIVE_BANK = "machinemind_collective"

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("machinemind")

from app.memory import MemoryService

app = FastAPI(
    title="MACHINEMIND",
    description="Collective industrial maintenance intelligence",
    version="1.0.0"
)

memory = MemoryService()


# --------------------------------------------------
# DATABASE
# --------------------------------------------------

def get_connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        str(DB_PATH),
        timeout=30
    )

    connection.row_factory = sqlite3.Row
    return connection


@contextmanager
def database():
    connection = get_connection()

    try:
        yield connection
        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


def init_db():
    with database() as conn:

        conn.execute("""
            CREATE TABLE IF NOT EXISTS incidents (
                id TEXT PRIMARY KEY,
                factory_id TEXT NOT NULL,
                machine_type TEXT NOT NULL,
                symptoms TEXT NOT NULL,
                context TEXT,
                outcome TEXT DEFAULT 'pending',
                actions_tried TEXT,
                outcome_notes TEXT,
                shared INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        incident_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(incidents)"
            ).fetchall()
        }

        if "actions_tried" not in incident_columns:

            if "actions" in incident_columns:
                conn.execute("""
                    ALTER TABLE incidents
                    RENAME COLUMN actions TO actions_tried
                """)

            else:
                conn.execute("""
                    ALTER TABLE incidents
                    ADD COLUMN actions_tried TEXT
                """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS shared_cases (
                id TEXT PRIMARY KEY,
                incident_id TEXT NOT NULL,
                machine_type TEXT NOT NULL,
                symptoms TEXT NOT NULL,
                outcome TEXT NOT NULL,
                actions TEXT,
                notes TEXT,
                approved INTEGER DEFAULT 0,
                retained INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_incidents_factory
            ON incidents(factory_id)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_incidents_created
            ON incidents(created_at)
        """)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------
# PYDANTIC MODELS
# --------------------------------------------------

class IncidentCreate(BaseModel):
    factory_id: str = Field(min_length=1, max_length=100)
    machine_type: str = Field(min_length=1, max_length=150)
    symptoms: str = Field(min_length=3, max_length=5000)
    context: str = Field(default="", max_length=5000)


class OutcomeUpdate(BaseModel):
    outcome: str
    actions: str = ""
    notes: str = ""


class ShareApproval(BaseModel):
    approved: bool = False


class SearchRequest(BaseModel):
    factory_id: str = Field(min_length=1, max_length=100)
    machine_type: str = Field(default="", max_length=150)
    symptoms: str = Field(default="", max_length=5000)
    query: str = Field(default="", max_length=5000)


# --------------------------------------------------
# HELPERS
# --------------------------------------------------

def private_bank_name(factory_id: str):

    safe_id = re.sub(
        r"[^a-zA-Z0-9_-]",
        "_",
        factory_id.strip()
    )

    return PRIVATE_BANK_PREFIX + safe_id.lower()


def clean_text(value: str) -> str:
    """
    Basic removal of obvious identifiers.
    This is NOT guaranteed anonymisation.
    Human review is required before sharing.
    """

    if not value:
        return ""

    value = re.sub(
        r"[\w\.-]+@[\w\.-]+\.\w+",
        "[EMAIL REDACTED]",
        value
    )

    value = re.sub(
        r"\b(?:\+?\d[\d\s().-]{7,}\d)\b",
        "[PHONE REDACTED]",
        value
    )

    value = re.sub(
        r"\b(?:factory|plant|site)\s*[A-Z0-9-]+\b",
        "[SITE REDACTED]",
        value,
        flags=re.IGNORECASE
    )

    return value.strip()


def row_to_dict(row):
    return dict(row) if row else None


def get_incident(incident_id: str):

    with database() as conn:
        row = conn.execute(
            """
            SELECT *,
                   actions_tried AS actions
            FROM incidents
            WHERE id = ?
            """,
            (incident_id,)
        ).fetchone()

    return row_to_dict(row)


async def ensure_collective_bank():

    if not memory.client:
        logger.warning(
            "Hindsight is not configured. "
            "Local database mode only."
        )
        return

    try:

        await memory.client.acreate_bank(
            bank_id=COLLECTIVE_BANK,
            name="MACHINEMIND Collective Intelligence"
        )

        logger.info("Collective Hindsight bank is ready.")

    except Exception as exc:

        message = str(exc).lower()

        if "already exists" in message or "409" in message:
            logger.info("Collective bank already exists.")

        else:
            logger.warning(
                "Could not create collective bank: %s",
                exc
            )


# --------------------------------------------------
# STARTUP
# --------------------------------------------------

@app.on_event("startup")
async def startup():

    init_db()
    await ensure_collective_bank()


# --------------------------------------------------
# HEALTH
# --------------------------------------------------

@app.get("/api/health")
async def health():

    return {
        "status": "running",
        "project": "MACHINEMIND",
        "database": str(DB_PATH),
        "hindsight_configured": bool(memory.client)
    }


# --------------------------------------------------
# CREATE INCIDENT
# --------------------------------------------------

@app.post("/api/incidents")
async def create_incident(data: IncidentCreate):

    incident_id = str(uuid.uuid4())
    timestamp = utc_now()

    with database() as conn:

        conn.execute("""
            INSERT INTO incidents (
                id,
                factory_id,
                machine_type,
                symptoms,
                context,
                outcome,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
        """, (
            incident_id,
            data.factory_id.strip(),
            data.machine_type.strip(),
            data.symptoms.strip(),
            data.context.strip(),
            timestamp,
            timestamp
        ))

    retained = False
    retain_error = None

    if memory.client:

        try:

            bank_id = private_bank_name(data.factory_id)

            content = f"""
MACHINEMIND INCIDENT RECORD

Incident ID: {incident_id}
Factory ID: {data.factory_id}
Machine type: {data.machine_type}
Symptoms: {data.symptoms}
Context: {data.context}

Current outcome: PENDING
This incident has not yet been verified or resolved.
"""

            await memory.client.aretain(
                bank_id=bank_id,
                content=content,
                context=f"Private maintenance incident {incident_id}"
            )

            retained = True

        except Exception as exc:

            retain_error = str(exc)
            logger.exception("Incident Hindsight retain failed.")

    return {
        "success": True,
        "incident_id": incident_id,
        "incident": get_incident(incident_id),
        "hindsight_retained": retained,
        "hindsight_error": retain_error
    }


# --------------------------------------------------
# UPDATE INCIDENT OUTCOME
# --------------------------------------------------

@app.patch("/api/incidents/{incident_id}/outcome")
async def update_outcome(
    incident_id: str,
    data: OutcomeUpdate
):

    allowed_outcomes = {
        "worked",
        "failed",
        "inconclusive",
        "pending"
    }

    outcome = data.outcome.strip().lower()

    if outcome not in allowed_outcomes:
        raise HTTPException(
            status_code=400,
            detail="Invalid outcome value."
        )

    incident = get_incident(incident_id)

    if not incident:
        raise HTTPException(
            status_code=404,
            detail="Incident not found."
        )

    timestamp = utc_now()

    with database() as conn:

        conn.execute("""
            UPDATE incidents
            SET outcome = ?,
                actions_tried = ?,
                outcome_notes = ?,
                updated_at = ?
            WHERE id = ?
        """, (
            outcome,
            data.actions.strip(),
            data.notes.strip(),
            timestamp,
            incident_id
        ))

    retained = False
    retain_error = None

    if memory.client:

        try:

            bank_id = private_bank_name(
                incident["factory_id"]
            )

            content = f"""
MACHINEMIND OUTCOME RECORD

Incident ID: {incident_id}
Factory ID: {incident["factory_id"]}
Machine type: {incident["machine_type"]}
Original symptoms: {incident["symptoms"]}

Recorded outcome: {outcome}
Recorded actions: {data.actions}
Technician notes: {data.notes}

Important:
This outcome is recorded for this exact incident ID.
Do not treat an inconclusive or pending outcome as a successful repair.
Do not infer that recorded actions are universally applicable.
"""

            await memory.client.aretain(
                bank_id=bank_id,
                content=content,
                context=f"Outcome record for incident {incident_id}"
            )

            retained = True

        except Exception as exc:

            retain_error = str(exc)
            logger.exception("Outcome Hindsight retain failed.")

    return {
        "success": True,
        "incident": get_incident(incident_id),
        "hindsight_retained": retained,
        "hindsight_error": retain_error
    }


# --------------------------------------------------
# SHARE APPROVED CASE
# --------------------------------------------------

@app.post("/api/incidents/{incident_id}/share")
async def share_incident(
    incident_id: str,
    approval: ShareApproval
):

    incident = get_incident(incident_id)

    if not incident:
        raise HTTPException(
            status_code=404,
            detail="Incident not found."
        )

    if not approval.approved:
        raise HTTPException(
            status_code=400,
            detail="Explicit approval is required."
        )

    # Only cases recorded as worked can be shared.
    if incident["outcome"] != "worked":
        raise HTTPException(
            status_code=400,
            detail=(
                "Only cases with a recorded worked outcome "
                "can be shared as successful maintenance knowledge."
            )
        )

    safe_symptoms = clean_text(incident["symptoms"])
    safe_actions = clean_text(incident["actions"] or "")
    safe_notes = clean_text(incident["outcome_notes"] or "")

    shared_id = str(uuid.uuid4())
    timestamp = utc_now()

    with database() as conn:

        conn.execute("""
            INSERT INTO shared_cases (
                id,
                incident_id,
                machine_type,
                symptoms,
                outcome,
                actions,
                notes,
                approved,
                retained,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, ?)
        """, (
            shared_id,
            incident_id,
            incident["machine_type"],
            safe_symptoms,
            incident["outcome"],
            safe_actions,
            safe_notes,
            timestamp
        ))

    if not memory.client:

        return {
            "success": False,
            "approved": True,
            "retained": False,
            "message": (
                "Approval saved locally, but Hindsight "
                "is not configured."
            )
        }

    try:

        content = f"""
MACHINEMIND APPROVED COLLECTIVE CASE

Shared case ID: {shared_id}
Machine type: {incident["machine_type"]}
Symptoms: {safe_symptoms}
Recorded outcome: {incident["outcome"]}
Recorded actions: {safe_actions}
Technician notes: {safe_notes}

This case was explicitly approved for collective learning.
It is historical evidence, not an automatic repair instruction.
A qualified technician must independently assess every new case.
"""

        await memory.client.aretain(
            bank_id=COLLECTIVE_BANK,
            content=content,
            context=f"Approved collective case {shared_id}"
        )

        with database() as conn:

            conn.execute("""
                UPDATE shared_cases
                SET retained = 1
                WHERE id = ?
            """, (shared_id,))

            conn.execute("""
                UPDATE incidents
                SET shared = 1,
                    updated_at = ?
                WHERE id = ?
            """, (utc_now(), incident_id))

        return {
            "success": True,
            "approved": True,
            "retained": True,
            "shared_case_id": shared_id
        }

    except Exception as exc:

        logger.exception("Collective retain failed.")

        return {
            "success": False,
            "approved": True,
            "retained": False,
            "shared_case_id": shared_id,
            "error": str(exc),
            "message": (
                "Approval was saved, but collective memory "
                "retention failed. Retry is required."
            )
        }


# --------------------------------------------------
# SEARCH MEMORY
# --------------------------------------------------

@app.post("/api/search")
async def search_memory(data: SearchRequest):

    if not memory.client:
        raise HTTPException(
            status_code=503,
            detail="Hindsight is not configured."
        )

    query = data.query.strip()

    if not query:
        query = (
            f"Machine type: {data.machine_type}. "
            f"Symptoms: {data.symptoms}"
        )

    if not query.strip():
        raise HTTPException(
            status_code=400,
            detail="Enter symptoms or a search query."
        )

    private_results = []
    collective_results = []
    errors = []

    # Private factory memory
    try:

        private_response = await memory.client.arecall(
            bank_id=private_bank_name(data.factory_id),
            query=query,
            budget="mid"
        )

        private_results = private_response.results or []

    except Exception as exc:

        logger.exception("Private memory recall failed.")
        errors.append(f"Private memory: {str(exc)}")

    # Approved collective memory
    try:

        collective_response = await memory.client.arecall(
            bank_id=COLLECTIVE_BANK,
            query=query,
            budget="mid"
        )

        collective_results = collective_response.results or []

    except Exception as exc:

        logger.exception("Collective memory recall failed.")
        errors.append(f"Collective memory: {str(exc)}")

    # SQLite is authoritative for current incident status.
    with database() as conn:

        recent_rows = conn.execute("""
            SELECT
                id,
                factory_id,
                machine_type,
                symptoms,
                outcome,
                actions_tried AS actions,
                outcome_notes,
                shared,
                created_at,
                updated_at
            FROM incidents
            WHERE factory_id = ?
            ORDER BY created_at DESC
            LIMIT 30
        """, (data.factory_id,)).fetchall()

    local_incidents = [
        row_to_dict(row)
        for row in recent_rows
    ]

    return {
        "success": True,
        "query": query,
        "private_memory": private_results,
        "collective_memory": collective_results,
        "local_incidents": local_incidents,

        "memory_sources": {
            "private_bank": private_bank_name(data.factory_id),
            "collective_bank": COLLECTIVE_BANK
        },

        "important_note": (
            "Hindsight recall is semantic historical context. "
            "SQLite incident records show the authoritative "
            "recorded status. Similar cases are not proof of "
            "the same root cause or a guaranteed repair."
        ),

        "errors": errors
    }


# --------------------------------------------------
# LIST INCIDENTS
# --------------------------------------------------

@app.get("/api/incidents")
async def list_incidents(
    factory_id: Optional[str] = None,
    limit: int = 50
):

    limit = max(1, min(limit, 200))

    with database() as conn:

        if factory_id:

            rows = conn.execute("""
                SELECT *,
                       actions_tried AS actions
                FROM incidents
                WHERE factory_id = ?
                ORDER BY created_at DESC
                LIMIT ?
            """, (factory_id, limit)).fetchall()

        else:

            rows = conn.execute("""
                SELECT *,
                       actions_tried AS actions
                FROM incidents
                ORDER BY created_at DESC
                LIMIT ?
            """, (limit,)).fetchall()

    return {
        "success": True,
        "incidents": [
            row_to_dict(row)
            for row in rows
        ]
    }


# --------------------------------------------------
# GET ONE INCIDENT
# --------------------------------------------------

@app.get("/api/incidents/{incident_id}")
async def get_one_incident(incident_id: str):

    incident = get_incident(incident_id)

    if not incident:
        raise HTTPException(
            status_code=404,
            detail="Incident not found."
        )

    return {
        "success": True,
        "incident": incident
    }


# --------------------------------------------------
# COLLECTIVE CASE STATUS
# --------------------------------------------------

@app.get("/api/shared-cases")
async def list_shared_cases():

    with database() as conn:

        rows = conn.execute("""
            SELECT *
            FROM shared_cases
            ORDER BY created_at DESC
            LIMIT 100
        """).fetchall()

    return {
        "success": True,
        "shared_cases": [
            row_to_dict(row)
            for row in rows
        ]
    }


# --------------------------------------------------
# DEMO SEED
# --------------------------------------------------

@app.post("/api/demo-seed")
async def demo_seed():

    demo_id = str(uuid.uuid4())
    timestamp = utc_now()

    with database() as conn:

        existing = conn.execute("""
            SELECT id
            FROM incidents
            WHERE factory_id = ?
            AND symptoms = ?
        """, (
            "Factory B Demo",
            "Synthetic example: unusual vibration"
        )).fetchone()

        if existing:

            return {
                "success": True,
                "message": "Demo incident already exists.",
                "incident_id": existing["id"]
            }

        conn.execute("""
            INSERT INTO incidents (
                id,
                factory_id,
                machine_type,
                symptoms,
                context,
                outcome,
                actions_tried,
                outcome_notes,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            demo_id,
            "Factory B Demo",
            "Industrial Air Compressor",
            "Synthetic example: unusual vibration",
            "Synthetic demo case. Not real equipment data.",
            "inconclusive",
            "No verified repair action recorded.",
            "Synthetic demonstration only. Requires technician assessment.",
            timestamp,
            timestamp
        ))

    return {
        "success": True,
        "incident_id": demo_id,
        "message": "Synthetic demo incident created."
    }


# --------------------------------------------------
# FRONTEND
# --------------------------------------------------

@app.get("/", response_class=HTMLResponse)
async def dashboard():

    index_file = ROOT / "static" / "index.html"

    if index_file.exists():
        return index_file.read_text(encoding="utf-8")

    return """
    <html>
        <head>
            <title>MACHINEMIND</title>
        </head>
        <body>
            <h1>MACHINEMIND API is running</h1>
            <p>Frontend file not found.</p>
            <p>Open <a href="/docs">API documentation</a>.</p>
        </body>
    </html>
    """


# --------------------------------------------------
# STATIC FILES
# --------------------------------------------------

STATIC_DIR = ROOT / "static"

if STATIC_DIR.exists():

    app.mount(
        "/static",
        StaticFiles(directory=str(STATIC_DIR)),
        name="static"
    )