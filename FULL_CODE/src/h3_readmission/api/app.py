"""FastAPI v1 application factory for ZENITH'26 HC-03 Care Coordination Platform."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pandas as pd
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from h3_readmission.api.auth import (
    ROLE_PERMISSIONS,
    authenticate_user,
    create_access_token,
    get_current_user,
    get_signing_secret,
    require_permission,
)
from h3_readmission.api.schemas import (
    ConfigUpdateRequest,
    DemoResetRequest,
    HospitalApiDischargesRequest,
    ImpactSimulationRequest,
    InterventionActionRequest,
    LoginRequest,
    LoginResponse,
    PdfBatchConfirmRequest,
    PdfConfirmRequest,
    PostDischargeOutcomeRequest,
    ShadowRetrainRequest,
    SingleEncounterInput,
    SinglePatientRegisterRequest,
    WorklistApproveRequest,
    WorklistGenerateRequest,
)
from h3_readmission.api.service import H3ApplicationService
from h3_readmission.api.storage import ConflictError
from h3_readmission.workspace_help import answer_workspace_question

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB limit for CSV / Excel onboarding
MAX_UPLOAD_ROWS = 2000


class ImportedOutcome(PostDischargeOutcomeRequest):
    encounter_id: str = Field(min_length=1, max_length=150)


class OutcomeBatchRequest(BaseModel):
    outcomes: list[ImportedOutcome] = Field(min_length=1, max_length=250)


class WorkspaceHelpRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)


def parse_column_mapping(value: str | None) -> dict[str, str | None] | None:
    if not value:
        return None
    try:
        mapping = json.loads(value)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid column_mapping JSON.") from exc
    if mapping is None:
        return None
    if not isinstance(mapping, dict) or any(
        destination is not None and not isinstance(destination, str) for destination in mapping.values()
    ):
        raise HTTPException(status_code=400, detail="column_mapping must be an object with string or null values.")
    return mapping


def configured_cors_origins() -> list[str]:
    origins = [origin.strip() for origin in os.environ.get("H3_CORS_ORIGINS", "").split(",") if origin.strip()]
    for origin in origins:
        parsed = urlsplit(origin)
        local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not parsed.hostname or parsed.username is not None or "*" in origin
            or parsed.path or parsed.query or parsed.fragment
            or (parsed.scheme != "https" and not local_http)
        ):
            raise ValueError("H3_CORS_ORIGINS requires explicit HTTPS or loopback HTTP origins.")
    return list(dict.fromkeys(origins))


def create_app(db_path: Path | None = None) -> FastAPI:
    get_signing_secret()
    origins = configured_cors_origins()
    env_db = os.environ.get("H3_DB_PATH")
    resolved_db = db_path or (Path(env_db) if env_db else None)
    service = H3ApplicationService(db_path=resolved_db)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        service.initialize()
        app.state.service = service
        interval = max(1, int(os.environ.get("H3_OUTCOME_TRAINING_INTERVAL_SECONDS", "30")))
        stop_training = threading.Event()

        def train_outcomes() -> None:
            while not stop_training.is_set():
                try:
                    service.train_due_outcomes()
                except Exception:
                    logging.getLogger(__name__).exception("Automatic shadow training failed; queued outcomes will be retried.")
                stop_training.wait(interval)

        worker = threading.Thread(target=train_outcomes, name="outcome-training", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop_training.set()
            await asyncio.to_thread(worker.join)

    app = FastAPI(
        title="ZENITH'26 HC-03 — Readmission Risk & Care Coordination API",
        version="1.1.0",
        description="Offline and cloud-compatible clinical decision-support API backed by calibrated CatBoost model h3_prod_v1.1.0.",
        lifespan=lifespan,
        debug=False,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    rate_limit_enabled = os.environ.get("H3_RATE_LIMIT_ENABLED", "1").strip().lower() not in ("0", "false", "no")
    auth_rpm = int(os.environ.get("H3_AUTH_RATE_LIMIT_PER_MIN", "30"))
    api_rpm = int(os.environ.get("H3_API_RATE_LIMIT_PER_MIN", "600"))
    _rate_lock = threading.Lock()
    _rate_buckets: dict[str, deque[float]] = defaultdict(deque)

    @app.middleware("http")
    async def security_headers_and_rate_limit(request: Request, call_next):
        if rate_limit_enabled:
            client_ip = request.client.host if request.client else "unknown"
            path = request.url.path
            is_auth = path.startswith("/api/v1/auth/")
            limit = auth_rpm if is_auth else api_rpm
            bucket_key = f"{client_ip}:{'auth' if is_auth else 'api'}"
            now = time.monotonic()
            with _rate_lock:
                dq = _rate_buckets[bucket_key]
                while dq and (now - dq[0]) > 60.0:
                    dq.popleft()
                if len(dq) >= limit:
                    return JSONResponse(
                        status_code=429,
                        content={"error": "rate_limit_exceeded", "detail": "Too many requests; retry shortly."},
                    )
                dq.append(now)

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        fwd_proto = request.headers.get("x-forwarded-proto", "").lower()
        if request.url.scheme == "https" or fwd_proto == "https":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    @app.exception_handler(KeyError)
    async def key_error_handler(_: Request, exc: KeyError):
        return JSONResponse(status_code=404, content={"error": "not_found", "detail": str(exc)})

    @app.exception_handler(ConflictError)
    async def conflict_handler(_: Request, exc: ConflictError):
        return JSONResponse(status_code=409, content={"error": "conflict", "detail": str(exc)})

    @app.exception_handler(ValueError)
    async def value_error_handler(_: Request, exc: ValueError):
        return JSONResponse(status_code=400, content={"error": "bad_request", "detail": str(exc)})

    def get_svc() -> H3ApplicationService:
        if not service.ready:
            service.initialize()
        return service

    # ---------------------------- Health & Auth ----------------------------
    @app.get("/api/v1/health", tags=["Health"])
    def health(svc: H3ApplicationService = Depends(get_svc)) -> dict[str, Any]:
        return {"status": "ok", "local_demo_mode_enabled": False, **svc.startup_stats}

    @app.get("/api/v1/health/ready", tags=["Health"])
    def readiness(svc: H3ApplicationService = Depends(get_svc)) -> dict[str, Any]:
        if not svc.ready or svc.engine is None or svc._count_indexed() < 1:
            raise HTTPException(status_code=503, detail="Service initializing or model/database not ready.")
        with svc.db._connect() as conn:
            conn.execute("SELECT 1").fetchone()
        return {
            "status": "ready",
            "model_version": svc.engine.version,
            "model_sha256": svc.engine.manifest.get("artifact_sha256"),
            "indexed_encounters": svc._count_indexed(),
        }

    @app.get("/api/v1/public/summary", tags=["Public"])
    def public_summary(svc: H3ApplicationService = Depends(get_svc)) -> dict[str, Any]:
        return svc.get_public_summary()

    @app.post("/api/v1/auth/login", response_model=LoginResponse, tags=["Auth"])
    def login(body: LoginRequest) -> LoginResponse:
        if not body.password:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Password is required for authentication.")
        user = authenticate_user(body.username, body.password)
        if not user:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password.")
        token = create_access_token(user)
        return LoginResponse(
            access_token=token,
            username=user.username,
            display_name=user.display_name,
            role=user.role,
            permissions=sorted(ROLE_PERMISSIONS.get(user.role, set())),
        )

    @app.post("/api/v1/auth/demo-login", include_in_schema=False)
    def demo_login_disabled() -> None:
        raise HTTPException(status_code=403, detail="Sign in with an assigned staff password.")

    @app.get("/api/v1/auth/me", tags=["Auth"])
    def me(user: dict = Depends(get_current_user)) -> dict[str, Any]:
        return user

    # ---------------------------- Dashboard & Weeks ----------------------------
    @app.get("/api/v1/weeks", tags=["Weeks"])
    def list_weeks(_: dict = Depends(require_permission("read")), svc: H3ApplicationService = Depends(get_svc)) -> dict[str, Any]:
        return {"weeks": svc.list_weeks()}

    @app.get("/api/v1/dashboard", tags=["Dashboard"])
    def dashboard(
        week: str | None = Query(None),
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.get_dashboard(discharge_week_start=week)

    # ---------------------------- Patients & Explanations ----------------------------
    @app.get("/api/v1/patients", tags=["Patients"])
    def list_patients(
        page: int = Query(1, ge=1),
        page_size: int = Query(25, ge=1, le=200),
        search: str | None = None,
        week: str | None = None,
        department: str | None = None,
        min_risk: float | None = Query(None, ge=0.0, le=1.0),
        max_risk: float | None = Query(None, ge=0.0, le=1.0),
        risk_band: str | None = Query(None, pattern="^(high|moderate|low)$"),
        intervention_type: str | None = None,
        review_status: str | None = None,
        assigned_staff: str | None = None,
        sort_desc: bool = True,
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.query_patients(
            page=page, page_size=page_size, search=search, week=week, department=department,
            min_risk=min_risk, max_risk=max_risk, risk_band=risk_band,
            intervention_type=intervention_type, review_status=review_status,
            assigned_staff=assigned_staff, sort_desc=sort_desc,
        )

    @app.get("/api/v1/patients/registry", tags=["Patients"])
    def patient_registry(
        page: int = Query(1, ge=1),
        page_size: int = Query(25, ge=1, le=200),
        search: str | None = None,
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.query_patient_registry(search=search, page=page, page_size=page_size)

    @app.get("/api/v1/patients/registry/{entity_patient_id}/encounters", tags=["Patients"])
    def patient_encounters(
        entity_patient_id: str,
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.get_patient_encounters(entity_patient_id)

    @app.get("/api/v1/patients/{encounter_id}", tags=["Patients"])
    def patient_detail(
        encounter_id: str,
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.get_patient_detail(encounter_id)

    @app.get("/api/v1/patients/{encounter_id}/documents", tags=["Documents & PDF Onboarding"])
    def patient_documents(
        encounter_id: str,
        _: dict = Depends(require_permission("documents:read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.list_encounter_documents(encounter_id)

    @app.get("/api/v1/patients/{encounter_id}/explanation", tags=["Explanations"])
    def patient_explanation(
        encounter_id: str,
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.get_patient_explanation(encounter_id)

    # ---------------------------- Predictions ----------------------------
    @app.post("/api/v1/predictions/single", tags=["Predictions"])
    def predict_single(
        body: SingleEncounterInput,
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.predict_single_encounter(body.model_dump())

    @app.post("/api/v1/predictions/upload", tags=["Predictions"])
    async def predict_upload(
        file: UploadFile = File(...),
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        raw_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Uploaded dataset exceeds 5 MB limit.")
        try:
            fname = (file.filename or "upload.csv").lower()
            if fname.endswith((".xlsx", ".xlsm")):
                from h3_readmission.onboarding import format_and_validate_upload, parse_tabular_upload

                raw_df = parse_tabular_upload(raw_bytes, file.filename or "upload.xlsx")
                fmt = format_and_validate_upload(raw_df, normalizer=svc.engine.normalizer if svc.engine else None)
                if fmt["valid_count"] == 0:
                    raise ValueError("No valid rows in uploaded workbook.")
                df = fmt["formatted_df"]
            else:
                df = pd.read_csv(io.BytesIO(raw_bytes), dtype={"encounter_id": str, "patient_id": str})
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid CSV/Excel format: {exc}") from exc
        if len(df) == 0 or len(df) > MAX_UPLOAD_ROWS:
            raise HTTPException(status_code=400, detail=f"Dataset must contain 1..{MAX_UPLOAD_ROWS} synthetic rows.")
        return svc.predict_batch_records(df)

    # ---------------------------- Hospital Data Onboarding & HIS Integration ----------------------------
    @app.get("/api/v1/onboarding/template.csv", tags=["Onboarding"])
    def download_template_csv(_: dict = Depends(require_permission("read"))) -> Response:
        from h3_readmission.onboarding import generate_onboarding_template_csv

        return Response(
            content=generate_onboarding_template_csv(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="hc03_discharge_onboarding_template.csv"'},
        )

    @app.get("/api/v1/onboarding/template.xlsx", tags=["Onboarding"])
    def download_template_xlsx(_: dict = Depends(require_permission("read"))) -> Response:
        from h3_readmission.onboarding import generate_onboarding_template_xlsx

        return Response(
            content=generate_onboarding_template_xlsx(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="hc03_discharge_onboarding_template.xlsx"'},
        )

    @app.post("/api/v1/onboarding/register", tags=["Onboarding"])
    def register_single_patient(
        body: SinglePatientRegisterRequest,
        user: dict = Depends(require_permission("onboarding:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.register_single_patient(body.model_dump(), actor=user["sub"], actor_role=user["role"])

    @app.post("/api/v1/onboarding/preview", tags=["Onboarding"])
    async def preview_bulk_onboarding(
        file: UploadFile = File(...),
        column_mapping: str | None = Form(None),
        _: dict = Depends(require_permission("onboarding:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        raw_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Uploaded dataset exceeds 5 MB limit.")
        parsed_map = parse_column_mapping(column_mapping)
        return svc.preview_onboarding_upload(raw_bytes, file.filename or "upload.csv", column_mapping=parsed_map)

    @app.post("/api/v1/onboarding/commit", tags=["Onboarding"])
    async def commit_bulk_onboarding(
        file: UploadFile = File(...),
        column_mapping: str | None = Form(None),
        skip_invalid: bool = Form(True),
        target_discharge_date: str | None = Form(None),
        user: dict = Depends(require_permission("onboarding:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        raw_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Uploaded dataset exceeds 5 MB limit.")
        parsed_map = parse_column_mapping(column_mapping)
        return svc.commit_onboarding_upload(
            raw_bytes,
            file.filename or "upload.csv",
            column_mapping=parsed_map,
            skip_invalid=skip_invalid,
            target_discharge_date=target_discharge_date,
            source_pathway="bulk_import",
            actor=user["sub"],
            actor_role=user["role"],
        )

    @app.get("/api/v1/onboarding/batches", tags=["Onboarding"])
    def list_onboarding_batches(
        limit: int = Query(25, ge=1, le=100),
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return {"items": svc.list_onboarding_batches(limit=limit)}

    @app.get("/api/v1/onboarding/export.json", tags=["Onboarding"])
    def export_onboarded_json(
        week: str | None = None,
        batch_id: str | None = None,
        source_pathway: str | None = None,
        limit: int = Query(500, ge=1, le=2000),
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.export_onboarded_json(
            week=week,
            batch_id=batch_id,
            source_pathway=source_pathway,
            limit=limit,
        )

    @app.post("/api/v1/onboarding/pdf/extract", tags=["Documents & PDF Onboarding"])
    @app.post("/api/v1/documents/extract", tags=["Documents & PDF Onboarding"])
    async def extract_pdf_documents(
        files: list[UploadFile] = File(...),
        document_types: str | None = Form(None),
        patient_id: str | None = Form(None),
        encounter_id: str | None = Form(None),
        user: dict = Depends(require_permission("documents:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        from h3_readmission.pdf_ingestion import MAX_PDF_BATCH_BYTES, MAX_PDF_FILE_BYTES, MAX_PDF_FILES

        if len(files) > MAX_PDF_FILES:
            raise HTTPException(status_code=400, detail=f"Maximum {MAX_PDF_FILES} PDF files allowed per draft.")
        parsed_types: list[str] = []
        if document_types:
            raw_dt = document_types.strip()
            if raw_dt.startswith("["):
                try:
                    loaded = json.loads(raw_dt)
                    parsed_types = [str(x) for x in loaded] if isinstance(loaded, list) else []
                except json.JSONDecodeError as exc:
                    raise HTTPException(status_code=400, detail=f"Invalid document_types JSON: {exc}") from exc
            else:
                parsed_types = [t.strip() for t in raw_dt.split(",") if t.strip()]

        payloads: list[tuple[str, bytes, str]] = []
        total_bytes = 0
        for idx, f in enumerate(files):
            remaining_bytes = MAX_PDF_BATCH_BYTES - total_bytes
            raw = await f.read(min(MAX_PDF_FILE_BYTES, remaining_bytes) + 1)
            if len(raw) > MAX_PDF_FILE_BYTES:
                raise HTTPException(status_code=413, detail=f"'{f.filename}' exceeds the 10 MB per-PDF limit.")
            total_bytes += len(raw)
            if total_bytes > MAX_PDF_BATCH_BYTES:
                raise HTTPException(status_code=413, detail="Total PDF upload size exceeds 25 MB draft limit.")
            dtype = parsed_types[idx] if idx < len(parsed_types) else "discharge_summary"
            payloads.append((f.filename or f"document_{idx + 1}.pdf", raw, dtype))

        return svc.extract_pdf_draft(
            payloads,
            patient_id=patient_id,
            encounter_id=encounter_id,
            actor=user["sub"],
            actor_role=user["role"],
        )

    @app.get("/api/v1/onboarding/pdf/drafts/{draft_id}", tags=["Documents & PDF Onboarding"])
    @app.get("/api/v1/documents/drafts/{draft_id}", tags=["Documents & PDF Onboarding"])
    def get_pdf_extraction_draft(
        draft_id: str,
        _: dict = Depends(require_permission("documents:read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.get_pdf_draft(draft_id)

    @app.post("/api/v1/onboarding/pdf/confirm", tags=["Documents & PDF Onboarding"])
    @app.post("/api/v1/documents/confirm", tags=["Documents & PDF Onboarding"])
    def confirm_pdf_extraction(
        body: PdfConfirmRequest,
        user: dict = Depends(require_permission("documents:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.confirm_pdf_draft(
            draft_id=body.draft_id,
            confirm=body.confirm,
            fields=body.fields.model_dump(),
            resolved_conflicts=body.resolved_conflicts,
            resolve_ambiguous_identity=body.resolve_ambiguous_identity,
            enroll_for_recovery=body.enroll_for_recovery,
            target_discharge_date=body.target_discharge_date,
            note=body.note,
            actor=user["sub"],
            actor_role=user["role"],
        )

    @app.post("/api/v1/onboarding/pdf/drafts/{draft_id}/split", tags=["Documents & PDF Onboarding"])
    @app.post("/api/v1/documents/drafts/{draft_id}/split", tags=["Documents & PDF Onboarding"])
    def split_multi_patient_pdf_draft(
        draft_id: str,
        user: dict = Depends(require_permission("documents:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.split_pdf_draft_by_patient(
            draft_id=draft_id,
            actor=user["sub"],
            actor_role=user["role"],
        )

    @app.post("/api/v1/onboarding/pdf/extract-batch", tags=["Documents & PDF Onboarding"])
    @app.post("/api/v1/documents/extract-batch", tags=["Documents & PDF Onboarding"])
    async def extract_pdf_batch(
        files: list[UploadFile] = File(...),
        document_types: str | None = Form(None),
        user: dict = Depends(require_permission("documents:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        from h3_readmission.pdf_ingestion import (
            MAX_MULTI_PATIENT_BATCH_BYTES,
            MAX_MULTI_PATIENT_FILES,
            MAX_PDF_FILE_BYTES,
        )

        if len(files) > MAX_MULTI_PATIENT_FILES:
            raise HTTPException(
                status_code=400,
                detail=f"Maximum {MAX_MULTI_PATIENT_FILES} PDF files allowed per batch.",
            )
        parsed_types: list[str] = []
        if document_types:
            raw_dt = document_types.strip()
            if raw_dt.startswith("["):
                try:
                    loaded = json.loads(raw_dt)
                    parsed_types = [str(x) for x in loaded] if isinstance(loaded, list) else []
                except json.JSONDecodeError as exc:
                    raise HTTPException(status_code=400, detail=f"Invalid document_types JSON: {exc}") from exc
            else:
                parsed_types = [t.strip() for t in raw_dt.split(",") if t.strip()]

        payloads: list[tuple[str, bytes, str]] = []
        total_bytes = 0
        for idx, f in enumerate(files):
            remaining_bytes = MAX_MULTI_PATIENT_BATCH_BYTES - total_bytes
            raw = await f.read(min(MAX_PDF_FILE_BYTES, remaining_bytes) + 1)
            if len(raw) > MAX_PDF_FILE_BYTES:
                payloads.append((f.filename or f"document_{idx + 1}.pdf", raw, "auto"))
                continue
            total_bytes += len(raw)
            if total_bytes > MAX_MULTI_PATIENT_BATCH_BYTES:
                raise HTTPException(status_code=413, detail="Total PDF batch upload exceeds 50 MB limit.")
            dtype = parsed_types[idx] if idx < len(parsed_types) else "auto"
            payloads.append((f.filename or f"document_{idx + 1}.pdf", raw, dtype))

        return svc.extract_pdf_batch(
            payloads,
            actor=user["sub"],
            actor_role=user["role"],
        )

    @app.post("/api/v1/onboarding/pdf/confirm-batch", tags=["Documents & PDF Onboarding"])
    @app.post("/api/v1/documents/confirm-batch", tags=["Documents & PDF Onboarding"])
    def confirm_pdf_batch_endpoint(
        body: PdfBatchConfirmRequest,
        user: dict = Depends(require_permission("documents:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        items = [
            {
                "draft_id": it.draft_id,
                "confirm": it.confirm,
                "fields": it.fields.model_dump(),
                "resolved_conflicts": it.resolved_conflicts,
                "resolve_ambiguous_identity": it.resolve_ambiguous_identity,
                "enroll_for_recovery": it.enroll_for_recovery,
                "target_discharge_date": it.target_discharge_date,
                "note": it.note,
            }
            for it in body.items
        ]
        return svc.confirm_pdf_batch(items=items, actor=user["sub"], actor_role=user["role"])

    @app.get("/api/v1/onboarding/pdf/drafts/{draft_id}/documents/{document_id}/content", tags=["Documents & PDF Onboarding"])
    def get_pdf_document_content(
        draft_id: str,
        document_id: str,
        _: dict = Depends(require_permission("documents:read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> Response:
        raw, fname = svc.get_pdf_document_bytes(draft_id, document_id)
        safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in fname)
        return Response(
            content=raw,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'inline; filename="{safe_name}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.delete("/api/v1/onboarding/pdf/drafts/{draft_id}/documents/{document_id}", tags=["Documents & PDF Onboarding"])
    def purge_pdf_document_preview(
        draft_id: str,
        document_id: str,
        user: dict = Depends(require_permission("documents:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.delete_pdf_document_preview(draft_id, document_id, user["sub"], user["role"])

    @app.get("/api/v1/onboarding/pdf/drafts/{draft_id}/export.json", tags=["Documents & PDF Onboarding"])
    def export_pdf_draft_json(
        draft_id: str,
        _: dict = Depends(require_permission("documents:read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        payload, _ = svc.export_pdf_draft_structured(draft_id)
        return payload

    @app.get("/api/v1/onboarding/pdf/drafts/{draft_id}/export.csv", tags=["Documents & PDF Onboarding"])
    def export_pdf_draft_csv(
        draft_id: str,
        _: dict = Depends(require_permission("documents:read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> Response:
        _, csv_text = svc.export_pdf_draft_structured(draft_id)
        return Response(
            content=csv_text,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{draft_id}_structured.csv"'},
        )

    @app.post("/api/v1/integrations/discharges", tags=["Hospital Integration API"])
    def ingest_his_discharges(
        body: HospitalApiDischargesRequest,
        user: dict = Depends(require_permission("onboarding:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.ingest_hospital_discharges(
            body.records,
            source_system=body.source_system,
            column_mapping=body.column_mapping,
            actor=user["sub"],
            actor_role=user["role"],
        )

    # ---------------------------- Worklists & Exports ----------------------------
    @app.post("/api/v1/worklists/generate", tags=["Worklists"])
    def generate_worklist(
        body: WorklistGenerateRequest,
        user: dict = Depends(require_permission("worklist:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.generate_worklist(
            discharge_week_start=body.discharge_week_start,
            capacity=body.capacity,
            waitlist_size=body.waitlist_size,
            mode=body.mode,
            forced_entity_ids=body.forced_entity_ids,
            excluded_entity_ids=body.excluded_entity_ids,
            actor=user["sub"],
            actor_role=user["role"],
        )

    @app.get("/api/v1/worklists", tags=["Worklists"])
    def list_worklists(
        week: str | None = None,
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return {"items": svc.list_worklists(week=week)}

    @app.get("/api/v1/worklists/{worklist_id}", tags=["Worklists"])
    def get_worklist(
        worklist_id: str,
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.get_worklist(worklist_id)

    @app.post("/api/v1/worklists/{worklist_id}/approve", tags=["Worklists"])
    def approve_worklist(
        worklist_id: str,
        body: WorklistApproveRequest,
        user: dict = Depends(require_permission("worklist:approve")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.approve_worklist(worklist_id, actor=user["sub"], actor_role=user["role"], note=body.note)

    @app.get("/api/v1/exports/{worklist_id}/csv", tags=["Exports"])
    def export_csv(
        worklist_id: str,
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> FileResponse:
        csv_path, _ = svc.export_worklist_files(worklist_id)
        return FileResponse(csv_path, media_type="text/csv", filename=csv_path.name)

    @app.get("/api/v1/exports/{worklist_id}/pdf", tags=["Exports"])
    def export_pdf(
        worklist_id: str,
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> FileResponse:
        _, pdf_path = svc.export_worklist_files(worklist_id)
        return FileResponse(pdf_path, media_type="application/pdf", filename=pdf_path.name)

    # ---------------------------- Interventions & Staff ----------------------------
    @app.get("/api/v1/interventions", tags=["Interventions"])
    def list_interventions(
        week: str | None = None,
        status: str | None = None,
        role: str | None = None,
        page: int = Query(1, ge=1),
        page_size: int = Query(50, ge=1, le=200),
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.list_interventions(week=week, status=status, role=role, page=page, page_size=page_size)

    @app.post("/api/v1/interventions/{recommendation_id}/action", tags=["Interventions"])
    def intervention_action(
        recommendation_id: str,
        body: InterventionActionRequest,
        user: dict = Depends(get_current_user),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        # Enforce granular permission based on action
        needed = "intervention:approve" if body.action in ("approve", "reject") else (
            "staff:assign" if body.action in ("assign", "reassign") else "workflow:write"
        )
        if needed not in ROLE_PERMISSIONS.get(user.get("role", ""), set()):
            raise HTTPException(status_code=403, detail=f"Role '{user.get('role')}' lacks '{needed}' for action '{body.action}'.")
        return svc.act_on_intervention(
            recommendation_id=recommendation_id,
            action=body.action,
            actor=user["sub"],
            actor_role=user["role"],
            assigned_staff=body.assigned_staff,
            reason=body.reason,
            note=body.note,
        )

    @app.get("/api/v1/staff", tags=["Staff"])
    def staff_summary(
        week: str | None = None,
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.get_staff_summary(week=week)

    # ---------------------------- Fairness, Impact, Audit, Model, Config ----------------------------
    @app.get("/api/v1/fairness", tags=["Fairness"])
    def fairness(
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.get_fairness_report()

    @app.post("/api/v1/impact/simulate", tags=["Impact"])
    def impact_simulate(
        body: ImpactSimulationRequest,
        _: dict = Depends(require_permission("impact:run")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.simulate_impact(
            discharge_week_start=body.discharge_week_start,
            capacity=body.capacity,
            scenario=body.scenario,
            contact_success_prob=body.contact_success_prob,
            relative_risk_reduction=body.relative_risk_reduction,
        )

    @app.get("/api/v1/audit", tags=["Audit"])
    def audit_history(
        target_id: str | None = None,
        action: str | None = None,
        limit: int = Query(100, ge=1, le=500),
        _: dict = Depends(require_permission("audit:read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        clauses = ["1=1"]
        params: list[Any] = []
        if target_id:
            clauses.append("target_id = ?")
            params.append(target_id)
        if action:
            clauses.append("action = ?")
            params.append(action)
        with svc.db._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM audit_log WHERE {' AND '.join(clauses)} ORDER BY seq DESC LIMIT ?",
                [*params, limit],
            ).fetchall()
        return {"items": [dict(r) for r in rows]}

    @app.get("/api/v1/audit/verify", tags=["Audit"])
    def verify_audit(
        _: dict = Depends(require_permission("audit:read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        ok, count = svc.db.verify_audit_chain()
        return {"chain_valid": ok, "total_events": count, "note": "Tamper-evident prototype SHA-256 hash chain."}

    @app.get("/api/v1/model/verify", tags=["Model"])
    def model_verify(
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.get_model_verification_report()

    @app.post("/api/v1/outcomes", tags=["Monitoring & +1 Outcomes"])
    def import_outcomes(
        body: OutcomeBatchRequest,
        user: dict = Depends(require_permission("workflow:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        results = []
        for row in body.outcomes:
            try:
                saved = svc.record_post_discharge_outcome(
                    **row.model_dump(), actor=user["sub"], actor_role=user["role"]
                )
                results.append({
                    "encounter_id": row.encounter_id,
                    "saved": True,
                    "training": saved.get("shadow_retraining"),
                })
            except KeyError:
                results.append({"encounter_id": row.encounter_id, "saved": False, "error": "Encounter not found"})
            except ValueError as exc:
                results.append({"encounter_id": row.encounter_id, "saved": False, "error": str(exc)})
        return {"results": results}

    @app.post("/api/v1/outcomes/{encounter_id}", tags=["Monitoring & +1 Outcomes"])
    def record_outcome(
        encounter_id: str,
        body: PostDischargeOutcomeRequest,
        user: dict = Depends(require_permission("workflow:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.record_post_discharge_outcome(
            encounter_id=encounter_id,
            arrival_status=body.arrival_status,
            reporting_status=body.reporting_status,
            symptom_trajectory=body.symptom_trajectory,
            surgical_complication_flag=body.surgical_complication_flag,
            observed_readmitted_30d=body.observed_readmitted_30d,
            clinical_notes=body.clinical_notes,
            actor=user["sub"],
            actor_role=user["role"],
        )

    @app.get("/api/v1/monitoring/cohort-pulse", tags=["Monitoring & +1 Outcomes"])
    def cohort_pulse(
        week: str | None = Query(None),
        limit: int = Query(80, ge=10, le=200),
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.get_cohort_recovery_pulse(week=week, limit=limit)

    @app.post("/api/v1/help/chat", tags=["Workspace Help"])
    def workspace_help(
        body: WorkspaceHelpRequest,
        _: dict = Depends(require_permission("read")),
    ) -> dict[str, Any]:
        return answer_workspace_question(body.question.strip())

    @app.get("/api/v1/model/shadow-status", tags=["Model"])
    def shadow_status(
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.get_shadow_training_status()

    @app.post("/api/v1/model/shadow-retrain", tags=["Model"])
    def shadow_retrain(
        body: ShadowRetrainRequest,
        user: dict = Depends(require_permission("config:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.run_shadow_retraining(
            actor=user["sub"],
            actor_role=user["role"],
            max_base_rows=body.max_base_rows,
            plus_one_weight=body.plus_one_weight,
            reason=body.reason,
        )

    @app.get("/api/v1/config", tags=["Config"])
    def get_config(
        _: dict = Depends(require_permission("read")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.cfg

    @app.post("/api/v1/config/update", tags=["Config"])
    def update_config(
        body: ConfigUpdateRequest,
        user: dict = Depends(require_permission("config:write")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        return svc.update_config(
            actor=user["sub"],
            actor_role=user["role"],
            default_weekly_capacity=body.default_weekly_capacity,
            reserve_waitlist_size=body.reserve_waitlist_size,
            pharmacist_available=body.pharmacist_available,
            nurse_count=body.nurse_count,
            nurse_max_weekly_patients=body.nurse_max_weekly_patients,
            pharmacist_max_weekly_patients=body.pharmacist_max_weekly_patients,
            enforce_staff_workload_limits=body.enforce_staff_workload_limits,
            preview_only=body.preview_only,
            reason=body.reason,
        )

    @app.post("/api/v1/demo/reset", tags=["Admin"])
    def demo_reset(
        body: DemoResetRequest,
        user: dict = Depends(require_permission("demo:reset")),
        svc: H3ApplicationService = Depends(get_svc),
    ) -> dict[str, Any]:
        if not body.confirm or body.confirmation_phrase != "RESET_DEMO_WORKFLOW":
            raise HTTPException(status_code=400, detail="Explicit confirmation and phrase 'RESET_DEMO_WORKFLOW' required.")
        assert svc.engine is not None
        svc.db.reset_demo_state(user["sub"], user["role"], str(svc.cfg.get("version", "1.0.0")), svc.engine.version)
        return {"status": "reset_complete"}


    if os.environ.get("H3_ENABLE_WEARABLES", "1").strip().lower() not in ("0", "false", "no"):
        try:
            from h3_readmission.wearables.routes import build_wearable_router

            app.include_router(build_wearable_router(get_svc))
        except Exception as exc:
            logging.getLogger(__name__).warning("Wearable extension unavailable; core HC-03 remains active: %s", exc)

    # Same-origin static serving of production React build when present
    dist_dir = (Path(__file__).resolve().parents[3] / "frontend" / "dist").resolve()
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str):
            if full_path.startswith("api/") or full_path in ("docs", "redoc", "openapi.json"):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (dist_dir / full_path).resolve()
            if not candidate.is_relative_to(dist_dir):
                raise HTTPException(status_code=404, detail="Not found")
            if full_path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(dist_dir / "index.html")

    return app


app = create_app()
