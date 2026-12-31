import hashlib
import hmac
import logging
import os
import random
import re
from collections import deque
from typing import Any, Dict, Optional

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("ia-meta-webhook")

app = FastAPI(title="Ingeniería Acelerada — Meta Comment-to-DM Webhook", version="1.0.0")

# Configuración por variables de entorno
META_VERIFY_TOKEN = os.getenv("META_VERIFY_TOKEN", "ia_verify_2026_seguro").strip()
META_APP_SECRET = os.getenv("META_APP_SECRET", "").strip()
IG_APP_SECRET = os.getenv("IG_APP_SECRET", "").strip()
META_ACCESS_TOKEN = os.getenv("META_ACCESS_TOKEN", "").strip()
IG_USER_ID = os.getenv("IG_USER_ID", "").strip()
FB_PAGE_ID = os.getenv("FB_PAGE_ID", "").strip()
GRAPH_API_VERSION = os.getenv("GRAPH_API_VERSION", "v22.0").strip()

DEMO_BASE_URL = os.getenv("DEMO_BASE_URL", "https://ingenieria-acelerada.pages.dev/demo").strip()
KEYWORDS = [
    k.strip().lower()
    for k in os.getenv("KEYWORDS", "app,demo").split(",")
    if k.strip()
]

SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()

PUBLIC_REPLIES = [
    "¡Listo! Revisa tu DM, ahí te envié el acceso a la App Demo 🚀",
    "¡Enviado por privado! Si aún no nos seguimos, revisa Solicitudes de mensajes 📲",
    "¡Te acabo de mandar el enlace por DM! Avísame qué te parece 👇",
]

# Deduplicación ligera en memoria para reintentos de Meta
_seen_comments: deque[str] = deque(maxlen=2000)


def _match_keyword(text: str) -> Optional[str]:
    if not text:
        return None
    lowered = text.lower()
    for kw in KEYWORDS:
        if re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", lowered):
            return kw
    return None


def _verify_signature(body: bytes, signature_header: Optional[str]) -> bool:
    secrets = [s for s in (META_APP_SECRET, IG_APP_SECRET) if s]
    if not secrets:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        logger.warning(
            "Webhook signature missing/malformed (header_present=%s, meta_len=%d, ig_len=%d)",
            bool(signature_header),
            len(META_APP_SECRET),
            len(IG_APP_SECRET),
        )
        return False
    received = signature_header.split("=", 1)[1].strip()
    for secret in secrets:
        expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, received):
            return True
    logger.warning(
        "Webhook signature mismatch (meta_len=%d, ig_len=%d, recv_len=%d)",
        len(META_APP_SECRET),
        len(IG_APP_SECRET),
        len(received),
    )
    return False


async def _log_to_supabase(row: Dict[str, Any]) -> None:
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        return
    url = f"{SUPABASE_URL}/rest/v1/ig_webhook_eventos"
    headers = {
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "resolution=ignore-duplicates,return=minimal",
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, headers=headers, json=row)
            if resp.status_code >= 400:
                logger.warning("Supabase log status %s: %s", resp.status_code, resp.text[:300])
    except Exception as exc:
        logger.warning("Supabase log error: %s", exc)


async def _handle_comment_event(
    plataforma: str,
    comment_id: str,
    media_id: str,
    username: str,
    text: str,
    keyword: str,
) -> None:
    public_reply_sent = False
    dm_sent = False
    errors: list[str] = []

    demo_url = f"{DEMO_BASE_URL}?utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{keyword}"
    dm_text = (
        "¡Hola! 👋 Aquí tienes el acceso a la App Demo de Ingeniería Acelerada "
        "para control de obra, mediciones offline y valuaciones.\n\n"
        f"👉 Entra aquí (PIN Campo: 1111 · PIN Dirección: 2222):\n{demo_url}\n\n"
        "Si quieres implementarla en tu obra o constructora, respóndeme por aquí mismo."
    )
    public_reply = random.choice(PUBLIC_REPLIES)

    if not META_ACCESS_TOKEN:
        errors.append("META_ACCESS_TOKEN no configurado en Railway")
    else:
        if plataforma == "instagram" and META_ACCESS_TOKEN.startswith("IG"):
            base = f"https://graph.instagram.com/{GRAPH_API_VERSION}"
        else:
            base = f"https://graph.facebook.com/{GRAPH_API_VERSION}"
        auth_headers = {"Authorization": f"Bearer {META_ACCESS_TOKEN}"}
        async with httpx.AsyncClient(timeout=15.0) as client:
            # 1. Respuesta pública al comentario
            try:
                if plataforma == "instagram":
                    reply_url = f"{base}/{comment_id}/replies"
                else:
                    reply_url = f"{base}/{comment_id}/comments"
                r1 = await client.post(
                    reply_url,
                    headers=auth_headers,
                    json={"message": public_reply},
                )
                if r1.status_code < 300:
                    public_reply_sent = True
                else:
                    errors.append(f"public_reply {r1.status_code}: {r1.text[:250]}")
            except Exception as exc:
                errors.append(f"public_reply exc: {exc}")

            # 2. Mensaje privado (Meta Private Replies API)
            try:
                owner_id = IG_USER_ID if plataforma == "instagram" else FB_PAGE_ID
                if not owner_id:
                    errors.append(f"Falta {'IG_USER_ID' if plataforma == 'instagram' else 'FB_PAGE_ID'}")
                else:
                    dm_url = f"{base}/{owner_id}/messages"
                    r2 = await client.post(
                        dm_url,
                        headers=auth_headers,
                        json={
                            "recipient": {"comment_id": comment_id},
                            "message": {"text": dm_text},
                        },
                    )
                    if r2.status_code < 300:
                        dm_sent = True
                    else:
                        errors.append(f"dm {r2.status_code}: {r2.text[:250]}")
            except Exception as exc:
                errors.append(f"dm exc: {exc}")

    if errors:
        logger.warning("Comment %s (%s) errors: %s", comment_id, plataforma, " | ".join(errors))
    else:
        logger.info("Comment %s (%s) handled OK (reply + DM sent)", comment_id, plataforma)

    await _log_to_supabase(
        {
            "plataforma": plataforma,
            "comment_id": comment_id,
            "media_id": media_id,
            "username": username,
            "comment_text": text[:500],
            "keyword_matched": keyword,
            "public_reply_sent": public_reply_sent,
            "dm_sent": dm_sent,
            "error_detail": " | ".join(errors)[:1000] if errors else None,
        }
    )


@app.get("/")
async def root():
    return {
        "service": "Ingeniería Acelerada — Meta Webhook",
        "status": "running",
        "endpoints": ["/health", "/webhook"],
    }


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "meta_token_configured": bool(META_ACCESS_TOKEN),
        "ig_user_configured": bool(IG_USER_ID),
        "fb_page_configured": bool(FB_PAGE_ID),
        "supabase_logging_configured": bool(SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY),
        "keywords": KEYWORDS,
        "demo_base_url": DEMO_BASE_URL,
    }


@app.get("/webhook")
async def verify_webhook(
    hub_mode: Optional[str] = Query(default=None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(default=None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(default=None, alias="hub.challenge"),
):
    if hub_mode == "subscribe" and hub_verify_token == META_VERIFY_TOKEN and hub_challenge is not None:
        logger.info("Meta webhook verified successfully")
        return PlainTextResponse(content=hub_challenge, status_code=200)
    raise HTTPException(status_code=403, detail="Verification token mismatch")


@app.post("/webhook")
async def receive_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: Optional[str] = Header(default=None, alias="X-Hub-Signature-256"),
):
    body = await request.body()
    if not _verify_signature(body, x_hub_signature_256):
        raise HTTPException(status_code=403, detail="Invalid X-Hub-Signature-256")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    obj = payload.get("object", "")
    entries = payload.get("entry", [])
    logger.info("Webhook POST verified: object=%s entries=%d", obj, len(entries))

    for entry in entries:
        for change in entry.get("changes", []):
            field = change.get("field")
            value = change.get("value") or {}

            # Instagram Reel/Post comments
            if obj == "instagram" and field == "comments":
                comment_id = str(value.get("id") or "")
                text = str(value.get("text") or "")
                sender = value.get("from") or {}
                sender_id = str(sender.get("id") or "")
                username = str(sender.get("username") or "")
                media = value.get("media") or {}
                media_id = str(media.get("id") or "")

                if not comment_id or (IG_USER_ID and sender_id == IG_USER_ID):
                    continue
                if comment_id in _seen_comments:
                    continue
                kw = _match_keyword(text)
                if kw:
                    _seen_comments.append(comment_id)
                    background_tasks.add_task(
                        _handle_comment_event,
                        "instagram",
                        comment_id,
                        media_id,
                        username,
                        text,
                        kw,
                    )

            # Facebook Page comments (opcional, mismo servidor)
            elif obj == "page" and field == "feed" and value.get("item") == "comment" and value.get("verb") == "add":
                comment_id = str(value.get("comment_id") or "")
                text = str(value.get("message") or "")
                sender = value.get("from") or {}
                sender_id = str(sender.get("id") or "")
                username = str(sender.get("name") or "")
                media_id = str(value.get("post_id") or "")

                if not comment_id or (FB_PAGE_ID and sender_id == FB_PAGE_ID):
                    continue
                if comment_id in _seen_comments:
                    continue
                kw = _match_keyword(text)
                if kw:
                    _seen_comments.append(comment_id)
                    background_tasks.add_task(
                        _handle_comment_event,
                        "facebook",
                        comment_id,
                        media_id,
                        username,
                        text,
                        kw,
                    )

    return {"status": "received"}
