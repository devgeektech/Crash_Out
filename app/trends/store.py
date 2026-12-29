"""
Agent 0 persistence: Postgres/pgvector when DATABASE_URL is set, else JSON files.

Tables (best-effort create):
  agent0_raw_items, agent0_pitch_runs, agent0_episode_topics, generated_pitches
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.paths import OUTPUT_DIR
from app.trends.schema import normalize_pitch_run, today_run_date

logger = logging.getLogger(__name__)

AGENT0_DIR = os.path.join(OUTPUT_DIR, "agent0")
AGENT0_RAW_DIR = os.path.join(AGENT0_DIR, "raw")
AGENT0_PITCHES_DIR = os.path.join(AGENT0_DIR, "pitches")
AGENT0_TOPICS_DIR = os.path.join(AGENT0_DIR, "topics")

LATEST_RUN_PATH = os.path.join(AGENT0_DIR, "latest_pitch_run.json")
MANUAL_BRIEFS_PATH = os.path.join(AGENT0_DIR, "manual_briefs.json")
MANUAL_BRIEFS_LIMIT = 50
EPISODE_TOPICS_PATH = os.path.join(AGENT0_TOPICS_DIR, "episode_topics.json")
LEGACY_EPISODE_TOPICS_PATH = os.path.join(AGENT0_DIR, "episode_topics.json")


def _ensure_dir() -> None:
    os.makedirs(AGENT0_DIR, exist_ok=True)
    os.makedirs(AGENT0_RAW_DIR, exist_ok=True)
    os.makedirs(AGENT0_PITCHES_DIR, exist_ok=True)
    os.makedirs(AGENT0_TOPICS_DIR, exist_ok=True)


def prune_agent0_history(retention_days: int = 7) -> int:
    """
    Remove raw scrapes and pitch archives older than retention_days.
    Preserves latest_pitch_run.json and topic definitions.
    """
    deleted_count = 0
    cutoff = time.time() - (retention_days * 86400)
    for folder in (AGENT0_RAW_DIR, AGENT0_PITCHES_DIR, AGENT0_DIR):
        if not os.path.isdir(folder):
            continue
        for fname in os.listdir(folder):
            # Only prune dated archives like raw_*.json and pitch_run_*.json
            if not (fname.startswith("raw_") or fname.startswith("pitch_run_")):
                continue
            if not fname.endswith(".json"):
                continue
            fpath = os.path.join(folder, fname)
            if os.path.isfile(fpath):
                try:
                    if os.path.getmtime(fpath) < cutoff:
                        os.remove(fpath)
                        deleted_count += 1
                except Exception as exc:
                    logger.debug("Failed pruning %s: %s", fpath, exc)
    if deleted_count > 0:
        logger.info("Agent 0 storage prune: cleaned %d historical files older than %d days", deleted_count, retention_days)
    return deleted_count


def _database_url() -> str:
    return (os.getenv("DATABASE_URL") or "").strip()


def _parse_vector(raw: Any) -> List[float]:
    """Safely convert pgvector string or list representation to a List[float]."""
    if not raw:
        return []
    if isinstance(raw, (list, tuple)):
        try:
            return [float(x) for x in raw]
        except (ValueError, TypeError):
            return []
    if isinstance(raw, str):
        cleaned = raw.strip()
        if cleaned.startswith("[") and cleaned.endswith("]"):
            cleaned = cleaned[1:-1]
        if not cleaned:
            return []
        try:
            return [float(x.strip()) for x in cleaned.split(",") if x.strip()]
        except (ValueError, TypeError):
            return []
    return []


def _pg_conn():
    url = _database_url()
    if not url:
        return None
    try:
        import psycopg2  # type: ignore

        return psycopg2.connect(url)
    except Exception as exc:
        logger.warning("Postgres unavailable (%s); using file store", exc)
        return None


def init_store() -> None:
    """Create tables / extension when Postgres is configured."""
    _ensure_dir()
    conn = _pg_conn()
    if not conn:
        return
    try:
        has_vector = False
        with conn, conn.cursor() as cur:
            try:
                cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
                has_vector = True
            except Exception:
                # Extension not installed on system; fall back gracefully to text/JSON storage
                conn.rollback()
                logger.info("pgvector extension not installed in Postgres; using text/JSON embedding fallback")

        with conn, conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS agent0_pitch_runs (
                    id SERIAL PRIMARY KEY,
                    run_date TEXT NOT NULL,
                    payload JSONB NOT NULL,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS agent0_raw_items (
                    id SERIAL PRIMARY KEY,
                    run_date TEXT NOT NULL,
                    layer TEXT,
                    title TEXT,
                    payload JSONB NOT NULL,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            embedding_type = "vector(1536)" if has_vector else "TEXT"
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS agent0_episode_topics (
                    episode_id TEXT PRIMARY KEY,
                    title TEXT,
                    embedding {embedding_type},
                    label_text TEXT,
                    approved_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            # Dedicated table for generated pitch uniqueness & validation
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS generated_pitches (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    run_date TEXT NOT NULL,
                    rank INT,
                    headline TEXT NOT NULL,
                    youth_sentiment_summary TEXT,
                    crash_out_angle TEXT NOT NULL,
                    proposed_merch_hook TEXT,
                    sensitivity_flag TEXT DEFAULT 'SAFE',
                    consensus_score FLOAT DEFAULT 0.0,
                    sources JSONB,
                    score_breakdown JSONB,
                    embedding {embedding_type},
                    created_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            if has_vector:
                for table_name in ("generated_pitches", "agent0_episode_topics"):
                    cur.execute(
                        """
                        SELECT data_type
                        FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND table_name = %s
                          AND column_name = 'embedding'
                        """,
                        (table_name,),
                    )
                    column = cur.fetchone()
                    if column and column[0] == "text":
                        cur.execute(
                            f"""
                            ALTER TABLE {table_name}
                            ALTER COLUMN embedding TYPE vector(1536)
                            USING CASE
                                WHEN embedding IS NULL OR btrim(embedding) = '' THEN NULL
                                ELSE embedding::vector
                            END
                            """
                        )
                cur.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_pitches_embedding 
                    ON generated_pitches USING hnsw (embedding vector_cosine_ops)
                    """
                )
                cur.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_agent0_topics_embedding
                    ON agent0_episode_topics USING hnsw (embedding vector_cosine_ops)
                    """
                )
        logger.info("Agent 0 Postgres store ready (vector_support=%s)", has_vector)
    except Exception as exc:
        logger.warning("Agent 0 Postgres init failed: %s", exc)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def save_pitch_run(run: Dict[str, Any]) -> Dict[str, Any]:
    cleaned = normalize_pitch_run(
        list(run.get("pitches") or []),
        run_date=str(run.get("run_date") or today_run_date()),
        meta=run.get("meta") if isinstance(run.get("meta"), dict) else {},
    )
    cleaned["generated_at"] = run.get("generated_at") or time.time()
    _ensure_dir()
    
    # 1. Update active pointer for dashboard
    with open(LATEST_RUN_PATH, "w", encoding="utf-8") as f:
        json.dump(cleaned, f, indent=2, ensure_ascii=False)
        
    # 2. Save dated and timestamped archives into pitches/
    time_str = datetime.now().strftime("%H%M%S")
    dated_archive = os.path.join(AGENT0_PITCHES_DIR, f"pitch_run_{cleaned['run_date']}.json")
    snapshot_archive = os.path.join(AGENT0_PITCHES_DIR, f"pitch_run_{cleaned['run_date']}_{time_str}.json")
    
    with open(dated_archive, "w", encoding="utf-8") as f:
        json.dump(cleaned, f, indent=2, ensure_ascii=False)
    with open(snapshot_archive, "w", encoding="utf-8") as f:
        json.dump(cleaned, f, indent=2, ensure_ascii=False)
        
    # Keep legacy root dated archive for backward compatibility
    legacy_archive = os.path.join(AGENT0_DIR, f"pitch_run_{cleaned['run_date']}.json")
    try:
        with open(legacy_archive, "w", encoding="utf-8") as f:
            json.dump(cleaned, f, indent=2, ensure_ascii=False)
    except Exception:
        pass

    # Prune historical files older than 7 days
    try:
        prune_agent0_history(retention_days=7)
    except Exception as exc:
        logger.debug("History prune error: %s", exc)

    conn = _pg_conn()
    if conn:
        try:
            with conn, conn.cursor() as cur:
                stored_payload = {key: value for key, value in cleaned.items() if key != "run_date"}
                cur.execute(
                    """
                    INSERT INTO agent0_pitch_runs (run_date, payload)
                    VALUES (%s, %s)
                    ON CONFLICT (run_date, md5((payload - 'generated_at' - 'run_date')::text))
                    DO NOTHING
                    """,
                    (cleaned["run_date"], json.dumps(stored_payload)),
                )
                # Compute embeddings if any are missing before persisting to generated_pitches
                pitches_list = cleaned.get("pitches") or []
                missing_indices = [
                    i for i, p in enumerate(pitches_list)
                    if not (isinstance(p.get("embedding"), list) and len(p.get("embedding")) == 1536)
                ]
                if missing_indices:
                    try:
                        from app.trends.cluster import embed_texts
                        texts_to_embed = [
                            f"{pitches_list[idx].get('episode_name') or pitches_list[idx].get('headline') or ''}. "
                            f"{pitches_list[idx].get('comedy_angle') or pitches_list[idx].get('youth_sentiment_summary') or ''} "
                            f"{pitches_list[idx].get('possible_storyline') or pitches_list[idx].get('crash_out_angle') or ''}"
                            for idx in missing_indices
                        ]
                        computed = embed_texts(texts_to_embed)
                        if computed and len(computed) == len(missing_indices):
                            for idx, emb_val in zip(missing_indices, computed):
                                pitches_list[idx]["embedding"] = emb_val
                    except Exception as emb_err:
                        logger.debug("Automatic pitch embedding generation note: %s", emb_err)

                # Store individual pitches into generated_pitches
                for p in pitches_list:
                    emb = p.get("embedding")
                    vec = _parse_vector(emb)
                    vec_str = f"[{','.join(str(x) for x in vec)}]" if len(vec) == 1536 else None
                    cur.execute(
                        """
                        INSERT INTO generated_pitches 
                        (run_date, rank, headline, youth_sentiment_summary, crash_out_angle, 
                         proposed_merch_hook, sensitivity_flag, consensus_score, sources, score_breakdown, embedding)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (run_date, lower(btrim(headline))) DO UPDATE SET
                            rank = EXCLUDED.rank,
                            youth_sentiment_summary = EXCLUDED.youth_sentiment_summary,
                            crash_out_angle = EXCLUDED.crash_out_angle,
                            proposed_merch_hook = EXCLUDED.proposed_merch_hook,
                            sensitivity_flag = EXCLUDED.sensitivity_flag,
                            consensus_score = EXCLUDED.consensus_score,
                            sources = EXCLUDED.sources,
                            score_breakdown = EXCLUDED.score_breakdown,
                            embedding = COALESCE(EXCLUDED.embedding, generated_pitches.embedding)
                        """,
                        (
                            cleaned["run_date"],
                            p.get("rank"),
                            p.get("episode_name") or p.get("headline") or "",
                            p.get("comedy_angle") or p.get("youth_sentiment_summary") or "",
                            p.get("possible_storyline") or p.get("crash_out_angle") or "",
                            p.get("merch_punchline")
                            or p.get("episode_name")
                            or p.get("proposed_merch_hook")
                            or "",
                            p.get("sensitivity_flag") or "SAFE",
                            p.get("consensus_score") or 0.0,
                            json.dumps(p.get("sources") or {}),
                            json.dumps(p.get("score_breakdown") or {}),
                            vec_str,
                        ),
                    )
        except Exception as exc:
            logger.warning("Failed to persist pitch run to Postgres: %s", exc)
        finally:
            conn.close()
    return cleaned


def find_similar_pitches(
    embedding: Any,
    *,
    threshold: float = 0.88,
    limit: int = 5,
    days: int = 14,
) -> List[Dict[str, Any]]:
    """
    Search historical pitches using pgvector cosine similarity (<=> operator).
    Returns pitches with similarity (1 - distance) >= threshold.
    Default 0.88 = near-duplicate only (avoids overkill dedupe).
    """
    vec = _parse_vector(embedding)
    if not vec or len(vec) != 1536:
        return []
    conn = _pg_conn()
    if not conn:
        return []
    similar: List[Dict[str, Any]] = []
    vec_str = f"[{','.join(str(x) for x in vec)}]"
    try:
        with conn, conn.cursor() as cur:
            # Note: 1 - (embedding <=> vec) is cosine similarity
            cur.execute(
                """
                SELECT 
                    id, headline, crash_out_angle, run_date,
                    1 - (embedding <=> %s::vector) AS similarity
                FROM generated_pitches
                WHERE embedding IS NOT NULL
                  AND created_at >= NOW() - (%s || ' days')::interval
                  AND 1 - (embedding <=> %s::vector) >= %s
                ORDER BY embedding <=> %s::vector ASC
                LIMIT %s;
                """,
                (vec_str, str(int(days)), vec_str, threshold, vec_str, limit),
            )
            for row in cur.fetchall() or []:
                similar.append({
                    "id": str(row[0]),
                    "headline": row[1],
                    "crash_out_angle": row[2],
                    "run_date": str(row[3] or ""),
                    "similarity": round(float(row[4]), 4),
                })
    except Exception as exc:
        logger.debug("pgvector similarity search failed: %s", exc)
        similar = _similar_pitches_from_text(vec, threshold=threshold, limit=limit, days=days)
    finally:
        conn.close()
    return similar


def _similar_pitches_from_text(
    vec: List[float],
    *,
    threshold: float,
    limit: int,
    days: int,
) -> List[Dict[str, Any]]:
    """Compare text embeddings in Python when the pgvector extension is unavailable."""
    from app.trends.cluster import cosine

    conn = _pg_conn()
    if not conn:
        return []
    matches: List[Dict[str, Any]] = []
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, headline, crash_out_angle, run_date, embedding
                FROM generated_pitches
                WHERE embedding IS NOT NULL
                  AND btrim(embedding::text) <> ''
                  AND created_at >= NOW() - (%s || ' days')::interval
                """,
                (str(int(days)),),
            )
            for row in cur.fetchall() or []:
                stored = _parse_vector(row[4])
                if len(stored) != len(vec):
                    continue
                similarity = cosine(vec, stored)
                if similarity >= threshold:
                    matches.append({
                        "id": str(row[0]),
                        "headline": row[1],
                        "crash_out_angle": row[2],
                        "run_date": str(row[3] or ""),
                        "similarity": round(float(similarity), 4),
                    })
    except Exception as exc:
        logger.debug("text embedding similarity search failed: %s", exc)
    finally:
        conn.close()
    matches.sort(key=lambda item: item["similarity"], reverse=True)
    return matches[: max(1, int(limit))]


def load_recent_pitches_for_dedup(days: int = 14) -> List[Dict[str, Any]]:
    """
    Load recent pitches from the last `days` days (from Postgres generated_pitches
    and local pitch run JSON archives) to supply historical context for LLM prompt
    exclusion and deduplication.
    """
    recent: List[Dict[str, Any]] = []
    conn = _pg_conn()
    if conn:
        try:
            with conn, conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, headline, crash_out_angle, youth_sentiment_summary, run_date, embedding
                    FROM generated_pitches
                    WHERE created_at >= NOW() - (%s || ' days')::interval
                    ORDER BY created_at DESC;
                    """,
                    (str(int(days)),),
                )
                for row in cur.fetchall() or []:
                    vec = _parse_vector(row[5])
                    recent.append({
                        "id": str(row[0]),
                        "headline": row[1] or "",
                        "crash_out_angle": row[2] or "",
                        "youth_sentiment_summary": row[3] or "",
                        "run_date": str(row[4] or ""),
                        "embedding": vec,
                    })
        except Exception as exc:
            logger.debug("Failed to load recent pitches from Postgres: %s", exc)
        finally:
            conn.close()

    if not recent:
        from app.paths import AGENT0_PITCHES_DIR
        if os.path.isdir(AGENT0_PITCHES_DIR):
            for fname in sorted(os.listdir(AGENT0_PITCHES_DIR), reverse=True)[:days]:
                if fname.endswith(".json"):
                    fpath = os.path.join(AGENT0_PITCHES_DIR, fname)
                    try:
                        with open(fpath, "r", encoding="utf-8") as fh:
                            data = json.load(fh)
                            for p in data.get("pitches") or []:
                                recent.append({
                                    "headline": p.get("headline") or "",
                                    "crash_out_angle": p.get("crash_out_angle") or "",
                                    "youth_sentiment_summary": p.get("youth_sentiment_summary") or "",
                                    "run_date": data.get("run_date") or "",
                                    "embedding": _parse_vector(p.get("embedding")),
                                })
                    except Exception:
                        pass
    return recent


def load_latest_pitch_run() -> Optional[Dict[str, Any]]:
    conn = _pg_conn()
    if conn:
        try:
            with conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT run_date, payload FROM agent0_pitch_runs ORDER BY created_at DESC LIMIT 1"
                )
                row = cur.fetchone()
                if row and row[1]:
                    payload = row[1]
                    if isinstance(payload, str):
                        payload = json.loads(payload)
                    if isinstance(payload, dict) and payload.get("pitches"):
                        payload.setdefault("run_date", str(row[0] or ""))
                        return payload
        except Exception as exc:
            logger.debug("Postgres latest run read failed: %s", exc)
        finally:
            conn.close()
    if not os.path.exists(LATEST_RUN_PATH):
        return None
    try:
        with open(LATEST_RUN_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("pitches"):
            return data
    except Exception as exc:
        logger.warning("Failed to read latest pitch run: %s", exc)
    return None


def load_manual_briefs() -> List[Dict[str, Any]]:
    """Topics pasted by the user on Trend Research, kept apart from scraped feeds."""
    if not os.path.exists(MANUAL_BRIEFS_PATH):
        return []
    try:
        with open(MANUAL_BRIEFS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:
        logger.warning("manual brief load failed: %s", exc)
        return []
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    return [it for it in items if isinstance(it, dict) and it.get("manual")]


def save_manual_brief(
    brief: str,
    *,
    title: str = "",
    user_id: Optional[int] = None,
    origin: str = "manual",
) -> Dict[str, Any]:
    """Store a pasted topic brief as a research item and return it.

    ``origin`` is "manual" (Manual topic) or "suggestion" (website suggestion).
    """
    import hashlib
    import uuid

    text = " ".join((brief or "").split())
    if not text:
        raise ValueError("Paste a summary or brief about the topic first.")
    heading = " ".join((title or "").split())
    if not heading:
        first = re_split_sentence(text)
        heading = first
    manual_id = uuid.uuid4().hex[:12]
    item = {
        "title": heading,
        "snippet": text,
        "summary": text,
        "layer": "A",
        "outlet": "Manual brief",
        "source": "Manual brief",
        "url": f"manual://brief/{manual_id}",
        "manual": True,
        "manual_id": manual_id,
        "origin": origin,
        "user_id": user_id,
        "score": 1,
        "fetched_at": time.time(),
        "run_date": today_run_date(),
    }
    item["content_hash"] = hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()[:16]
    _ensure_dir()
    items = [item] + load_manual_briefs()
    _write_manual_briefs(items[:MANUAL_BRIEFS_LIMIT])
    return item


def _write_manual_briefs(items: List[Dict[str, Any]]) -> None:
    _ensure_dir()
    tmp = MANUAL_BRIEFS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"items": items}, f, ensure_ascii=False)
    os.replace(tmp, MANUAL_BRIEFS_PATH)


def clear_manual_briefs_from_board(before: float) -> int:
    """Hide pasted topics saved up to ``before`` from Trend Research.

    The briefs and their pitches are kept; only the research board drops them.
    """
    items = load_manual_briefs()
    changed = 0
    for it in items:
        if not it.get("cleared") and float(it.get("fetched_at") or 0) <= before:
            it["cleared"] = True
            changed += 1
    if changed:
        _write_manual_briefs(items)
    return changed


def cleared_brief_urls() -> set:
    return {str(it.get("url")) for it in load_manual_briefs() if it.get("cleared")}


def delete_manual_brief(*, url: str = "", manual_id: str = "") -> bool:
    """Remove one pasted topic from Trend Research."""
    want_url = str(url or "").strip()
    want_id = str(manual_id or "").strip()
    if not want_url and not want_id:
        return False
    items = load_manual_briefs()
    kept = []
    removed = False
    for item in items:
        same_url = want_url and str(item.get("url") or "") == want_url
        same_id = want_id and str(item.get("manual_id") or "") == want_id
        if same_url or same_id:
            removed = True
            continue
        kept.append(item)
    if removed:
        _write_manual_briefs(kept)
    return removed


def re_split_sentence(text: str) -> str:
    import re

    parts = re.split(r"(?<=[.!?])\s+|\n", text.strip(), maxsplit=1)
    return (parts[0] if parts else text).strip()


def _with_manual_briefs(bundle: Dict[str, Any]) -> Dict[str, Any]:
    manual = load_manual_briefs()
    if not manual:
        return bundle
    items = list(manual) + [
        it for it in (bundle.get("items") or []) if not (isinstance(it, dict) and it.get("manual"))
    ]
    out = dict(bundle)
    out["items"] = items
    out["count"] = len(items)
    return out


def load_raw_items(run_date: Optional[str] = None) -> Dict[str, Any]:
    """
    Load archived raw Agent 0 items for a run date.
    Falls back to the most recent raw_*.json under outputs/agent0/raw/.
    Manually pasted topic briefs are included so they can become pitches.
    """
    return _with_manual_briefs(_load_scraped_raw_items(run_date))


def _load_scraped_raw_items(run_date: Optional[str] = None) -> Dict[str, Any]:
    _ensure_dir()
    day = (run_date or today_run_date()).strip()
    candidates = [
        os.path.join(AGENT0_RAW_DIR, f"raw_{day}.json"),
        os.path.join(AGENT0_DIR, f"raw_{day}.json"),
    ]
    for path in candidates:
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                return {
                    "run_date": str(data.get("run_date") or day),
                    "count": int(data.get("count") or len(data.get("items") or [])),
                    "items": list(data.get("items") or []),
                }
        except Exception as exc:
            logger.debug("raw item load failed for %s: %s", path, exc)

    # Fallback: newest snapshot in raw dir
    try:
        files = [
            os.path.join(AGENT0_RAW_DIR, name)
            for name in os.listdir(AGENT0_RAW_DIR)
            if name.startswith("raw_") and name.endswith(".json")
        ]
        files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for path in files[:8]:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and isinstance(data.get("items"), list) and data["items"]:
                    return {
                        "run_date": str(data.get("run_date") or day),
                        "count": int(data.get("count") or len(data.get("items") or [])),
                        "items": list(data.get("items") or []),
                    }
            except Exception:
                continue
    except Exception as exc:
        logger.debug("raw item fallback scan failed: %s", exc)

    return {"run_date": day, "count": 0, "items": []}


def save_raw_items(run_date: str, items: List[Dict[str, Any]]) -> None:
    _ensure_dir()
    time_str = datetime.now().strftime("%H%M%S")
    dated_path = os.path.join(AGENT0_RAW_DIR, f"raw_{run_date}.json")
    snapshot_path = os.path.join(AGENT0_RAW_DIR, f"raw_{run_date}_{time_str}.json")
    payload = {"run_date": run_date, "count": len(items), "items": items[:300]}
    try:
        with open(dated_path, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        with open(snapshot_path, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        # Keep legacy root dated copy for backward compatibility
        legacy_path = os.path.join(AGENT0_DIR, f"raw_{run_date}.json")
        with open(legacy_path, "w", encoding="utf-8") as f:
            json.dump(payload, f)
    except Exception as exc:
        logger.debug("raw item file save failed: %s", exc)
    conn = _pg_conn()
    if not conn:
        return
    try:
        with conn, conn.cursor() as cur:
            for it in items[:300]:
                if str(it.get("layer") or "").strip().upper() == "C":
                    continue
                layer = str(it.get("layer") or "")
                stored = {
                    key: value
                    for key, value in it.items()
                    if key not in {"title", "layer"}
                }
                raw = stored.get("raw")
                if isinstance(raw, dict) and str(raw.get("layer") or "") == layer and "layer" in raw:
                    stored["raw"] = {key: value for key, value in raw.items() if key != "layer"}
                cur.execute(
                    """
                    INSERT INTO agent0_raw_items (run_date, layer, title, payload)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (run_date, coalesce(layer, ''), coalesce(title, ''), md5((payload - 'fetched_at')::text))
                    DO NOTHING
                    """,
                    (
                        run_date,
                        layer,
                        str(it.get("title") or "")[:500],
                        json.dumps(stored),
                    ),
                )
    except Exception as exc:
        logger.debug("raw item pg save failed: %s", exc)
    finally:
        conn.close()


def remember_episode_topic(
    episode_id: str,
    *,
    title: str,
    label: str,
    embedding: Optional[List[float]] = None,
) -> None:
    _ensure_dir()
    topics = _load_episode_topics_file()
    topics[episode_id] = {
        "episode_id": episode_id,
        "title": title,
        "label": label,
        "label_text": label,
        "embedding": embedding,
        "approved_at": time.time(),
    }
    # Keep 90 days-ish by count
    if len(topics) > 200:
        ordered = sorted(topics.items(), key=lambda kv: float(kv[1].get("approved_at") or 0))
        topics = dict(ordered[-200:])
    with open(EPISODE_TOPICS_PATH, "w", encoding="utf-8") as f:
        json.dump(topics, f, indent=2)

    conn = _pg_conn()
    if not conn:
        return
    try:
        with conn, conn.cursor() as cur:
            if embedding and len(embedding) in (1536, 3072):
                # Only write vector when dimension matches common OpenAI sizes; else label only
                dim = len(embedding)
                if dim == 1536:
                    vec_str = "[" + ",".join(str(float(x)) for x in embedding) + "]"
                    cur.execute(
                        """
                        INSERT INTO agent0_episode_topics (episode_id, title, label_text, embedding)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (episode_id) DO UPDATE
                        SET title=EXCLUDED.title, label_text=EXCLUDED.label_text,
                            embedding=EXCLUDED.embedding, approved_at=NOW()
                        """,
                        (episode_id, title, label, vec_str),
                    )
                else:
                    cur.execute(
                        """
                        INSERT INTO agent0_episode_topics (episode_id, title, label_text)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (episode_id) DO UPDATE
                        SET title=EXCLUDED.title, label_text=EXCLUDED.label_text,
                            approved_at=NOW()
                        """,
                        (episode_id, title, label),
                    )
            else:
                cur.execute(
                    """
                    INSERT INTO agent0_episode_topics (episode_id, title, label_text)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (episode_id) DO UPDATE
                    SET title=EXCLUDED.title, label_text=EXCLUDED.label_text,
                        approved_at=NOW()
                    """,
                    (episode_id, title, label),
                )
    except Exception as exc:
        logger.debug("episode topic pg save failed: %s", exc)
    finally:
        conn.close()


def _load_episode_topics_file() -> Dict[str, Any]:
    for path in (EPISODE_TOPICS_PATH, LEGACY_EPISODE_TOPICS_PATH):
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
    return {}


def load_prior_topic_embeddings(days: int = 30) -> List[Tuple[str, List[float]]]:
    """
    Return list of (label_or_id, embedding_or_empty) for 30-day dedupe.
    Empty embedding means cluster.py should Jaccard on the label string.
    """
    cutoff = time.time() - days * 86400
    results: List[Tuple[str, List[float]]] = []

    conn = _pg_conn()
    if conn:
        try:
            with conn, conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT episode_id, label_text, embedding
                    FROM agent0_episode_topics
                    WHERE approved_at >= NOW() - (%s || ' days')::interval
                    """,
                    (str(int(days)),),
                )
                for episode_id, label_text, embedding in cur.fetchall() or []:
                    vec = _parse_vector(embedding) if embedding is not None else []
                    results.append((str(label_text or episode_id), vec))
        except Exception as exc:
            logger.debug("prior topic pg read failed: %s", exc)
        finally:
            conn.close()
        if results:
            return results

    for episode_id, row in _load_episode_topics_file().items():
        if float(row.get("approved_at") or 0) < cutoff:
            continue
        emb = row.get("embedding") or []
        if not isinstance(emb, list):
            emb = []
        label = str(row.get("label") or row.get("label_text") or row.get("title") or episode_id)
        results.append((label, [float(x) for x in emb] if emb else []))
    return results
