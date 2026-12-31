#!/usr/bin/env python3
"""
Extrae métricas semanales (últimos 7 días) de Instagram (@ingenieriaacelerada)
y Facebook Page (Ingeniería Acelerada) usando la Graph API oficial de Meta.

Variables de entorno requeridas:
  META_ACCESS_TOKEN      Token de Meta (con instagram_basic, instagram_manage_insights,
                         pages_read_engagement, read_insights; nunca se imprime).
Variables opcionales:
  FB_PAGE_ACCESS_TOKEN   Token de Página FB (si es distinto a META_ACCESS_TOKEN).
  IG_USER_ID             Default: 17841444066883436
  FB_PAGE_ID             Default: 1148512368354291
  GRAPH_API_VERSION      Default: v22.0
  DAYS                   Ventana en días (default: 7)
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple


GRAPH_VERSION = os.getenv("GRAPH_API_VERSION", "v22.0").strip()
IG_USER_ID = os.getenv("IG_USER_ID", "17841444066883436").strip()
FB_PAGE_ID = os.getenv("FB_PAGE_ID", "1148512368354291").strip()
META_TOKEN = os.getenv("META_ACCESS_TOKEN", "").strip()
FB_TOKEN = os.getenv("FB_PAGE_ACCESS_TOKEN", "").strip() or META_TOKEN
DAYS = int(os.getenv("DAYS", "7"))


def graph_get(path: str, token: str, params: Optional[Dict[str, Any]] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not token:
        return None, "Token no configurado"
    qs = urllib.parse.urlencode(params or {})
    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{path.lstrip('/')}"
    if qs:
        url = f"{url}?{qs}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8")), None
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:300]
        return None, f"HTTP {e.code}: {body}"
    except Exception as exc:
        return None, str(exc)


def fetch_instagram_metrics(since_dt: datetime, until_dt: datetime) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ig_user_id": IG_USER_ID, "errors": []}
    if not META_TOKEN:
        out["errors"].append("META_ACCESS_TOKEN no configurado en el entorno")
        return out

    # 1. Perfil básico
    prof, err = graph_get(
        IG_USER_ID,
        META_TOKEN,
        {"fields": "username,followers_count,follows_count,media_count"},
    )
    if err:
        out["errors"].append(f"profile: {err}")
    else:
        out["profile"] = prof

    # 2. Insights de cuenta (últimos N días)
    since_ts = int(since_dt.timestamp())
    until_ts = int(until_dt.timestamp())
    acct_ins, err = graph_get(
        f"{IG_USER_ID}/insights",
        META_TOKEN,
        {
            "metric": "reach,profile_views,accounts_engaged,total_interactions",
            "metric_type": "total_value",
            "period": "day",
            "since": since_ts,
            "until": until_ts,
        },
    )
    if err:
        # Fallback a métrica mínima `reach` por día si alguna métrica falla
        acct_ins2, err2 = graph_get(
            f"{IG_USER_ID}/insights",
            META_TOKEN,
            {"metric": "reach", "period": "day", "since": since_ts, "until": until_ts},
        )
        if err2:
            out["errors"].append(f"account_insights: {err}")
        else:
            out["account_insights"] = acct_ins2.get("data", [])
    else:
        summary = {}
        for item in acct_ins.get("data", []):
            name = item.get("name")
            tv = (item.get("total_value") or {}).get("value")
            if tv is None:
                tv = sum((v.get("value") or 0) for v in item.get("values", []) if isinstance(v.get("value"), (int, float)))
            summary[name] = tv
        out["account_insights"] = summary

    # 3. Publicaciones recientes + insights por pieza
    media_resp, err = graph_get(
        f"{IG_USER_ID}/media",
        META_TOKEN,
        {
            "fields": "id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count",
            "limit": 25,
        },
    )
    if err:
        out["errors"].append(f"media: {err}")
        return out

    posts: List[Dict[str, Any]] = []
    for m in (media_resp or {}).get("data", []):
        ts_str = m.get("timestamp", "")
        try:
            ts = datetime.strptime(ts_str, "%Y-%m-%dT%H:%M:%S%z")
        except Exception:
            ts = None
        if ts and ts < since_dt:
            continue

        # Insights individuales (reach, saved, shares, views)
        ins_data: Dict[str, Any] = {}
        m_ins, m_err = graph_get(
            f"{m['id']}/insights",
            META_TOKEN,
            {"metric": "reach,saved,shares,views"},
        )
        if m_err:
            # Fallback sin `views` para posts antiguos/v22
            m_ins2, _ = graph_get(
                f"{m['id']}/insights",
                META_TOKEN,
                {"metric": "reach,saved,shares"},
            )
            m_ins = m_ins2
        for item in (m_ins or {}).get("data", []):
            vals = item.get("values") or []
            if vals:
                ins_data[item["name"]] = vals[0].get("value")

        likes = m.get("like_count") or 0
        comments = m.get("comments_count") or 0
        saved = ins_data.get("saved") or 0
        shares = ins_data.get("shares") or 0
        score = saved * 3 + shares * 3 + comments * 2 + likes
        posts.append(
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
                "engagement_score": score,
            }
        )

    posts.sort(key=lambda x: x["engagement_score"], reverse=True)
    out["posts_last_period"] = posts
    if posts:
        out["winner"] = posts[0]
        out["loser"] = posts[-1]
    return out


def fetch_facebook_metrics(since_dt: datetime, until_dt: datetime) -> Dict[str, Any]:
    out: Dict[str, Any] = {"fb_page_id": FB_PAGE_ID, "errors": []}
    if not FB_TOKEN:
        out["errors"].append("FB_PAGE_ACCESS_TOKEN / META_ACCESS_TOKEN no configurado")
        return out

    # 1. Página básica
    page, err = graph_get(
        FB_PAGE_ID,
        FB_TOKEN,
        {"fields": "name,followers_count,fan_count,link"},
    )
    if err:
        out["errors"].append(f"page_info: {err}")
    else:
        out["page"] = page

    # 2. Insights de Página (últimos N días)
    since_ts = int(since_dt.timestamp())
    until_ts = int(until_dt.timestamp())
    p_ins, err = graph_get(
        f"{FB_PAGE_ID}/insights",
        FB_TOKEN,
        {
            "metric": "page_impressions_unique,page_post_engagements,page_views_total",
            "period": "day",
            "since": since_ts,
            "until": until_ts,
        },
    )
    if err:
        out["errors"].append(f"page_insights: {err}")
    else:
        summary = {}
        for item in (p_ins or {}).get("data", []):
            total = sum((v.get("value") or 0) for v in item.get("values", []) if isinstance(v.get("value"), (int, float)))
            summary[item["name"]] = total
        out["page_insights"] = summary

    # 3. Posts publicados en los últimos N días
    posts_resp, err = graph_get(
        f"{FB_PAGE_ID}/published_posts",
        FB_TOKEN,
        {
            "fields": "id,message,created_time,permalink_url,shares,comments.summary(true).limit(0),reactions.summary(true).limit(0)",
            "since": since_ts,
            "limit": 20,
        },
    )
    if err:
        out["errors"].append(f"published_posts: {err}")
    else:
        fb_posts = []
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
        out["posts_last_period"] = fb_posts
        if fb_posts:
            out["winner"] = fb_posts[0]
            out["loser"] = fb_posts[-1]

    return out


def main() -> int:
    until_dt = datetime.now(timezone.utc)
    since_dt = until_dt - timedelta(days=DAYS)
    report = {
        "generated_at_utc": until_dt.isoformat(),
        "window_days": DAYS,
        "since_utc": since_dt.isoformat(),
        "instagram": fetch_instagram_metrics(since_dt, until_dt),
        "facebook": fetch_facebook_metrics(since_dt, until_dt),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
