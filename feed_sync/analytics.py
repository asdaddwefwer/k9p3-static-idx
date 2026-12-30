from __future__ import annotations

import datetime as dt
import json
import pathlib
from collections import Counter, defaultdict
from itertools import combinations
from typing import Any

from .collector import BOARDS

MIN_HEAT_FOR_RATE = 100_000
NEW_DRAMA_MAX_AGE_DAYS = 7
POTENTIAL_WEIGHTS = {
    "fav_delta": 0.35,
    "heat_rate": 0.25,
    "rank_gain": 0.20,
    "rating": 0.20,
}


def _read_json(path: pathlib.Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: pathlib.Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )


def _days_between(older: str, newer: str) -> int:
    try:
        d1 = dt.date.fromisoformat(older)
        d2 = dt.date.fromisoformat(newer)
        return max(0, (d2 - d1).days)
    except ValueError:
        return 0


def _age_days(online_date: str, ref_date: str) -> int | None:
    if not online_date:
        return None
    try:
        d1 = dt.date.fromisoformat(online_date)
        d2 = dt.date.fromisoformat(ref_date)
        return max(0, (d2 - d1).days)
    except ValueError:
        return None


def _percentiles(values: dict[str, float]) -> dict[str, float]:
    if not values:
        return {}
    if len(values) == 1:
        only_key = next(iter(values))
        return {only_key: 100.0}
    ordered = sorted(values.items(), key=lambda kv: kv[1])
    n = len(ordered)
    ranks: dict[str, float] = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and ordered[j + 1][1] == ordered[i][1]:
            j += 1
        avg_pos = (i + j) / 2.0
        pct = round((avg_pos / (n - 1)) * 100.0, 1)
        for k in range(i, j + 1):
            ranks[ordered[k][0]] = pct
        i = j + 1
    return ranks


def _episode_bucket(episodes: int) -> str:
    if episodes <= 0:
        return "未知"
    if episodes < 45:
        return "<45集"
    if episodes <= 60:
        return "45-60集"
    if episodes <= 90:
        return "61-90集"
    return ">90集"


def _age_bucket(age: int | None) -> str:
    if age is None:
        return "未知"
    if age <= 3:
        return "3天内"
    if age <= 7:
        return "4-7天"
    if age <= 14:
        return "8-14天"
    if age <= 30:
        return "15-30天"
    return "30天以上"


def _load_snapshots(data_dir: pathlib.Path) -> list[dict[str, Any]]:
    snap_dir = data_dir / "snapshots"
    if not snap_dir.exists():
        return []
    snaps: list[dict[str, Any]] = []
    for file in sorted(snap_dir.glob("*.json")):
        try:
            snaps.append(_read_json(file, {}))
        except (json.JSONDecodeError, OSError):
            continue
    snaps.sort(key=lambda s: str(s.get("date") or ""))
    return [s for s in snaps if s.get("date")]


def _board_rank_map(snap: dict[str, Any] | None, board_key: str) -> dict[str, int]:
    if not snap:
        return {}
    board = (snap.get("boards") or {}).get(board_key) or {}
    return {
        str(row["id"]): int(row["rank"])
        for row in (board.get("items") or [])
        if row.get("id") and isinstance(row.get("rank"), int)
    }


def _compute_tag_analytics(
    board_rows: list[dict[str, Any]],
    prev7_board_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    total = len(board_rows)
    total_heat = sum(max(0, int(r.get("heat") or 0)) for r in board_rows) or 1
    tag_counts: Counter[str] = Counter()
    tag_heat: Counter[str] = Counter()
    tag_ranks: defaultdict[str, list[int]] = defaultdict(list)
    tag_new_counts: Counter[str] = Counter()
    tag_old_counts: Counter[str] = Counter()
    tag_fav_deltas: defaultdict[str, list[float]] = defaultdict(list)
    pair_counts: Counter[tuple[str, str]] = Counter()
    pair_heat: defaultdict[tuple[str, str], list[int]] = defaultdict(list)
    ep_buckets: Counter[str] = Counter()
    age_buckets: Counter[str] = Counter()

    new_total = 0
    old_total = 0
    for r in board_rows:
        is_new = bool(r.get("is_new_drama"))
        if is_new:
            new_total += 1
        else:
            old_total += 1
        ep_buckets[_episode_bucket(int(r.get("episodes") or 0))] += 1
        age_buckets[_age_bucket(r.get("age_days"))] += 1
        tags = list(dict.fromkeys([t for t in (r.get("tags") or [])[:3] if t]))
        for tag in tags:
            tag_counts[tag] += 1
            tag_heat[tag] += max(0, int(r.get("heat") or 0))
            if r.get("rank"):
                tag_ranks[tag].append(int(r["rank"]))
            if is_new:
                tag_new_counts[tag] += 1
            else:
                tag_old_counts[tag] += 1
            if r.get("fav_delta") is not None:
                tag_fav_deltas[tag].append(float(r["fav_delta"]))
        for a, b in combinations(sorted(tags), 2):
            pair_counts[(a, b)] += 1
            pair_heat[(a, b)].append(max(0, int(r.get("heat") or 0)))

    prev7_counts: Counter[str] = Counter()
    prev7_heat: Counter[str] = Counter()
    prev7_total_heat = sum(max(0, int(r.get("heat") or 0)) for r in prev7_board_rows) or 1
    for r in prev7_board_rows:
        for tag in list(dict.fromkeys([t for t in (r.get("tags") or [])[:3] if t])):
            prev7_counts[tag] += 1
            prev7_heat[tag] += max(0, int(r.get("heat") or 0))

    ranking: list[dict[str, Any]] = []
    for tag, count in tag_counts.most_common():
        heat_share = round(tag_heat[tag] / total_heat * 100.0, 2)
        prev_share = round(prev7_heat[tag] / prev7_total_heat * 100.0, 2) if prev7_board_rows else heat_share
        avg_rank = round(sum(tag_ranks[tag]) / len(tag_ranks[tag]), 1) if tag_ranks[tag] else None
        avg_fav_delta = (
            round(sum(tag_fav_deltas[tag]) / len(tag_fav_deltas[tag]), 1)
            if tag_fav_deltas[tag]
            else None
        )
        new_share = tag_new_counts[tag] / new_total if new_total else 0.0
        old_share = tag_old_counts[tag] / old_total if old_total else 0.0
        over_index = round(new_share / old_share, 2) if old_share > 0 else (2.0 if new_share > 0 else 0.0)
        ranking.append(
            {
                "tag": tag,
                "count": count,
                "count_share": round(count / total * 100.0, 2) if total else 0.0,
                "heat": tag_heat[tag],
                "heat_share": heat_share,
                "momentum_7d": round(heat_share - prev_share, 2),
                "count_delta_7d": count - prev7_counts[tag] if prev7_board_rows else 0,
                "avg_rank": avg_rank,
                "avg_fav_delta": avg_fav_delta,
                "new_count": tag_new_counts[tag],
                "over_index": over_index,
            }
        )

    rising = sorted(ranking, key=lambda x: (x["momentum_7d"], x["heat_share"]), reverse=True)[:12]
    cooling = sorted(ranking, key=lambda x: (x["momentum_7d"], -x["heat_share"]))[:12]
    new_cluster = sorted(
        [x for x in ranking if x["new_count"] > 0],
        key=lambda x: (x["over_index"], x["new_count"]),
        reverse=True,
    )[:12]
    pairs = [
        {
            "pair": f"{a} + {b}",
            "count": cnt,
            "avg_heat": round(sum(pair_heat[(a, b)]) / len(pair_heat[(a, b)]))
            if pair_heat[(a, b)]
            else 0,
        }
        for (a, b), cnt in pair_counts.most_common(20)
    ]

    return {
        "total": total,
        "new_drama_count": new_total,
        "tags": ranking,
        "rising": rising,
        "cooling": cooling,
        "new_cluster": new_cluster,
        "pairs": pairs,
        "episode_buckets": [
            {"label": label, "count": ep_buckets[label]}
            for label in ("<45集", "45-60集", "61-90集", ">90集", "未知")
        ],
        "age_buckets": [
            {"label": label, "count": age_buckets[label]}
            for label in ("3天内", "4-7天", "8-14天", "15-30天", "30天以上", "未知")
        ],
    }


def build_site(data_dir: pathlib.Path, out_dir: pathlib.Path) -> dict[str, Any]:
    snaps = _load_snapshots(data_dir)
    catalog: dict[str, dict[str, Any]] = _read_json(data_dir / "catalog.json", {})
    api_dir = out_dir / "data" / "hongguo"
    dramas_dir = api_dir / "dramas"
    api_dir.mkdir(parents=True, exist_ok=True)
    dramas_dir.mkdir(parents=True, exist_ok=True)

    if not snaps:
        status = {
            "latest_date": "",
            "slot": "",
            "fetched_at": "",
            "history_days": 0,
            "tracked_count": 0,
            "boards": {},
            "errors": [],
            "requests": 0,
        }
        _write_json(api_dir / "status.json", status)
        return status

    latest = snaps[-1]
    latest_date = str(latest["date"])
    prev = snaps[-2] if len(snaps) >= 2 else None
    gap_days = _days_between(str(prev["date"]), latest_date) if prev else 0

    prev7 = None
    if len(snaps) >= 2:
        target = dt.date.fromisoformat(latest_date) - dt.timedelta(days=7)
        for snap in snaps[:-1]:
            if dt.date.fromisoformat(str(snap["date"])) <= target:
                prev7 = snap

    # Precompute streak, best rank, ever seen per (board, series_id)
    ever_seen: dict[str, set[str]] = {k: set() for k in BOARDS}
    best_rank_by_board: dict[str, dict[str, int]] = {k: {} for k in BOARDS}
    streak_by_board: dict[str, dict[str, int]] = {k: {} for k in BOARDS}
    drama_history: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)

    for snap in snaps:
        sdate = str(snap["date"])
        sitems = snap.get("items") or {}
        rank_maps = {k: _board_rank_map(snap, k) for k in BOARDS}
        for k in BOARDS:
            rmap = rank_maps[k]
            for sid, r in rmap.items():
                ever_seen[k].add(sid)
                prev_best = best_rank_by_board[k].get(sid)
                if prev_best is None or r < prev_best:
                    best_rank_by_board[k][sid] = r
            # update streak
            active_now = set(rmap.keys())
            for sid in list(streak_by_board[k].keys()):
                if sid not in active_now:
                    streak_by_board[k][sid] = 0
            for sid in active_now:
                streak_by_board[k][sid] = streak_by_board[k].get(sid, 0) + 1

        all_ids = set(sitems.keys())
        for k in BOARDS:
            all_ids.update(rank_maps[k].keys())
        for sid in all_ids:
            it = sitems.get(sid) or {}
            drama_history[sid].append(
                {
                    "date": sdate,
                    "heat": int(it.get("heat") or 0),
                    "fav": int(it.get("fav") or 0),
                    "like": int(it.get("like") or 0),
                    "rating": it.get("rating"),
                    "rank_ai": rank_maps["ai"].get(sid),
                    "rank_comic": rank_maps["comic"].get(sid),
                }
            )

    prev_items = (prev.get("items") or {}) if prev else {}
    prev7_items = (prev7.get("items") or {}) if prev7 else {}
    latest_items = latest.get("items") or {}

    boards_payload: dict[str, Any] = {}
    board_rows_by_key: dict[str, list[dict[str, Any]]] = {}
    prev7_rows_by_key: dict[str, list[dict[str, Any]]] = {}
    all_current_entries: dict[str, dict[str, Any]] = {}

    for board_key, cfg in BOARDS.items():
        bdata = (latest.get("boards") or {}).get(board_key) or {}
        prev_ranks = _board_rank_map(prev, board_key)
        prior_ever: set[str] = set()
        for snap in snaps[:-1]:
            prior_ever.update(_board_rank_map(snap, board_key).keys())

        rows: list[dict[str, Any]] = []
        current_ids: set[str] = set()
        for entry in bdata.get("items") or []:
            sid = str(entry.get("id") or "")
            if not sid:
                continue
            current_ids.add(sid)
            rank = int(entry.get("rank") or 0)
            it = latest_items.get(sid) or {}
            cat = catalog.get(sid) or {}
            heat = int(it.get("heat") or entry.get("heat") or 0)
            fav = int(it.get("fav") or 0)
            like = int(it.get("like") or 0)
            rating = it.get("rating")
            episodes = int(it.get("episodes") or cat.get("episodes") or 0)
            online_date = str(it.get("online_date") or cat.get("online_date") or "")
            age = _age_days(online_date, latest_date)
            status_tags = list(it.get("status_tags") or [])
            is_new_drama = (age is not None and age <= NEW_DRAMA_MAX_AGE_DAYS) or (
                "新剧" in status_tags
            )

            prev_it = prev_items.get(sid) if prev else None
            heat_delta = None
            heat_rate = None
            fav_delta = None
            like_delta = None
            if prev_it and gap_days > 0:
                prev_heat = int(prev_it.get("heat") or 0)
                prev_fav = int(prev_it.get("fav") or 0)
                prev_like = int(prev_it.get("like") or 0)
                heat_delta = round((heat - prev_heat) / gap_days)
                if prev_heat >= MIN_HEAT_FOR_RATE:
                    heat_rate = round((heat_delta / prev_heat) * 100.0, 2)
                fav_delta = round((fav - prev_fav) / gap_days)
                like_delta = round((like - prev_like) / gap_days)

            p7_it = prev7_items.get(sid) if prev7 else None
            delta_7d_heat = heat - int(p7_it.get("heat") or 0) if p7_it else None
            delta_7d_fav = fav - int(p7_it.get("fav") or 0) if p7_it else None

            is_new_entry = sid not in prior_ever if prev else False
            is_return = (sid in prior_ever and sid not in prev_ranks) if prev else False
            rank_delta = (prev_ranks[sid] - rank) if sid in prev_ranks else None

            row_obj = {
                "id": sid,
                "rank": rank,
                "rank_delta": rank_delta,
                "is_new": is_new_entry,
                "is_return": is_return,
                "title": str(it.get("title") or cat.get("title") or sid),
                "cover": str(cat.get("cover") or ""),
                "board": board_key,
                "heat": heat,
                "heat_exact": bool(it.get("heat_exact")),
                "heat_delta": heat_delta,
                "heat_rate": heat_rate,
                "fav": fav,
                "fav_delta": fav_delta,
                "like": like,
                "like_delta": like_delta,
                "delta_7d_heat": delta_7d_heat,
                "delta_7d_fav": delta_7d_fav,
                "rating": rating,
                "rating_count": int(it.get("rating_count") or 0),
                "episodes": episodes,
                "online_date": online_date,
                "age_days": age,
                "is_new_drama": is_new_drama,
                "streak_days": streak_by_board[board_key].get(sid, 1),
                "best_rank": best_rank_by_board[board_key].get(sid, rank),
                "tags": list((cat.get("tags") or it.get("tags") or [])[:4]),
                "status_tags": status_tags,
                "adapt_hint": bool(cat.get("adapt_hint")),
                "adapt_work": str(cat.get("adapt_work") or ""),
                "adapt_author": str(cat.get("adapt_author") or ""),
            }
            rows.append(row_obj)
            prev_best_entry = all_current_entries.get(sid)
            if prev_best_entry is None or rank < prev_best_entry["rank"]:
                all_current_entries[sid] = row_obj

        dropped = []
        if prev:
            for sid, old_rank in sorted(prev_ranks.items(), key=lambda kv: kv[1]):
                if sid not in current_ids:
                    cat = catalog.get(sid) or {}
                    it = latest_items.get(sid) or prev_items.get(sid) or {}
                    dropped.append(
                        {
                            "id": sid,
                            "title": str(cat.get("title") or it.get("title") or sid),
                            "prev_rank": old_rank,
                            "heat": int(it.get("heat") or 0),
                        }
                    )

        rows.sort(key=lambda r: r["rank"])
        board_rows_by_key[board_key] = rows

        p7_rows: list[dict[str, Any]] = []
        if prev7:
            p7_b = (prev7.get("boards") or {}).get(board_key) or {}
            p7_it_map = prev7.get("items") or {}
            for entry in p7_b.get("items") or []:
                sid = str(entry.get("id") or "")
                pit = p7_it_map.get(sid) or {}
                pcat = catalog.get(sid) or {}
                p7_rows.append(
                    {
                        "id": sid,
                        "heat": int(pit.get("heat") or entry.get("heat") or 0),
                        "tags": list((pcat.get("tags") or pit.get("tags") or [])[:3]),
                    }
                )
        prev7_rows_by_key[board_key] = p7_rows

        boards_payload[board_key] = {
            "label": cfg["label"],
            "updated_text": str(bdata.get("updated_text") or ""),
            "count": len(rows),
            "new_count": sum(1 for r in rows if r["is_new"]),
            "return_count": sum(1 for r in rows if r["is_return"]),
            "dropped_count": len(dropped),
            "new_drama_count": sum(1 for r in rows if r["is_new_drama"]),
            "items": rows,
            "dropped": dropped,
        }

    # Movers (scoped strictly to ai & comic)
    unique_rows = list(all_current_entries.values())

    def _top_by(key: str, reverse: bool = True, limit: int = 50) -> list[dict[str, Any]]:
        filtered = [r for r in unique_rows if r.get(key) is not None]
        filtered.sort(key=lambda r: float(r[key]), reverse=reverse)
        return filtered[:limit]

    movers_payload = {
        "date": latest_date,
        "fav_delta": _top_by("fav_delta"),
        "heat_delta": _top_by("heat_delta"),
        "heat_rate": _top_by("heat_rate"),
        "rank_gain": _top_by("rank_delta"),
        "delta_7d_fav": _top_by("delta_7d_fav"),
        "delta_7d_heat": _top_by("delta_7d_heat"),
        "new_entry": sorted(
            [r for r in unique_rows if r["is_new"]],
            key=lambda r: r["heat"],
            reverse=True,
        )[:50],
    }

    # Potential score (weighted percentiles on AI & comic new / newly-charted dramas)
    candidates = [
        r for r in unique_rows if r["is_new_drama"] or r["is_new"]
    ]
    fav_pct = _percentiles(
        {r["id"]: float(r["fav_delta"]) for r in candidates if r["fav_delta"] is not None}
    )
    rate_pct = _percentiles(
        {r["id"]: float(r["heat_rate"]) for r in candidates if r["heat_rate"] is not None}
    )
    gain_pct = _percentiles(
        {r["id"]: float(r["rank_delta"]) for r in candidates if r["rank_delta"] is not None}
    )
    rating_pct = _percentiles(
        {r["id"]: float(r["rating"]) for r in candidates if r["rating"] is not None}
    )

    potential_items: list[dict[str, Any]] = []
    for r in candidates:
        parts = {
            "fav_delta": fav_pct.get(r["id"]),
            "heat_rate": rate_pct.get(r["id"]),
            "rank_gain": gain_pct.get(r["id"]),
            "rating": rating_pct.get(r["id"]),
        }
        active_weight = sum(POTENTIAL_WEIGHTS[k] for k, v in parts.items() if v is not None)
        score = (
            round(
                sum(
                    POTENTIAL_WEIGHTS[k] * float(v)
                    for k, v in parts.items()
                    if v is not None
                )
                / active_weight,
                1,
            )
            if active_weight > 0
            else None
        )
        potential_items.append({**r, "potential_score": score, "percentiles": parts})
    potential_items.sort(
        key=lambda r: (-1 if r["potential_score"] is None else r["potential_score"]),
        reverse=True,
    )
    potential_payload = {
        "date": latest_date,
        "weights": POTENTIAL_WEIGHTS,
        "all": potential_items,
        "ai": [r for r in potential_items if r["board"] == "ai"],
        "comic": [r for r in potential_items if r["board"] == "comic"],
    }

    # Separate tag & content structure analytics for AI and Comic
    tags_payload = {
        "date": latest_date,
        "ai": _compute_tag_analytics(board_rows_by_key.get("ai", []), prev7_rows_by_key.get("ai", [])),
        "comic": _compute_tag_analytics(board_rows_by_key.get("comic", []), prev7_rows_by_key.get("comic", [])),
    }

    # New drama heat share trend across accumulated snapshots
    new_share_series: list[dict[str, Any]] = []
    for snap in snaps:
        sdate = str(snap["date"])
        sitems = snap.get("items") or {}
        point: dict[str, Any] = {"date": sdate}
        for bkey in BOARDS:
            brows = ((snap.get("boards") or {}).get(bkey) or {}).get("items") or []
            total_h = 0
            new_h = 0
            for entry in brows:
                sid = str(entry.get("id") or "")
                it = sitems.get(sid) or {}
                cat = catalog.get(sid) or {}
                h = max(0, int(it.get("heat") or entry.get("heat") or 0))
                total_h += h
                od = str(it.get("online_date") or cat.get("online_date") or "")
                age = _age_days(od, sdate)
                st = list(it.get("status_tags") or [])
                if (age is not None and age <= NEW_DRAMA_MAX_AGE_DAYS) or "新剧" in st:
                    new_h += h
            point[bkey] = round(new_h / total_h * 100.0, 2) if total_h > 0 else 0.0
        new_share_series.append(point)

    # Drama catalog index + per-drama history JSON files
    drama_index: list[dict[str, Any]] = []
    for sid, cat in catalog.items():
        hist = drama_history.get(sid, [])
        if not hist:
            continue
        latest_pt = hist[-1]
        best_ai = min((h["rank_ai"] for h in hist if h.get("rank_ai")), default=None)
        best_comic = min((h["rank_comic"] for h in hist if h.get("rank_comic")), default=None)
        best_overall = min(
            [r for r in (best_ai, best_comic) if r is not None],
            default=None,
        )
        detail_obj = {
            "id": sid,
            "title": str(cat.get("title") or sid),
            "cover": str(cat.get("cover") or ""),
            "synopsis": str(cat.get("synopsis") or ""),
            "tags": list(cat.get("tags") or []),
            "types": list(cat.get("types") or []),
            "episodes": int(cat.get("episodes") or 0),
            "online_date": str(cat.get("online_date") or ""),
            "cast": list(cat.get("cast") or []),
            "adapt_hint": bool(cat.get("adapt_hint")),
            "adapt_work": str(cat.get("adapt_work") or ""),
            "adapt_author": str(cat.get("adapt_author") or ""),
            "first_seen": str(cat.get("first_seen") or ""),
            "last_seen": str(cat.get("last_seen") or ""),
            "best_rank": best_overall,
            "history": hist,
        }
        _write_json(dramas_dir / f"{sid}.json", detail_obj)
        drama_index.append(
            {
                "id": sid,
                "title": detail_obj["title"],
                "cover": detail_obj["cover"],
                "tags": detail_obj["tags"][:4],
                "types": detail_obj["types"],
                "episodes": detail_obj["episodes"],
                "online_date": detail_obj["online_date"],
                "adapt_hint": detail_obj["adapt_hint"],
                "rank_ai": latest_pt.get("rank_ai"),
                "rank_comic": latest_pt.get("rank_comic"),
                "best_rank": best_overall,
                "heat": latest_pt.get("heat", 0),
                "fav": latest_pt.get("fav", 0),
                "last_seen": detail_obj["last_seen"],
            }
        )
    drama_index.sort(key=lambda d: (d["last_seen"], d["heat"]), reverse=True)

    insights_payload = {
        "date": latest_date,
        "slot": str(latest.get("slot") or ""),
        "new_drama_heat_share": new_share_series,
        "highlights": {
            bkey: {
                "top1": board_rows_by_key[bkey][0] if board_rows_by_key.get(bkey) else None,
                "top_fav_delta": sorted(
                    [r for r in board_rows_by_key.get(bkey, []) if r["fav_delta"] is not None],
                    key=lambda r: float(r["fav_delta"]),
                    reverse=True,
                )[:5],
                "top_rising_tags": tags_payload[bkey]["rising"][:3],
            }
            for bkey in BOARDS
        },
    }

    status = {
        "latest_date": latest_date,
        "slot": str(latest.get("slot") or ""),
        "fetched_at": str(latest.get("fetched_at") or ""),
        "history_days": len(snaps),
        "tracked_count": len(drama_index),
        "boards": {
            k: {
                "label": boards_payload[k]["label"],
                "count": boards_payload[k]["count"],
                "updated_text": boards_payload[k]["updated_text"],
            }
            for k in BOARDS
        },
        "slots_today": latest.get("slots") or [],
        "error_count": len(latest.get("errors") or []),
        "errors": (latest.get("errors") or [])[:30],
        "requests": int(latest.get("requests") or 0),
    }

    _write_json(api_dir / "status.json", status)
    _write_json(api_dir / "boards.json", boards_payload)
    _write_json(api_dir / "movers.json", movers_payload)
    _write_json(api_dir / "potential.json", potential_payload)
    _write_json(api_dir / "tags.json", tags_payload)
    _write_json(api_dir / "insights.json", insights_payload)
    _write_json(api_dir / "dramas.json", {"date": latest_date, "items": drama_index})

    (out_dir / "index.html").write_text(
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="robots" content="noindex,nofollow">'
        '<title>Index</title></head><body>OK</body></html>\n',
        encoding="utf-8",
    )
    return status
