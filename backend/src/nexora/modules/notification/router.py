import asyncio
import json
import logging
import uuid
from collections import defaultdict
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.config import get_settings
from nexora.core.database import get_db, get_session_factory
from nexora.core.enums import UserStatus
from nexora.core.exceptions import NotFoundError
from nexora.core.metrics import WS_CONNECTIONS_ACTIVE, WS_NOTIFICATIONS_SENT_TOTAL
from nexora.core.rate_limit import rate_limiter
from nexora.modules.auth.dependencies import AuthContext, get_current_auth
from nexora.modules.auth.models import UserSession
from nexora.modules.notification.models import Notification, NotificationPreference
from nexora.modules.user.models import User

router = APIRouter(prefix="/notifications", tags=["Notifications"])


logger = logging.getLogger("nexora.notifications")
WS_PUBSUB_CHANNEL = "nexora:ws:notifications"


class NotificationWebSocketHub:
    """In-process WebSocket fan-out hub with optional Redis Pub/Sub cross-instance relay."""

    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()
        self._instance_id = uuid.uuid4().hex

    async def connect(
        self,
        user_id: str,
        ws: WebSocket,
        *,
        max_connections: int = 5,
        subprotocol: str | None = None,
    ) -> bool:
        async with self._lock:
            if len(self._connections[user_id]) >= max_connections:
                return False
            await ws.accept(subprotocol=subprotocol)
            self._connections[user_id].add(ws)
            WS_CONNECTIONS_ACTIVE.set(sum(len(s) for s in self._connections.values()))
            return True

    async def disconnect(self, user_id: str, ws: WebSocket) -> None:
        async with self._lock:
            conns = self._connections.get(user_id)
            if conns:
                conns.discard(ws)
                if not conns:
                    del self._connections[user_id]
            WS_CONNECTIONS_ACTIVE.set(sum(len(s) for s in self._connections.values()))

    async def _push_local(self, user_id: str, payload: dict[str, Any]) -> None:
        async with self._lock:
            targets = list(self._connections.get(user_id, set()))
        if not targets:
            return
        msg = json.dumps(payload, default=str)
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(msg)
                WS_NOTIFICATIONS_SENT_TOTAL.inc()
            except Exception:
                dead.append(ws)
        for ws in dead:
            await self.disconnect(user_id, ws)

    async def push_to_user(self, user_id: str, payload: dict[str, Any]) -> None:
        """Push notification payload locally and relay across processes via Redis Pub/Sub."""
        await self._push_local(user_id, payload)
        redis_client = rate_limiter._redis
        if redis_client is not None:
            with suppress(Exception):
                await redis_client.publish(
                    WS_PUBSUB_CHANNEL,
                    json.dumps(
                        {"origin": self._instance_id, "user_id": user_id, "payload": payload},
                        default=str,
                    ),
                )

    async def run_redis_pubsub_listener(self) -> None:
        """Supervised Redis Pub/Sub listener forwarding cross-instance WebSocket alerts."""
        backoff = 1.0
        while True:
            redis_client = rate_limiter._redis
            if redis_client is None:
                await asyncio.sleep(5.0)
                continue
            pubsub = redis_client.pubsub()
            try:
                await pubsub.subscribe(WS_PUBSUB_CHANNEL)
                backoff = 1.0
                async for message in pubsub.listen():
                    if message.get("type") != "message":
                        continue
                    raw_data = message.get("data")
                    if not isinstance(raw_data, str):
                        continue
                    envelope = json.loads(raw_data)
                    if envelope.get("origin") == self._instance_id:
                        continue
                    target_uid = envelope.get("user_id")
                    payload = envelope.get("payload")
                    if isinstance(target_uid, str) and isinstance(payload, dict):
                        await self._push_local(target_uid, payload)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Redis WebSocket Pub/Sub listener error: %s", exc)
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 2)
            finally:
                with suppress(Exception):
                    await pubsub.unsubscribe(WS_PUBSUB_CHANNEL)
                with suppress(Exception):
                    await pubsub.aclose()


ws_hub = NotificationWebSocketHub()


@router.get("")
async def list_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Notification).where(Notification.user_id == auth.user.id)
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))
    stmt = stmt.order_by(Notification.created_at.desc()).limit(limit)
    res = await db.execute(stmt)

    unread_count_res = await db.execute(
        select(func.count(Notification.id)).where(
            Notification.user_id == auth.user.id,
            Notification.is_read.is_(False),
        )
    )
    unread_count = int(unread_count_res.scalar_one())

    return {
        "unread_count": unread_count,
        "items": [
            {
                "id": str(n.id),
                "title": n.title,
                "message": n.message,
                "category": n.category,
                "severity": n.severity,
                "is_read": n.is_read,
                "metadata": n.metadata_json,
                "created_at": n.created_at.isoformat(),
            }
            for n in res.scalars().all()
        ],
    }


@router.post("/{notification_id}/read")
async def mark_notification_read(
    notification_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    n = await db.get(Notification, notification_id)
    if n is None or n.user_id != auth.user.id:
        raise NotFoundError("NOTIFICATION_NOT_FOUND", "Notification not found.")
    n.is_read = True
    await db.commit()
    return {"id": str(n.id), "is_read": True}


@router.post("/read-all")
async def mark_all_read(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    await db.execute(
        update(Notification)
        .where(Notification.user_id == auth.user.id, Notification.is_read.is_(False))
        .values(is_read=True)
    )
    await db.commit()
    return {"status": "all_marked_read"}


class NotificationPreferenceBody(BaseModel):
    in_app_enabled: bool = True
    email_enabled: bool = False
    sms_enabled: bool = False
    security_alerts_only: bool = False


def _serialize_notification_pref(user_id: uuid.UUID, pref: NotificationPreference | None) -> dict[str, Any]:
    return {
        "user_id": str(user_id),
        "in_app_enabled": pref.in_app_enabled if pref else True,
        "email_enabled": pref.email_enabled if pref else False,
        "sms_enabled": pref.sms_enabled if pref else False,
        "security_alerts_only": pref.security_alerts_only if pref else False,
        "updated_at": pref.updated_at.isoformat() if pref else None,
    }


@router.get("/preferences")
async def get_notification_preferences(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    pref = await db.get(NotificationPreference, auth.user.id)
    return _serialize_notification_pref(auth.user.id, pref)


@router.put("/preferences")
async def update_notification_preferences(
    body: NotificationPreferenceBody,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    now = datetime.now(UTC)
    pref = await db.get(NotificationPreference, auth.user.id)
    if pref is None:
        pref = NotificationPreference(
            user_id=auth.user.id,
            in_app_enabled=body.in_app_enabled,
            email_enabled=body.email_enabled,
            sms_enabled=body.sms_enabled,
            security_alerts_only=body.security_alerts_only,
            updated_at=now,
        )
        db.add(pref)
    else:
        pref.in_app_enabled = body.in_app_enabled
        pref.email_enabled = body.email_enabled
        pref.sms_enabled = body.sms_enabled
        pref.security_alerts_only = body.security_alerts_only
        pref.updated_at = now
    await db.commit()
    return _serialize_notification_pref(auth.user.id, pref)


async def _is_ws_session_active(user_uuid: uuid.UUID, sess_uuid: uuid.UUID) -> bool:
    factory = get_session_factory()
    async with factory() as db:
        user = await db.get(User, user_uuid)
        sess = await db.get(UserSession, sess_uuid)
        if (
            user is None
            or user.status != UserStatus.ACTIVE.value
            or sess is None
            or sess.is_revoked
            or sess.expires_at <= datetime.now(UTC)
            or sess.user_id != user.id
        ):
            return False
        return True


def _extract_ws_ticket(ws: WebSocket, query_ticket: str | None) -> tuple[str | None, str | None]:
    """
    Extract WebSocket ticket from `Sec-WebSocket-Protocol` (`nexora.ticket.<token>`) so
    live browsers avoid leaking tickets in URL query strings, while preserving query fallback.
    """
    raw_protos = ws.headers.get("sec-websocket-protocol", "")
    protos = [p.strip() for p in raw_protos.split(",") if p.strip()]
    negotiated_proto = "nexora.v1" if "nexora.v1" in protos else None
    for proto in protos:
        if proto.startswith("nexora.ticket."):
            return proto.removeprefix("nexora.ticket."), negotiated_proto
    return query_ticket, negotiated_proto


async def notifications_websocket_endpoint(ws: WebSocket, ticket: str | None = Query(default=None)) -> None:
    settings = get_settings()
    origin = ws.headers.get("origin")
    if origin and origin not in settings.cors_origins:
        await ws.close(code=4403)
        return

    resolved_ticket, negotiated_proto = _extract_ws_ticket(ws, ticket)
    if not resolved_ticket:
        await ws.close(code=4401)
        return

    ticket_data = await rate_limiter.consume_ws_ticket(resolved_ticket)
    if not ticket_data:
        await ws.close(code=4401)
        return

    try:
        user_uuid = uuid.UUID(ticket_data["user_id"])
        sess_uuid = uuid.UUID(ticket_data["session_id"])
    except (KeyError, ValueError):
        await ws.close(code=4401)
        return

    if not await _is_ws_session_active(user_uuid, sess_uuid):
        await ws.close(code=4401)
        return

    user_id = str(user_uuid)
    accepted = await ws_hub.connect(
        user_id,
        ws,
        max_connections=settings.ws_max_connections_per_user,
        subprotocol=negotiated_proto,
    )
    if not accepted:
        await ws.close(code=4429)
        return

    try:
        loop = asyncio.get_running_loop()
        last_activity = loop.time()
        await ws.send_json({"type": "CONNECTED", "user_id": user_id})
        poll_interval = min(30.0, float(max(5, settings.ws_idle_timeout_seconds)))
        while True:
            try:
                data = await asyncio.wait_for(ws.receive_text(), timeout=poll_interval)
                if len(data.encode("utf-8")) > settings.ws_max_message_bytes:
                    await ws.close(code=1009)
                    break
                last_activity = loop.time()
                if data == "ping":
                    await ws.send_text("pong")
            except TimeoutError:
                if loop.time() - last_activity >= settings.ws_idle_timeout_seconds:
                    await ws.close(code=4408)
                    break
            if not await _is_ws_session_active(user_uuid, sess_uuid):
                await ws.close(code=4401)
                break
    except WebSocketDisconnect:
        await ws_hub.disconnect(user_id, ws)
    except Exception:
        await ws_hub.disconnect(user_id, ws)
    finally:
        await ws_hub.disconnect(user_id, ws)
