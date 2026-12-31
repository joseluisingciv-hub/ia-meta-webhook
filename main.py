import asyncio
import hashlib
import hmac
import logging
import os
import random
import re
import unicodedata
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("ia-meta-webhook")

app = FastAPI(title="Ingeniería Acelerada — Meta Comment-to-DM Webhook", version="2.2.0")

# Configuración por variables de entorno
META_VERIFY_TOKEN = os.getenv("META_VERIFY_TOKEN", "ia_verify_2026_seguro").strip()
METRICS_API_KEY = os.getenv("METRICS_API_KEY", "").strip() or META_VERIFY_TOKEN
META_APP_SECRET = os.getenv("META_APP_SECRET", "").strip()
IG_APP_SECRET = os.getenv("IG_APP_SECRET", "").strip()
META_ACCESS_TOKEN = os.getenv("META_ACCESS_TOKEN", "").strip()
FB_PAGE_ACCESS_TOKEN = os.getenv("FB_PAGE_ACCESS_TOKEN", "").strip()
IG_USER_ID = os.getenv("IG_USER_ID", "").strip()
FB_PAGE_ID = os.getenv("FB_PAGE_ID", "").strip()
GRAPH_API_VERSION = os.getenv("GRAPH_API_VERSION", "v22.0").strip()

SITE_BASE_URL = os.getenv("SITE_BASE_URL", "https://ingenieria-acelerada.pages.dev").strip().rstrip("/")
DEMO_BASE_URL = os.getenv("DEMO_BASE_URL", f"{SITE_BASE_URL}/demo").strip().rstrip("/")

SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()

# Rutas por producto alineadas al Plan Comercial de Ingeniería Acelerada (Pago Único, cero mensualidades)
# El orden define prioridad si un comentario contiene más de una palabra clave.
PRODUCT_ROUTES: List[Dict[str, Any]] = [
    {
        "route": "bundle_suite",
        "keywords": ["suite", "bundle"],
        "public_replies": [
            "¡Listo! Te envié al DM el acceso al Bundle Suite Oficina Técnica Completa ($69 pago único, ahorras $35) 🚀",
            "¡Enviado por privado! Revisa tu DM (o Solicitudes de mensajes) para ver la Suite Completa (4 packs) 📲",
            "¡Te acabo de pasar el enlace del Bundle Suite LATAM por DM! Avísame si tienes dudas 👇",
        ],
        "build_dm": lambda plataforma, kw: (
            "¡Hola colega! 👋 Aquí tienes el acceso al *Bundle Suite Oficina Técnica Completa* "
            "($69 USD — pago único, cero mensualidades; ahorras $35 / 33.65% sobre los $104 individuales).\n\n"
            "Desbloqueas los 4 packs 100% offline:\n"
            "• Auditor de Contratos Privados de Obra con IA ($19)\n"
            "• Pack Variaciones de Obra, Aumentos/Disminuciones y Cuadro de Cierre ($24)\n"
            "• Asistente de Cómputos Métricos + Cronograma Gantt y Curva S EVM ($22)\n"
            "• Mini-Curso Grabado Faceless: IA Práctica para Oficina Técnica en 7 Días ($39)\n\n"
            f"👉 Actívalo aquí (Binance Pay, Zinli o Pago Móvil a tasa BCV):\n"
            f"{SITE_BASE_URL}/pago.html?producto=bundle_suite&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n\n"
            "Atención directa por aquí o WhatsApp +58 424-4692964."
        ),
    },
    {
        "route": "auditor_contratos",
        "keywords": ["contrato", "contratos", "clausula", "clausulas"],
        "public_replies": [
            "¡Listo! Te envié al DM el acceso al Auditor de Contratos Privados de Obra con IA ($19 pago único) 🛡️",
            "¡Enviado por privado! Revisa tu DM (o Solicitudes de mensajes) para ver el Auditor de Contratos 📲",
            "¡Te acabo de pasar el enlace del Auditor de Contratos + 10 Cláusulas de Blindaje por DM! 👇",
        ],
        "build_dm": lambda plataforma, kw: (
            "¡Hola colega! 👋 Aquí tienes el acceso al *Auditor de Contratos Privados de Obra con IA* "
            "($19 USD — pago único, 100% offline, cero mensualidades).\n\n"
            "Incluye Sistema de Auditoría en 3 Fases (15 cláusulas trampa VE/LATAM), Matriz Semáforo en HTML/Excel "
            "y Biblioteca de 10 Cláusulas de Blindaje listas para negociar antes de firmar.\n\n"
            f"👉 Actívalo aquí (Binance Pay, Zinli o Pago Móvil a tasa BCV):\n"
            f"{SITE_BASE_URL}/pago.html?producto=contratos&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n\n"
            f"💡 También disponible dentro del Bundle Suite Completa (4 packs) por $69 (ahorras $35; Crédito Puente 100%):\n"
            f"{SITE_BASE_URL}/pago.html?producto=bundle_suite&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}"
        ),
    },
    {
        "route": "variaciones_cierre",
        "keywords": ["variacion", "variaciones", "cierre", "extras", "extra"],
        "public_replies": [
            "¡Listo! Te envié al DM el Pack de Variaciones de Obra y Cuadro de Cierre ($24 pago único) 📊",
            "¡Enviado por privado! Revisa tu DM (o Solicitudes de mensajes) para ver el Pack de Variaciones y Cierre 📲",
            "¡Te acabo de mandar el enlace del Pack Variaciones, Aumentos/Disminuciones y Cuadro de Cierre por DM! 👇",
        ],
        "build_dm": lambda plataforma, kw: (
            "¡Hola colega! 👋 Aquí tienes el *Pack Variaciones de Obra, Aumentos/Disminuciones y Cuadro de Cierre* "
            "($24 USD — pago único, 100% offline, cero mensualidades).\n\n"
            "Incluye Excel Maestro auditable (con alertas de tope contractual, Base Neta e IVA), "
            "4 plantillas HTML/PDF (Solicitud Obra Extra, Acta Aumento/Disminución, Justificación y Acta de Cierre) + Prompt IA.\n\n"
            f"👉 Actívalo aquí (Binance Pay, Zinli o Pago Móvil a tasa BCV):\n"
            f"{SITE_BASE_URL}/pago.html?producto=variaciones&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n\n"
            f"💡 También incluido en el Bundle Suite Completa (4 packs) por $69 (ahorras $35; Crédito Puente 100%):\n"
            f"{SITE_BASE_URL}/pago.html?producto=bundle_suite&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}"
        ),
    },
    {
        "route": "computos_curva_s",
        "keywords": ["computos", "computo", "gantt", "curva", "curvas", "cronograma"],
        "public_replies": [
            "¡Listo! Te envié al DM el Asistente de Cómputos Métricos + Gantt y Curva S ($22 pago único) 📈",
            "¡Enviado por privado! Revisa tu DM (o Solicitudes de mensajes) para ver Cómputos + Curva S EVM 📲",
            "¡Te acabo de pasar el enlace de Cómputos Métricos + Cronograma Gantt y Curva S por DM! 👇",
        ],
        "build_dm": lambda plataforma, kw: (
            "¡Hola colega! 👋 Aquí tienes el *Asistente de Cómputos Métricos + Cronograma Gantt y Curva S (EVM)* "
            "($22 USD — pago único, 100% offline, cero mensualidades).\n\n"
            "Incluye Excel Maestro de 5 pestañas vinculadas (Cómputos → Presupuesto → Gantt → Curva S nativa → Dashboard SPI/CPI) "
            "+ Prompt IA detector de partidas faltantes y Guía en 5 pasos.\n\n"
            f"👉 Actívalo aquí (Binance Pay, Zinli o Pago Móvil a tasa BCV):\n"
            f"{SITE_BASE_URL}/pago.html?producto=computos&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n\n"
            f"💡 También incluido en el Bundle Suite Completa (4 packs) por $69 (ahorras $35; Crédito Puente 100%):\n"
            f"{SITE_BASE_URL}/pago.html?producto=bundle_suite&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}"
        ),
    },
    {
        "route": "minicurso_7d",
        "keywords": ["curso", "minicurso", "clases", "7dias"],
        "public_replies": [
            "¡Listo! Te envié al DM el acceso al Mini-Curso IA Práctica para Oficina Técnica en 7 Días ($39 pago único) 🎓",
            "¡Enviado por privado! Revisa tu DM (o Solicitudes de mensajes) para ver el Mini-Curso 7D 📲",
            "¡Te acabo de pasar el enlace del Mini-Curso Grabado 7 Días + Workbook Offline por DM! 👇",
        ],
        "build_dm": lambda plataforma, kw: (
            "¡Hola colega! 👋 Aquí tienes el *Mini-Curso Grabado: IA Práctica para Oficina Técnica en 7 Días* "
            "($39 USD — pago único, acceso vitalicio descargable, cero mensualidades).\n\n"
            "Incluye 7 módulos HD 1080p (Arquitectura Cero Alucinaciones, Cómputos, APU, Obras Extras, Contratos, Curva S y Sistema Semanal) "
            "+ Workbook interactivo offline y 7 Prompts Maestros.\n\n"
            f"👉 Actívalo aquí (Binance Pay, Zinli o Pago Móvil a tasa BCV):\n"
            f"{SITE_BASE_URL}/pago.html?producto=minicurso&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n\n"
            f"💡 O llévate el Mini-Curso + los otros 3 packs en el Bundle Suite Completa por $69 (ahorras $35):\n"
            f"{SITE_BASE_URL}/pago.html?producto=bundle_suite&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}"
        ),
    },
    {
        "route": "combo",
        "keywords": ["combo"],
        "public_replies": [
            "¡Listo! Te envié al DM el enlace del Combo Completo (Kit + Auditor a $22 pago único) 🚀",
            "¡Enviado por privado! Revisa tu DM (o Solicitudes de mensajes) para ver el Combo Completo 📲",
            "¡Te acabo de pasar el acceso al Combo Completo por DM! Avísame si tienes dudas 👇",
        ],
        "build_dm": lambda plataforma, kw: (
            "¡Hola colega! 👋 Aquí tienes el acceso al *Combo Completo de Ingeniería Acelerada* "
            "($22 USD — pago único, sin mensualidades; ahorras $2 y tienes 100% Crédito Puente hacia la App Offline).\n\n"
            "Incluye:\n"
            "• Kit Auditoría de Obra (Excel 5 hojas con Tope 85% + Auditor APU + 7 Prompts)\n"
            "• Auditor de Licitaciones Pre-Sobre (Lector de Pliegos/Adendas + Semáforo ROJO/ÁMBAR/VERDE)\n\n"
            f"👉 Actívalo aquí (Binance Pay, Zinli o Pago Móvil a tasa BCV):\n"
            f"{SITE_BASE_URL}/pago.html?producto=combo&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n\n"
            "Si prefieres atención directa, escríbenos por aquí o al WhatsApp +58 424-4692964."
        ),
    },
    {
        "route": "auditor_licitaciones",
        "keywords": ["auditor", "pliego", "licitacion", "licitaciones"],
        "public_replies": [
            "¡Listo! Te envié al DM el acceso al Auditor de Licitaciones Pre-Sobre 📄",
            "¡Enviado por privado! Revisa tu DM (o Solicitudes de mensajes) para ver el Auditor Pre-Sobre 🛑",
            "¡Te acabo de mandar el enlace del Auditor de Licitaciones por DM! 👇",
        ],
        "build_dm": lambda plataforma, kw: (
            "¡Hola colega! 👋 Aquí tienes el acceso al *Auditor de Licitaciones Pre-Sobre* "
            "($19 USD — pago único, cero mensualidades).\n\n"
            "Te ayuda a revisar pliegos y adendas con citas exactas de página y validar solvencias, fianzas y presupuesto "
            "con Semáforo ROJO / ÁMBAR / VERDE antes de cerrar el sobre.\n\n"
            f"👉 Ver y activar Auditor ($19 pago único):\n"
            f"{SITE_BASE_URL}/pago.html?producto=auditor&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n\n"
            f"💡 También disponible en Combo con el Kit de Auditoría de Obra por $22 (ahorras $2):\n"
            f"{SITE_BASE_URL}/pago.html?producto=combo&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n\n"
            "Pagos por Binance Pay, Zinli o Pago Móvil (Bs. tasa BCV)."
        ),
    },
    {
        "route": "kit_auditoria",
        "keywords": ["kit", "apu", "tope"],
        "public_replies": [
            "¡Listo! Te envié al DM el acceso al Kit de Auditoría de Obra ($5 pago único) 📐",
            "¡Enviado por privado! Revisa tu DM (o Solicitudes de mensajes) para ver el Kit completo 📊",
            "¡Te acabo de mandar el enlace del Kit de Auditoría + Plantilla Gratis por DM! 👇",
        ],
        "build_dm": lambda plataforma, kw: (
            "¡Hola colega! 👋 Aquí tienes el *Kit de Auditoría de Obra* ($5 USD — pago único, entrega inmediata).\n\n"
            "Incluye Matriz Excel formulada de 5 hojas (Semáforo Tope 85%, Auditoría de APUs y Dashboard), "
            "verificador automático de inconsistencias y 7 Prompts Maestros para LuloWin, MaPreX y Cómputos.\n\n"
            f"👉 Actívalo aquí (Binance Pay, Zinli o Pago Móvil a tasa BCV):\n"
            f"{SITE_BASE_URL}/pago.html?producto=kit&utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n\n"
            f"🎁 Y si quieres empezar gratis ($0), descarga la Plantilla FCAS (LOTTT) aquí:\n"
            f"{SITE_BASE_URL}/recurso-gratis.html?utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}"
        ),
    },
    {
        "route": "recurso_gratis",
        "keywords": ["fcas", "plantilla", "checklist", "gratis", "valuacion"],
        "public_replies": [
            "¡Listo! Te envié al DM el enlace de descarga GRATIS de la Plantilla FCAS (LOTTT) 📊",
            "¡Enviado por privado! Revisa tu DM (o Solicitudes de mensajes) para descargarla gratis 🎁",
            "¡Te acabo de pasar la Plantilla FCAS + Checklist de 10 Puntos por DM! 👇",
        ],
        "build_dm": lambda plataforma, kw: (
            "¡Hola colega! 👋 Aquí tienes la descarga *GRATIS ($0)* de nuestra "
            "*Plantilla Excel Formulada de FCAS (LOTTT) + Checklist de 10 Puntos + 2 Prompts Anti-Alucinación*:\n\n"
            f"👉 Descárgala directo aquí:\n"
            f"{SITE_BASE_URL}/recurso-gratis.html?utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n\n"
            "Cuando quieras dar el siguiente paso, en la misma web tienes el Kit de Auditoría de Obra ($5) "
            "y el Combo Completo ($22), todos de pago único (Binance Pay, Zinli o Pago Móvil a tasa BCV)."
        ),
    },
    {
        "route": "app_demo",
        "keywords": ["app", "demo", "offline", "libro", "muestra", "enero"],
        "public_replies": [
            "¡Listo! Revisa tu DM, ahí te envié el acceso a la App Demo de Control de Obra 🚀",
            "¡Enviado por privado! Si aún no nos seguimos, revisa Solicitudes de mensajes 📲",
            "¡Te acabo de mandar el enlace de la App Offline por DM! Avísame qué te parece 👇",
        ],
        "build_dm": lambda plataforma, kw: (
            "¡Hola colega! 👋 Aquí tienes el acceso a la *App Demo Interactiva de Control de Obra* "
            "(100% offline en campo, fotos Antes/Durante/Después, Libro de Obra en PDF y salida limpia para valuaciones en Excel).\n\n"
            f"👉 Pruébala gratis aquí (PIN Campo: 1111 · PIN Dirección: 2222):\n"
            f"{DEMO_BASE_URL}?utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n\n"
            "Planes de *Pago Único (cero mensualidades)*:\n"
            "• Independiente (1 usuario): $49\n"
            "• Contratista (hasta 5 usuarios): $99\n"
            "• Licencia Propia (en tu nube): $190\n"
            "• Constructoras / B2B a medida: desde $800\n\n"
            "Aceptamos Binance Pay, Zinli y Pago Móvil (Bs. tasa BCV). Si quieres verla con tus partidas, respóndeme por aquí o al WhatsApp +58 424-4692964."
        ),
    },
    {
        "route": "catalogo_b2b",
        "keywords": ["obra", "catalogo", "planes", "precio", "precios", "b2b"],
        "public_replies": [
            "¡Listo! Te envié al DM el catálogo completo con los planes de Pago Único 🏗️",
            "¡Enviado por privado! Revisa tu DM (o Solicitudes de mensajes) para ver el catálogo y la Demo 📲",
            "¡Te acabo de pasar todos los recursos y planes sin mensualidades por DM! 👇",
        ],
        "build_dm": lambda plataforma, kw: (
            "¡Hola colega! 👋 Aquí tienes el resumen de nuestras herramientas de *Ingeniería Acelerada* "
            "(todos los planes son *Pago Único, cero mensualidades* — Binance Pay, Zinli o Pago Móvil a tasa BCV):\n\n"
            "• Plantilla FCAS (LOTTT) + Checklist 10 Puntos: GRATIS ($0)\n"
            "• Kit Auditoría de Obra ($5) · Auditor Licitaciones ($19) · Combo ($22)\n"
            "• Nueva Suite LATAM Offline: Contratos IA ($19) · Variaciones/Cierre ($24) · Cómputos/Curva S ($22) · Mini-Curso 7D ($39) · Bundle Completo ($69)\n"
            "• App Offline Control de Obra: $49 (Indep.) / $99 (Contratista 5 usu.) / $190 (Licencia Propia)\n"
            "• Implementación B2B a medida: desde $800\n\n"
            f"🌐 Catálogo completo: {SITE_BASE_URL}/?utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n"
            f"📲 Probar App Demo Gratis: {DEMO_BASE_URL}?utm_source={plataforma}&utm_medium=dm_reel&utm_campaign=comenta_{kw}\n"
            "💬 WhatsApp directo: +58 424-4692964"
        ),
    },
]

# Deduplicación ligera en memoria para reintentos de Meta
_seen_comments: deque[str] = deque(maxlen=2000)


def _normalize(text: str) -> str:
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in nfkd if unicodedata.category(ch) != "Mn")


def _match_route(text: str) -> Optional[Tuple[Dict[str, Any], str]]:
    normalized = _normalize(text)
    if not normalized:
        return None
    for route in PRODUCT_ROUTES:
        for kw in route["keywords"]:
            if re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", normalized):
                return route, kw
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


def _is_comment_not_found(resp: httpx.Response) -> bool:
    if resp.status_code >= 500:
        return True
    if resp.status_code != 400:
        return False
    try:
        err = (resp.json() or {}).get("error") or {}
        return err.get("error_subcode") == 2207007 or err.get("code") == 24
    except Exception:
        return "2207007" in resp.text or "Comment not found" in resp.text


async def _post_public_reply(
    client: httpx.AsyncClient,
    base: str,
    plataforma: str,
    comment_id: str,
    parent_id: str,
    public_reply: str,
    active_token: str,
) -> Tuple[bool, Optional[str]]:
    """Publica respuesta al comentario con reintentos ante propagación (2207007) y fallback a parent_id."""
    edge = "replies" if plataforma == "instagram" else "comments"
    auth_headers = {"Authorization": f"Bearer {active_token}"}

    attempts: List[Tuple[str, float, str]] = [
        (comment_id, 0.0, "bearer_json"),
        (comment_id, 2.5, "body_form"),
    ]
    if plataforma == "instagram" and parent_id and parent_id != comment_id:
        attempts.append((parent_id, 1.5, "body_form"))
    else:
        attempts.append((comment_id, 4.0, "body_form"))

    last_err: Optional[str] = None
    for idx, (target_id, delay, mode) in enumerate(attempts, start=1):
        if delay > 0:
            await asyncio.sleep(delay)
        reply_url = f"{base}/{target_id}/{edge}"
        try:
            if mode == "bearer_json":
                resp = await client.post(
                    reply_url,
                    headers=auth_headers,
                    json={"message": public_reply},
                )
            else:
                # access_token en el body (nunca en la URL para no exponerlo en logs)
                resp = await client.post(
                    reply_url,
                    data={"message": public_reply, "access_token": active_token},
                )
            if resp.status_code < 300:
                if idx > 1:
                    logger.info(
                        "Public reply succeeded on attempt %d (target=%s, mode=%s)",
                        idx,
                        target_id,
                        mode,
                    )
                return True, None
            last_err = f"public_reply(try {idx}, {mode}) {resp.status_code}: {resp.text[:250]}"
            if not _is_comment_not_found(resp):
                break
        except Exception as exc:
            last_err = f"public_reply(try {idx}) exc: {exc}"
    return False, last_err


async def _handle_comment_event(
    plataforma: str,
    comment_id: str,
    media_id: str,
    username: str,
    text: str,
    route: Dict[str, Any],
    keyword: str,
    parent_id: str = "",
) -> None:
    public_reply_sent = False
    dm_sent = False
    errors: list[str] = []

    public_reply = random.choice(route["public_replies"])
    dm_text = route["build_dm"](plataforma, keyword)

    active_token = (FB_PAGE_ACCESS_TOKEN or META_ACCESS_TOKEN) if plataforma == "facebook" else META_ACCESS_TOKEN
    if not active_token:
        errors.append("META_ACCESS_TOKEN / FB_PAGE_ACCESS_TOKEN no configurado en Railway")
    else:
        if plataforma == "instagram" and active_token.startswith("IG"):
            base = f"https://graph.instagram.com/{GRAPH_API_VERSION}"
        else:
            base = f"https://graph.facebook.com/{GRAPH_API_VERSION}"
        auth_headers = {"Authorization": f"Bearer {active_token}"}
        async with httpx.AsyncClient(timeout=15.0) as client:
            # 1. Mensaje privado primero (Meta Private Replies API) — entrega el enlace inmediato
            # y da ~1.5-2.5s de propagación al comentario en IG antes de la respuesta pública.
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

            # 2. Respuesta pública al comentario (con reintento backoff ante 2207007 y fallback parent_id)
            ok_pub, err_pub = await _post_public_reply(
                client=client,
                base=base,
                plataforma=plataforma,
                comment_id=comment_id,
                parent_id=parent_id,
                public_reply=public_reply,
                active_token=active_token,
            )
            public_reply_sent = ok_pub
            if err_pub:
                errors.append(err_pub)

    if errors:
        logger.warning(
            "Comment %s (%s, route=%s, kw=%s, parent=%s) errors: %s",
            comment_id,
            plataforma,
            route["route"],
            keyword,
            parent_id or "-",
            " | ".join(errors),
        )
    else:
        logger.info(
            "Comment %s (%s, route=%s, kw=%s) handled OK (DM + reply sent)",
            comment_id,
            plataforma,
            route["route"],
            keyword,
        )

    await _log_to_supabase(
        {
            "plataforma": plataforma,
            "comment_id": comment_id,
            "media_id": media_id,
            "username": username,
            "comment_text": text[:500],
            "keyword_matched": f"{route['route']}:{keyword}",
            "public_reply_sent": public_reply_sent,
            "dm_sent": dm_sent,
            "error_detail": " | ".join(errors)[:1000] if errors else None,
        }
    )


@app.get("/")
async def root():
    return {
        "service": "Ingeniería Acelerada — Meta Multi-Product Webhook",
        "version": "2.2.0",
        "status": "running",
        "endpoints": ["/health", "/webhook", "/metrics/snapshot"],
    }


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "version": "2.2.0",
        "meta_token_configured": bool(META_ACCESS_TOKEN),
        "fb_page_token_configured": bool(FB_PAGE_ACCESS_TOKEN),
        "ig_user_configured": bool(IG_USER_ID),
        "fb_page_configured": bool(FB_PAGE_ID),
        "supabase_logging_configured": bool(SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY),
        "routes": {r["route"]: r["keywords"] for r in PRODUCT_ROUTES},
        "site_base_url": SITE_BASE_URL,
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
                parent_id = str(value.get("parent_id") or "")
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
                matched = _match_route(text)
                if matched:
                    route, kw = matched
                    _seen_comments.append(comment_id)
                    background_tasks.add_task(
                        _handle_comment_event,
                        "instagram",
                        comment_id,
                        media_id,
                        username,
                        text,
                        route,
                        kw,
                        parent_id,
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
                matched = _match_route(text)
                if matched:
                    route, kw = matched
                    _seen_comments.append(comment_id)
                    background_tasks.add_task(
                        _handle_comment_event,
                        "facebook",
                        comment_id,
                        media_id,
                        username,
                        text,
                        route,
                        kw,
                    )

    return {"status": "received"}


async def _graph_get(
    client: httpx.AsyncClient,
    path: str,
    token: str,
    params: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not token:
        return None, "Token no configurado en Railway"
    host = "graph.instagram.com" if token.startswith("IG") else "graph.facebook.com"
    url = f"https://{host}/{GRAPH_API_VERSION}/{path.lstrip('/')}"
    try:
        resp = await client.get(
            url,
            headers={"Authorization": f"Bearer {token}"},
            params=params or {},
        )
        if resp.status_code < 300:
            return resp.json(), None
        return None, f"HTTP {resp.status_code}: {resp.text[:250]}"
    except Exception as exc:
        return None, str(exc)


async def _collect_meta_metrics(days: int) -> Dict[str, Any]:
    until_dt = datetime.now(timezone.utc)
    since_dt = until_dt - timedelta(days=days)
    since_ts = int(since_dt.timestamp())
    until_ts = int(until_dt.timestamp())

    ig_out: Dict[str, Any] = {"ig_user_id": IG_USER_ID, "errors": []}
    fb_out: Dict[str, Any] = {"fb_page_id": FB_PAGE_ID, "errors": []}

    async with httpx.AsyncClient(timeout=20.0) as client:
        # --- INSTAGRAM ---
        if not META_ACCESS_TOKEN or not IG_USER_ID:
            ig_out["errors"].append("META_ACCESS_TOKEN o IG_USER_ID no configurado")
        else:
            prof, err = await _graph_get(
                client,
                IG_USER_ID,
                META_ACCESS_TOKEN,
                {"fields": "username,followers_count,follows_count,media_count"},
            )
            if err:
                ig_out["errors"].append(f"profile: {err}")
            else:
                ig_out["profile"] = prof

            acct_ins, err = await _graph_get(
                client,
                f"{IG_USER_ID}/insights",
                META_ACCESS_TOKEN,
                {
                    "metric": "reach,profile_views,accounts_engaged,total_interactions",
                    "metric_type": "total_value",
                    "period": "day",
                    "since": since_ts,
                    "until": until_ts,
                },
            )
            if err:
                ig_out["errors"].append(f"account_insights: {err}")
            else:
                summary: Dict[str, Any] = {}
                for item in (acct_ins or {}).get("data", []):
                    tv = (item.get("total_value") or {}).get("value")
                    if tv is None:
                        tv = sum(
                            (v.get("value") or 0)
                            for v in item.get("values", [])
                            if isinstance(v.get("value"), (int, float))
                        )
                    summary[item.get("name")] = tv
                ig_out["account_insights"] = summary

            media_resp, err = await _graph_get(
                client,
                f"{IG_USER_ID}/media",
                META_ACCESS_TOKEN,
                {
                    "fields": "id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count",
                    "limit": 25,
                },
            )
            if err:
                ig_out["errors"].append(f"media: {err}")
            else:
                ig_posts: List[Dict[str, Any]] = []
                for m in (media_resp or {}).get("data", []):
                    ts_str = m.get("timestamp", "")
                    try:
                        ts = datetime.strptime(ts_str, "%Y-%m-%dT%H:%M:%S%z")
                    except Exception:
                        ts = None
                    if ts and ts < since_dt:
                        continue

                    ins_data: Dict[str, Any] = {}
                    m_ins, m_err = await _graph_get(
                        client,
                        f"{m['id']}/insights",
                        META_ACCESS_TOKEN,
                        {"metric": "reach,saved,shares,views"},
                    )
                    if m_err:
                        m_ins, _ = await _graph_get(
                            client,
                            f"{m['id']}/insights",
                            META_ACCESS_TOKEN,
                            {"metric": "reach,saved,shares"},
                        )
                    for item in (m_ins or {}).get("data", []):
                        vals = item.get("values") or []
                        if vals:
                            ins_data[item["name"]] = vals[0].get("value")

                    likes = m.get("like_count") or 0
                    comments = m.get("comments_count") or 0
                    saved = ins_data.get("saved") or 0
                    shares = ins_data.get("shares") or 0
                    ig_posts.append(
                        {
                            "id": m["id"],
                            "timestamp": ts_str,
                            "type": m.get("media_product_type") or m.get("media_type"),
                            "caption_preview": (m.get("caption") or "").replace("\n", " ")[:90],
                            "permalink": m.get("permalink"),
                            "likes": likes,
                            "comments": comments,
                            "reach": ins_data.get("reach"),
                            "views": ins_data.get("views"),
                            "saved": saved,
                            "shares": shares,
                            "engagement_score": saved * 3 + shares * 3 + comments * 2 + likes,
                        }
                    )
                ig_posts.sort(key=lambda x: x["engagement_score"], reverse=True)
                ig_out["posts_last_period"] = ig_posts
                if ig_posts:
                    ig_out["winner"] = ig_posts[0]
                    ig_out["loser"] = ig_posts[-1]

        # --- FACEBOOK PAGE ---
        fb_token = FB_PAGE_ACCESS_TOKEN or META_ACCESS_TOKEN
        if not fb_token or not FB_PAGE_ID:
            fb_out["errors"].append("FB_PAGE_ACCESS_TOKEN o FB_PAGE_ID no configurado")
        else:
            page, err = await _graph_get(
                client,
                FB_PAGE_ID,
                fb_token,
                {"fields": "name,followers_count,fan_count,link"},
            )
            if err:
                fb_out["errors"].append(f"page_info: {err}")
            else:
                fb_out["page"] = page

            p_ins, err = await _graph_get(
                client,
                f"{FB_PAGE_ID}/insights",
                fb_token,
                {
                    "metric": "page_impressions_unique,page_post_engagements,page_views_total",
                    "period": "day",
                    "since": since_ts,
                    "until": until_ts,
                },
            )
            if err:
                fb_out["errors"].append(f"page_insights: {err}")
            else:
                fb_summary: Dict[str, Any] = {}
                for item in (p_ins or {}).get("data", []):
                    total = sum(
                        (v.get("value") or 0)
                        for v in item.get("values", [])
                        if isinstance(v.get("value"), (int, float))
                    )
                    fb_summary[item["name"]] = total
                fb_out["page_insights"] = fb_summary

            posts_resp, err = await _graph_get(
                client,
                f"{FB_PAGE_ID}/published_posts",
                fb_token,
                {
                    "fields": "id,message,created_time,permalink_url,shares,comments.summary(true).limit(0),reactions.summary(true).limit(0)",
                    "since": since_ts,
                    "limit": 20,
                },
            )
            if err:
                fb_out["errors"].append(f"published_posts: {err}")
            else:
                fb_posts: List[Dict[str, Any]] = []
                for p in (posts_resp or {}).get("data", []):
                    reactions = ((p.get("reactions") or {}).get("summary") or {}).get("total_count", 0)
                    comments = ((p.get("comments") or {}).get("summary") or {}).get("total_count", 0)
                    shares = (p.get("shares") or {}).get("count", 0)
                    fb_posts.append(
                        {
                            "id": p.get("id"),
                            "created_time": p.get("created_time"),
                            "message_preview": (p.get("message") or "").replace("\n", " ")[:90],
                            "permalink": p.get("permalink_url"),
                            "reactions": reactions,
                            "comments": comments,
                            "shares": shares,
                            "engagement_score": shares * 3 + comments * 2 + reactions,
                        }
                    )
                fb_posts.sort(key=lambda x: x["engagement_score"], reverse=True)
                fb_out["posts_last_period"] = fb_posts
                if fb_posts:
                    fb_out["winner"] = fb_posts[0]
                    fb_out["loser"] = fb_posts[-1]

    return {
        "generated_at_utc": until_dt.isoformat(),
        "window_days": days,
        "since_utc": since_dt.isoformat(),
        "instagram": ig_out,
        "facebook": fb_out,
    }


async def _save_metrics_snapshot(report: Dict[str, Any]) -> bool:
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        return False
    url = f"{SUPABASE_URL}/rest/v1/meta_metricas_snapshots"
    headers = {
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "return=minimal",
    }
    ig_prof = (report.get("instagram") or {}).get("profile") or {}
    fb_page = (report.get("facebook") or {}).get("page") or {}
    all_errors = (report.get("instagram") or {}).get("errors", []) + (report.get("facebook") or {}).get("errors", [])
    row = {
        "window_days": report.get("window_days", 7),
        "ig_followers": ig_prof.get("followers_count"),
        "ig_media_count": ig_prof.get("media_count"),
        "fb_followers": fb_page.get("followers_count") or fb_page.get("fan_count"),
        "has_errors": bool(all_errors),
        "payload": report,
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, headers=headers, json=row)
            if resp.status_code < 300:
                return True
            logger.warning("Supabase metrics snapshot status %s: %s", resp.status_code, resp.text[:300])
    except Exception as exc:
        logger.warning("Supabase metrics snapshot error: %s", exc)
    return False


@app.post("/metrics/snapshot")
async def create_metrics_snapshot(
    days: int = Query(default=7, ge=1, le=90),
    x_metrics_token: Optional[str] = Header(default=None, alias="X-Metrics-Token"),
):
    if not x_metrics_token or not METRICS_API_KEY or not hmac.compare_digest(x_metrics_token.strip(), METRICS_API_KEY):
        raise HTTPException(status_code=403, detail="Invalid X-Metrics-Token")

    report = await _collect_meta_metrics(days)
    saved = await _save_metrics_snapshot(report)
    ig = report["instagram"]
    fb = report["facebook"]
    return {
        "status": "ok",
        "version": "2.2.0",
        "saved_to_supabase": saved,
        "window_days": days,
        "ig_followers": (ig.get("profile") or {}).get("followers_count"),
        "ig_posts_count": len(ig.get("posts_last_period") or []),
        "fb_followers": (fb.get("page") or {}).get("followers_count") or (fb.get("page") or {}).get("fan_count"),
        "fb_posts_count": len(fb.get("posts_last_period") or []),
        "ig_errors_count": len(ig.get("errors") or []),
        "fb_errors_count": len(fb.get("errors") or []),
    }

