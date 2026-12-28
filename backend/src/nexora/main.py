import asyncio
import hmac
import logging
import time
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError, OperationalError

from nexora.core.config import get_settings
from nexora.core.database import dispose_database, get_engine, get_session_factory
from nexora.core.exceptions import NexoraError
from nexora.core.logging import configure_logging, request_id_ctx, sanitize_validation_issues
from nexora.core.metrics import HTTP_REQUEST_DURATION_SECONDS, HTTP_REQUESTS_TOTAL, metrics_payload
from nexora.core.rate_limit import get_client_ip, rate_limiter
from nexora.modules.admin.router import router as admin_router
from nexora.modules.analytics.router import router as analytics_router
from nexora.modules.auth.models import UserSession
from nexora.modules.auth.router import router as auth_router
from nexora.modules.contacts.router import router as contacts_router
from nexora.modules.dispute.router import router as dispute_router
from nexora.modules.funding.router import funding_intents_router
from nexora.modules.funding.router import router as funding_router
from nexora.modules.fx.router import router as fx_router
from nexora.modules.idempotency.service import purge_expired_idempotency_records
from nexora.modules.merchant.payment_intents import payment_intents_router
from nexora.modules.merchant.router import merchant_payments_router, merchants_router
from nexora.modules.notification.router import (
    notifications_websocket_endpoint,
    ws_hub,
)
from nexora.modules.notification.router import (
    router as notification_router,
)
from nexora.modules.outbox.models import WorkerHeartbeat
from nexora.modules.outbox.worker import flush_outbox_batch, outbox_dispatcher, run_kafka_consumer_loop
from nexora.modules.payment_request.router import router as payment_request_router
from nexora.modules.provider_sim.jobs import process_due_scheduled_jobs
from nexora.modules.provider_sim.router import router as provider_sim_router
from nexora.modules.recurring.router import process_due_recurring_payments
from nexora.modules.recurring.router import router as recurring_router
from nexora.modules.refund.router import payments_router
from nexora.modules.refund.router import router as refund_router
from nexora.modules.support.router import admin_support_router, support_router
from nexora.modules.transaction.router import statements_router, tx_router
from nexora.modules.transfer.router import router as transfer_router
from nexora.modules.user.router import security_router, users_router
from nexora.modules.wallet.router import router as wallet_router
from nexora.modules.withdrawal.router import router as withdrawal_router

logger = logging.getLogger("nexora.api")


async def _outbox_loop() -> None:
    settings = get_settings()
    while True:
        try:
            await flush_outbox_batch(limit=50)
        except Exception as exc:
            logger.warning("Outbox worker iteration failed: %s", exc)
        await asyncio.sleep(settings.outbox_poll_interval_seconds)


async def _recurring_loop() -> None:
    settings = get_settings()
    while True:
        try:
            await process_due_recurring_payments()
        except Exception as exc:
            logger.warning("Recurring worker iteration failed: %s", exc)
        await asyncio.sleep(settings.recurring_poll_interval_seconds)


async def _scheduled_jobs_loop() -> None:
    settings = get_settings()
    while True:
        try:
            await process_due_scheduled_jobs(limit=25)
        except Exception as exc:
            logger.warning("Scheduled jobs iteration failed: %s", exc)
        await asyncio.sleep(settings.scheduled_jobs_poll_interval_seconds)


async def _idempotency_purge_loop() -> None:
    factory = get_session_factory()
    while True:
        try:
            async with factory() as session:
                await purge_expired_idempotency_records(session)
                cutoff = datetime.now(UTC) - timedelta(days=30)
                await session.execute(
                    delete(UserSession).where(
                        (UserSession.expires_at < cutoff)
                        | ((UserSession.is_revoked.is_(True)) & (UserSession.last_seen_at < cutoff))
                    )
                )
                await session.commit()
        except Exception as exc:
            logger.warning("Maintenance purge iteration failed: %s", exc)
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(debug=settings.debug)
    get_engine()
    await rate_limiter.init_redis()
    await outbox_dispatcher.start()

    tasks: list[asyncio.Task] = []
    if settings.redis_enabled and settings.app_env.lower() != "test":
        tasks.append(asyncio.create_task(ws_hub.run_redis_pubsub_listener()))

    if settings.enable_background_workers:
        tasks.append(asyncio.create_task(_outbox_loop()))
        tasks.append(asyncio.create_task(_scheduled_jobs_loop()))
        tasks.append(asyncio.create_task(_recurring_loop()))
        tasks.append(asyncio.create_task(_idempotency_purge_loop()))
        if settings.kafka_enabled:
            tasks.append(asyncio.create_task(run_kafka_consumer_loop()))

    try:
        yield
    finally:
        for t in tasks:
            t.cancel()
            with suppress(asyncio.CancelledError):
                await t
        await outbox_dispatcher.stop()
        await rate_limiter.close()
        await dispose_database()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="NexaPay API",
        version="1.0.0",
        description=(
            "NexaPay — One Tap. Infinite Possibilities. A smarter payment experience. "
            "Double-Entry Digital Wallet & Payment Processing Platform."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )

    @app.middleware("http")
    async def request_context_and_security_middleware(request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        token = request_id_ctx.set(req_id)

        try:
            content_length = request.headers.get("content-length")
            if content_length is not None:
                try:
                    parsed_len = int(content_length)
                except ValueError:
                    return JSONResponse(
                        status_code=400,
                        content={
                            "error": {
                                "code": "INVALID_CONTENT_LENGTH",
                                "message": "Invalid Content-Length header.",
                                "request_id": req_id,
                            }
                        },
                    )
                if parsed_len > settings.max_request_body_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={
                            "error": {
                                "code": "PAYLOAD_TOO_LARGE",
                                "message": "Request body exceeds maximum allowed size.",
                                "request_id": req_id,
                            }
                        },
                    )

            # Enforce streaming body limit even when Content-Length header is omitted (e.g. chunked uploads)
            bytes_received = 0
            orig_receive = request._receive

            async def capped_receive():
                nonlocal bytes_received
                message = await orig_receive()
                if message.get("type") == "http.request":
                    bytes_received += len(message.get("body", b""))
                    if bytes_received > settings.max_request_body_bytes:
                        raise NexoraError(
                            code="PAYLOAD_TOO_LARGE",
                            message="Request body exceeds maximum allowed size.",
                            status_code=413,
                        )
                return message

            request._receive = capped_receive

            start = time.perf_counter()
            response: Response | None = None
            try:
                if request.url.path.startswith("/api/"):
                    client_ip = get_client_ip(request)
                    await rate_limiter.check_and_increment(
                        f"global:ip:{client_ip}",
                        limit=settings.rate_limit_per_minute,
                        window_seconds=60,
                    )
                response = await call_next(request)
            except NexoraError as exc:
                response = JSONResponse(
                    status_code=exc.status_code,
                    content={
                        "error": {
                            "code": exc.code,
                            "message": exc.message,
                            "details": exc.details,
                            "request_id": req_id,
                        }
                    },
                )
            except (DBAPIError, OperationalError) as exc:
                msg = str(exc).lower()
                if any(tok in msg for tok in ("lock timeout", "55p03", "statement timeout", "57014")):
                    response = JSONResponse(
                        status_code=503,
                        content={
                            "error": {
                                "code": "RETRYABLE_DB_CONTENTION",
                                "message": "Database lock or query timeout; retry shortly.",
                                "details": {},
                                "request_id": req_id,
                            }
                        },
                    )
                else:
                    raise
            elapsed = time.perf_counter() - start

            route_obj = request.scope.get("route")
            path_label = getattr(route_obj, "path", None) or "unmatched"
            status_str = str(response.status_code) if response is not None else "500"
            HTTP_REQUESTS_TOTAL.labels(
                method=request.method,
                path=path_label,
                status=status_str,
            ).inc()
            HTTP_REQUEST_DURATION_SECONDS.labels(method=request.method, path=path_label).observe(elapsed)

            if response is not None:
                response.headers["X-Request-ID"] = req_id
                response.headers["X-Content-Type-Options"] = "nosniff"
                response.headers["X-Frame-Options"] = "DENY"
                response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=(self)"
                if settings.is_non_dev:
                    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
                if request.url.path.startswith("/api/v1"):
                    response.headers["Cache-Control"] = "no-store"
            return response
        finally:
            request_id_ctx.reset(token)

    @app.exception_handler(NexoraError)
    async def nexora_error_handler(request: Request, exc: NexoraError):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                    "request_id": request_id_ctx.get("-"),
                }
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "REQUEST_VALIDATION_FAILED",
                    "message": "Request validation failed.",
                    "details": {"issues": sanitize_validation_issues(exc.errors())},
                    "request_id": request_id_ctx.get("-"),
                }
            },
        )

    @app.get("/health", tags=["Health & Observability"])
    @app.get("/health/live", tags=["Health & Observability"])
    async def health():
        return {"status": "ok", "service": "nexapay-wallet-api", "version": "1.0.0"}

    @app.get("/ready", tags=["Health & Observability"])
    @app.get("/health/ready", tags=["Health & Observability"])
    async def ready():
        factory = get_session_factory()
        try:
            async with factory() as session:
                await session.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse(
                status_code=503,
                content={"status": "unavailable", "database": "disconnected", "redis": "unknown"},
            )
        redis_status = await rate_limiter.get_health_status()
        if settings.is_non_dev and settings.redis_enabled and redis_status != "connected":
            return JSONResponse(
                status_code=503,
                content={
                    "status": "unavailable",
                    "database": "connected",
                    "redis": redis_status,
                    "kafka_enabled": settings.kafka_enabled,
                },
            )
        return {
            "status": "ready",
            "database": "connected",
            "redis": redis_status,
            "kafka_enabled": settings.kafka_enabled,
            "worker_mode": "in_process" if settings.enable_background_workers else "external_workers",
            "provider_mode": "simulator" if settings.is_provider_simulator_enabled else (
                "live_configured" if settings.live_provider_configured else "live_unconfigured"
            ),
        }

    @app.get("/health/workers", tags=["Health & Observability"])
    async def workers_health():
        now = datetime.now(UTC)
        factory = get_session_factory()
        async with factory() as session:
            rows = list(
                (await session.execute(select(WorkerHeartbeat).order_by(WorkerHeartbeat.worker_name.asc())))
                .scalars()
                .all()
            )
        workers = [
            {
                "worker_name": w.worker_name,
                "status": w.status,
                "is_stale": (now - w.last_heartbeat_at).total_seconds() > 120,
                "last_heartbeat_at": w.last_heartbeat_at.isoformat(),
                "last_success_at": w.last_success_at.isoformat() if w.last_success_at else None,
                "last_error": w.last_error,
                "processed_count": w.processed_count,
                "queue_depth": w.queue_depth,
            }
            for w in rows
        ]
        stale_count = sum(1 for w in workers if w["is_stale"] or w["status"] == "DEGRADED")
        return {
            "status": "degraded" if stale_count > 0 else "ok",
            "worker_mode": "in_process" if settings.enable_background_workers else "external_workers",
            "stale_count": stale_count,
            "workers": workers,
        }

    @app.get("/metrics", tags=["Health & Observability"])
    async def metrics(request: Request):
        if settings.metrics_token:
            auth_hdr = request.headers.get("authorization", "")
            expected = f"Bearer {settings.metrics_token}"
            if not hmac.compare_digest(auth_hdr, expected):
                return JSONResponse(status_code=403, content={"error": {"code": "METRICS_FORBIDDEN"}})
        elif settings.is_non_dev:
            client_host = request.client.host if request.client else ""
            if not client_host.startswith("127.") and client_host not in ("::1", "localhost"):
                return JSONResponse(status_code=403, content={"error": {"code": "METRICS_INTERNAL_ONLY"}})
        data, content_type = metrics_payload()
        return Response(content=data, media_type=content_type)

    app.add_api_websocket_route("/ws/notifications", notifications_websocket_endpoint)

    v1 = settings.api_v1_prefix
    for r in (
        auth_router,
        users_router,
        security_router,
        wallet_router,
        transfer_router,
        payment_request_router,
        funding_router,
        funding_intents_router,
        withdrawal_router,
        merchants_router,
        merchant_payments_router,
        payment_intents_router,
        refund_router,
        payments_router,
        dispute_router,
        recurring_router,
        tx_router,
        statements_router,
        notification_router,
        support_router,
        analytics_router,
        contacts_router,
        fx_router,
        provider_sim_router,
        admin_router,
        admin_support_router,
    ):
        app.include_router(r, prefix=v1)

    return app


app = create_app()
