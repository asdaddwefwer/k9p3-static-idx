from __future__ import annotations

import datetime as dt
import json
import pathlib
import time
import urllib.error
import urllib.request
from typing import Any

from .parser import BEIJING_TZ, parse_detail_page, parse_ranking_page

BASE_URL = "https://hongguoduanju.com"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Strictly AI and comic boards only; live-action board is intentionally excluded.
BOARDS = {
    "ai": {"label": "AI剧热播榜", "path": "hot-ai-drama"},
    "comic": {"label": "漫剧热播榜", "path": "hot-comic-drama"},
}


def current_slot(now_bj: dt.datetime) -> str:
    if now_bj.hour < 13:
        return "早班"
    if now_bj.hour < 19:
        return "午班"
    return "晚班"


def fetch_html(url: str, timeout: int = 20, retries: int = 2) -> str:
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "zh-CN,zh;q=0.9",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            last_err = err
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    assert last_err is not None
    raise last_err


def _read_json(path: pathlib.Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def _write_json(path: pathlib.Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    tmp.replace(path)


def merge_slot_into_snapshot(
    existing: dict[str, Any] | None,
    *,
    date_str: str,
    slot: str,
    fetched_at: str,
    boards: dict[str, Any],
    items: dict[str, Any],
    errors: list[dict[str, str]],
    requests: int,
) -> dict[str, Any]:
    slots = list((existing or {}).get("slots") or [])
    slots.append(
        {
            "slot": slot,
            "fetched_at": fetched_at,
            "requests": requests,
            "error_count": len(errors),
        }
    )
    # Keep latest 12 slot runs per day to stay compact.
    slots = slots[-12:]
    return {
        "schema": 1,
        "date": date_str,
        "slot": slot,
        "fetched_at": fetched_at,
        "boards": boards,
        "items": items,
        "slots": slots,
        "errors": errors,
        "requests": requests,
    }


def _recently_dropped_ids(
    snapshots_dir: pathlib.Path,
    today: dt.date,
    current_ids: set[str],
    days: int = 14,
) -> set[str]:
    dropped: set[str] = set()
    cutoff = today - dt.timedelta(days=days)
    if not snapshots_dir.exists():
        return dropped
    for file in sorted(snapshots_dir.glob("*.json")):
        try:
            snap_date = dt.date.fromisoformat(file.stem)
        except ValueError:
            continue
        if snap_date < cutoff or snap_date >= today:
            continue
        snap = _read_json(file, {})
        for board_data in (snap.get("boards") or {}).values():
            for row in (board_data.get("items") or []):
                sid = str(row.get("id") or "")
                if sid and sid not in current_ids:
                    dropped.add(sid)
    return dropped


def collect(
    data_dir: pathlib.Path,
    *,
    max_pages: int = 5,
    detail_delay: float = 0.65,
    fetch_details: bool = True,
) -> dict[str, Any]:
    now_utc = dt.datetime.now(dt.timezone.utc)
    now_bj = now_utc.astimezone(BEIJING_TZ)
    date_str = now_bj.strftime("%Y-%m-%d")
    today = now_bj.date()
    slot = current_slot(now_bj)
    fetched_at = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

    snapshots_dir = data_dir / "snapshots"
    catalog_path = data_dir / "catalog.json"
    catalog: dict[str, dict[str, Any]] = _read_json(catalog_path, {})
    snap_path = snapshots_dir / f"{date_str}.json"
    existing_snap = _read_json(snap_path, None)

    errors: list[dict[str, str]] = []
    request_count = 0
    boards_out: dict[str, Any] = {}
    items_out: dict[str, dict[str, Any]] = {}
    current_ids: set[str] = set()

    for board_key, cfg in BOARDS.items():
        board_rows: list[dict[str, Any]] = []
        seen_on_board: set[str] = set()
        updated_text = ""
        total_pages = max_pages
        for page in range(1, max_pages + 1):
            if page > total_pages:
                break
            url = f"{BASE_URL}/rank/{cfg['path']}" + (f"?page={page}" if page > 1 else "")
            try:
                request_count += 1
                html = fetch_html(url)
                parsed = parse_ranking_page(html, cfg["path"])
                if page == 1:
                    updated_text = parsed["updated_text"]
                    total_pages = min(max_pages, parsed["total_pages"])
                for row in parsed["rows"]:
                    sid = row["id"]
                    if sid in seen_on_board:
                        continue
                    seen_on_board.add(sid)
                    current_ids.add(sid)
                    board_rows.append(
                        {"id": sid, "rank": row["rank"], "heat": row["heat"]}
                    )
                    item = items_out.setdefault(
                        sid,
                        {
                            "title": row["title"],
                            "tags": row["row_tags"][:3],
                            "status_tags": row["status_tags"],
                            "heat": row["heat"],
                            "heat_exact": False,
                            "fav": row["fav"],
                            "like": row["like"],
                            "rating": row["rating"],
                            "rating_count": row["rating_count"],
                            "review_count": None,
                            "share": row["share"],
                            "episodes": row["episodes"],
                            "online_date": "",
                            "types": [],
                            "boards": [],
                        },
                    )
                    if board_key not in item["types"]:
                        item["types"].append(board_key)
                    if board_key not in item["boards"]:
                        item["boards"].append(board_key)
                    if row["heat"] > (item.get("heat") or 0):
                        item["heat"] = row["heat"]
                    if row["fav"] > (item.get("fav") or 0):
                        item["fav"] = row["fav"]
                    if row["like"] > (item.get("like") or 0):
                        item["like"] = row["like"]
                    if row["rating"] and not item.get("rating"):
                        item["rating"] = row["rating"]
                    if row["rating_count"] > (item.get("rating_count") or 0):
                        item["rating_count"] = row["rating_count"]
                    if row["episodes"] > (item.get("episodes") or 0):
                        item["episodes"] = row["episodes"]

                    cat = catalog.setdefault(
                        sid,
                        {
                            "id": sid,
                            "title": row["title"],
                            "cover": row["cover"],
                            "synopsis": row["description"],
                            "tags": row["row_tags"][:6],
                            "types": [],
                            "episodes": row["episodes"],
                            "online_date": "",
                            "cast": [],
                            "adapt_hint": False,
                            "adapt_work": "",
                            "adapt_author": "",
                            "first_seen": date_str,
                            "last_seen": date_str,
                        },
                    )
                    cat["title"] = row["title"] or cat["title"]
                    cat["last_seen"] = date_str
                    if row["cover"] and not cat.get("cover"):
                        cat["cover"] = row["cover"]
                    if row["description"] and not cat.get("synopsis"):
                        cat["synopsis"] = row["description"]
                    if board_key not in cat["types"]:
                        cat["types"].append(board_key)
                if page < total_pages:
                    time.sleep(0.35)
            except Exception as err:
                errors.append(
                    {
                        "stage": f"board:{board_key}:p{page}",
                        "id": "",
                        "message": str(err)[:240],
                    }
                )
                break

        board_rows.sort(key=lambda r: r["rank"])
        boards_out[board_key] = {
            "label": cfg["label"],
            "updated_text": updated_text,
            "items": board_rows,
        }

    # Include recently dropped AI/comic titles (past 14 days) so trend curves stay smooth.
    dropped_ids = _recently_dropped_ids(snapshots_dir, today, current_ids, days=14)
    # Cap dropped detail fetches so runtime stays predictable (<= 5 min).
    detail_ids = sorted(current_ids) + sorted(dropped_ids)[:40]

    if fetch_details:
        for sid in detail_ids:
            try:
                if detail_delay > 0:
                    time.sleep(detail_delay)
                request_count += 1
                html = fetch_html(f"{BASE_URL}/detail?series_id={sid}")
                detail = parse_detail_page(html, sid)
            except Exception as err:
                errors.append(
                    {"stage": "detail", "id": sid, "message": str(err)[:240]}
                )
                continue

            cat = catalog.setdefault(
                sid,
                {
                    "id": sid,
                    "title": detail["title"],
                    "cover": detail["cover"],
                    "synopsis": detail["synopsis"],
                    "tags": detail["tags"],
                    "types": [],
                    "episodes": detail["episodes"],
                    "online_date": detail["online_date"],
                    "cast": detail["cast"],
                    "adapt_hint": detail["adapt_hint"],
                    "adapt_work": detail["adapt_work"],
                    "adapt_author": detail["adapt_author"],
                    "first_seen": date_str,
                    "last_seen": date_str,
                },
            )
            if detail["title"]:
                cat["title"] = detail["title"]
            if detail["cover"]:
                cat["cover"] = detail["cover"]
            if detail["synopsis"]:
                cat["synopsis"] = detail["synopsis"]
            if detail["tags"]:
                cat["tags"] = detail["tags"]
            if detail["episodes"] > 0:
                cat["episodes"] = detail["episodes"]
            if detail["online_date"]:
                cat["online_date"] = detail["online_date"]
            if detail["cast"]:
                cat["cast"] = detail["cast"]
            cat["adapt_hint"] = bool(detail["adapt_hint"])
            cat["adapt_work"] = detail["adapt_work"]
            cat["adapt_author"] = detail["adapt_author"]
            if sid in current_ids:
                cat["last_seen"] = date_str

            item = items_out.setdefault(
                sid,
                {
                    "title": cat["title"],
                    "tags": cat["tags"][:3],
                    "status_tags": [],
                    "heat": 0,
                    "heat_exact": False,
                    "fav": 0,
                    "like": 0,
                    "rating": None,
                    "rating_count": 0,
                    "review_count": None,
                    "share": 0,
                    "episodes": cat["episodes"],
                    "online_date": cat["online_date"],
                    "types": list(cat.get("types") or []),
                    "boards": [],
                },
            )
            if detail["tags"]:
                item["tags"] = detail["tags"][:3]
            if detail["heat_exact"] is not None:
                item["heat"] = detail["heat_exact"]
                item["heat_exact"] = True
            if detail["fav"] is not None:
                item["fav"] = detail["fav"]
            if detail["like"] is not None:
                item["like"] = detail["like"]
            if detail["rating"] is not None:
                item["rating"] = detail["rating"]
            if detail["rating_count"] is not None:
                item["rating_count"] = detail["rating_count"]
            if detail["review_count"] is not None:
                item["review_count"] = detail["review_count"]
            if detail["episodes"] > 0:
                item["episodes"] = detail["episodes"]
            if detail["online_date"]:
                item["online_date"] = detail["online_date"]

    # If a board failed completely on this run, fall back to previous slot from same day if available.
    if existing_snap:
        prev_boards = existing_snap.get("boards") or {}
        for board_key in BOARDS:
            if not boards_out.get(board_key, {}).get("items") and prev_boards.get(board_key, {}).get("items"):
                boards_out[board_key] = prev_boards[board_key]
        prev_items = existing_snap.get("items") or {}
        for sid, prev_item in prev_items.items():
            if sid not in items_out:
                items_out[sid] = prev_item

    snapshot = merge_slot_into_snapshot(
        existing_snap,
        date_str=date_str,
        slot=slot,
        fetched_at=fetched_at,
        boards=boards_out,
        items=items_out,
        errors=errors,
        requests=request_count,
    )
    _write_json(snap_path, snapshot)
    _write_json(catalog_path, catalog)
    return snapshot
