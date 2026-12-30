from __future__ import annotations

import datetime as dt
import html as html_lib
import json
import re
from typing import Any

BEIJING_TZ = dt.timezone(dt.timedelta(hours=8))

_ROUTER_RE = re.compile(r"(?:window\.)?_ROUTER_DATA\s*=\s*")
_UNIT_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*([万亿]?)")
_MERGE_FN_RE = re.compile(
    r'<script[^>]*data-fn-name="([^"]+)"[^>]*data-fn-args="([^"]+)"[^>]*>',
    re.IGNORECASE,
)
_ADAPT_WORK_RE = re.compile(
    r"(?:改编自|根据)[^《。；\n]{0,24}《([^》]{1,50})》"
)
_ADAPT_AUTHOR_RE = re.compile(
    r"(?:作者|原著|著)[：:\s]+([^\s，。；、|]{1,24})"
)
_ADAPT_NOVEL_HINT_RE = re.compile(r"(?:改编自|原著小说|同名小说|番茄小说|小说改编)")


def parse_cn_number(raw: Any) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = int(round(raw))
        return val if val >= 0 else None
    text = str(raw).strip().replace(",", "")
    if not text:
        return None
    match = _UNIT_RE.search(text)
    if not match:
        return None
    num = float(match.group(1))
    unit = match.group(2)
    if unit == "亿":
        num *= 100_000_000
    elif unit == "万":
        num *= 10_000
    val = int(round(num))
    return val if val >= 0 else None


def parse_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return round(val, 2) if val > 0 else None
    text = str(raw).strip()
    match = re.search(r"([0-9]+(?:\.[0-9]+)?)", text)
    if not match:
        return None
    val = float(match.group(1))
    return round(val, 2) if val > 0 else None


def parse_unix_date(raw: Any) -> str:
    if raw is None:
        return ""
    try:
        ts = int(str(raw).strip())
    except (ValueError, TypeError):
        return ""
    if ts <= 0:
        return ""
    if ts > 10_000_000_000:
        ts = ts // 1000
    try:
        return dt.datetime.fromtimestamp(ts, tz=BEIJING_TZ).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return ""


def detect_adaptation(synopsis: str) -> dict[str, Any]:
    text = (synopsis or "").strip()
    if not text:
        return {"adapt_hint": False, "adapt_work": "", "adapt_author": ""}
    work_match = _ADAPT_WORK_RE.search(text)
    author_match = _ADAPT_AUTHOR_RE.search(text)
    has_hint = bool(work_match or _ADAPT_NOVEL_HINT_RE.search(text))
    return {
        "adapt_hint": has_hint,
        "adapt_work": work_match.group(1).strip() if work_match else "",
        "adapt_author": author_match.group(1).strip() if author_match else "",
    }


def parse_router_data(html: str) -> dict[str, Any] | None:
    match = _ROUTER_RE.search(html)
    if not match:
        return None
    decoder = json.JSONDecoder()
    try:
        obj, _ = decoder.raw_decode(html, match.end())
    except (json.JSONDecodeError, ValueError):
        return None
    return obj if isinstance(obj, dict) else None


def _extract_streamed_content(html: str, loader_key: str) -> dict[str, Any] | None:
    for match in _MERGE_FN_RE.finditer(html):
        fn_name = match.group(1)
        args_raw = html_lib.unescape(match.group(2))
        try:
            args = json.loads(args_raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(args, list):
            continue
        if (
            fn_name == "r"
            and len(args) == 3
            and args[0] == loader_key
            and args[1] == "content"
            and isinstance(args[2], dict)
        ):
            return args[2]
        if (
            fn_name == "mergeLoaderData"
            and len(args) >= 2
            and args[0] == loader_key
            and isinstance(args[1], dict)
            and isinstance(args[1].get("content"), dict)
        ):
            return args[1]["content"]
    return None


def parse_ranking_page(html: str, board_path: str) -> dict[str, Any]:
    loader_key = f"rank_{board_path}/page"
    router = parse_router_data(html)
    loader: dict[str, Any] = {}
    if router and isinstance(router.get("loaderData"), dict):
        ld = router["loaderData"]
        if isinstance(ld.get(loader_key), dict):
            loader = ld[loader_key]
        else:
            prefix = f"rank_{board_path}"
            for k, v in ld.items():
                if k.startswith(prefix) and isinstance(v, dict):
                    loader = v
                    break

    content = loader.get("content") if isinstance(loader.get("content"), dict) else None
    if not content or not isinstance(content.get("rankList"), list):
        streamed = _extract_streamed_content(html, loader_key)
        if streamed:
            content = streamed

    if not content or not isinstance(content.get("rankList"), list):
        raise ValueError(f"missing rankList for {board_path}")

    pagination = content.get("pagination") if isinstance(content.get("pagination"), dict) else {}
    total_pages = int(pagination.get("totalPages") or content.get("totalPages") or 1)
    updated_text = str(loader.get("updatedText") or "").strip()

    rows: list[dict[str, Any]] = []
    for raw in content["rankList"]:
        if not isinstance(raw, dict):
            continue
        series_id = str(raw.get("seriesId") or raw.get("id") or "").strip()
        title = str(raw.get("title") or "").strip()
        if not series_id.isdigit() or not title:
            continue
        rank_val = raw.get("rank")
        if not isinstance(rank_val, int) or rank_val <= 0:
            continue
        heat = parse_cn_number(raw.get("heatText") or raw.get("primaryMetricText")) or 0
        fav = parse_cn_number(raw.get("favoriteText")) or 0
        like = parse_cn_number(raw.get("likeText")) or 0
        rating = parse_float(raw.get("scoreText"))
        rating_count = parse_cn_number(raw.get("scoreCountText")) or 0
        share = parse_cn_number(raw.get("shareText")) or 0
        episodes = raw.get("episodeCount")
        ep_int = int(episodes) if isinstance(episodes, int) and episodes > 0 else 0
        status_tags = [
            str(t).strip()
            for t in (raw.get("statusTags") or [])
            if isinstance(t, str) and str(t).strip()
        ]
        row_tags = [
            str(t).strip()
            for t in (raw.get("tags") or [])
            if isinstance(t, str) and str(t).strip() and "·" not in str(t)
        ]
        cover = str(raw.get("cover") or "").strip()
        description = str(raw.get("description") or "").strip()
        rows.append(
            {
                "id": series_id,
                "rank": rank_val,
                "title": title,
                "cover": cover,
                "heat": heat,
                "fav": fav,
                "like": like,
                "rating": rating,
                "rating_count": rating_count,
                "share": share,
                "episodes": ep_int,
                "status_tags": status_tags,
                "row_tags": row_tags,
                "description": description,
            }
        )

    return {
        "rows": rows,
        "total_pages": max(1, min(total_pages, 10)),
        "updated_text": updated_text,
    }


def parse_detail_page(html: str, expected_id: str) -> dict[str, Any]:
    router = parse_router_data(html)
    if not router or not isinstance(router.get("loaderData"), dict):
        raise ValueError("missing _ROUTER_DATA on detail page")
    ld = router["loaderData"]
    detail_loader: dict[str, Any] = {}
    if isinstance(ld.get("detail_page"), dict):
        detail_loader = ld["detail_page"]
    else:
        for k, v in ld.items():
            if k.startswith("detail_") and isinstance(v, dict) and "seriesDetail" in v:
                detail_loader = v
                break

    sd = detail_loader.get("seriesDetail")
    if not isinstance(sd, dict):
        raise ValueError("missing seriesDetail")
    sid = str(sd.get("series_id") or "").strip()
    if sid and expected_id and sid != expected_id:
        raise ValueError(f"mismatched series_id: expected {expected_id}, got {sid}")

    social = detail_loader.get("seriesSocialInfo")
    if not isinstance(social, dict):
        social = {}

    hot_score_data = social.get("hot_score_data")
    exact_heat = None
    if isinstance(hot_score_data, dict):
        exact_heat = parse_cn_number(hot_score_data.get("score"))
    if exact_heat is None:
        exact_heat = parse_cn_number(social.get("hot_score"))

    ep_info = sd.get("series_episode_info") if isinstance(sd.get("series_episode_info"), dict) else {}
    episodes = (
        parse_cn_number(sd.get("episode_cnt"))
        or parse_cn_number(ep_info.get("episode_cnt"))
        or parse_cn_number(ep_info.get("episode_total_cnt"))
        or 0
    )

    tags = [
        str(t).strip()
        for t in (sd.get("tags") or [])
        if isinstance(t, str) and str(t).strip()
    ]
    synopsis = str(sd.get("series_intro") or "").strip()
    adapt = detect_adaptation(synopsis)

    cast: list[str] = []
    for item in (sd.get("celebrities") or []):
        if isinstance(item, dict):
            name = str(item.get("name") or item.get("celebrity_name") or "").strip()
            if name and name not in cast:
                cast.append(name)
        elif isinstance(item, str) and item.strip() and item.strip() not in cast:
            cast.append(item.strip())
        if len(cast) >= 8:
            break

    return {
        "id": sid or expected_id,
        "title": str(sd.get("series_name") or "").strip(),
        "cover": str(sd.get("series_cover") or "").strip(),
        "synopsis": synopsis,
        "episodes": episodes,
        "online_date": parse_unix_date(sd.get("first_visible_time")),
        "tags": tags[:10],
        "heat_exact": exact_heat if exact_heat and exact_heat > 0 else None,
        "fav": parse_cn_number(social.get("series_favorite_count")),
        "like": parse_cn_number(social.get("series_like_count")),
        "rating": parse_float(social.get("rating")),
        "rating_count": parse_cn_number(social.get("rating_count")),
        "review_count": parse_cn_number(social.get("review_count") or social.get("comment_count")),
        "cast": cast,
        **adapt,
    }
