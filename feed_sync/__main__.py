from __future__ import annotations

import argparse
import pathlib
import sys

from .analytics import build_site
from .collector import collect


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="feed_sync")
    sub = parser.add_subparsers(dest="command", required=True)

    p_collect = sub.add_parser("collect")
    p_collect.add_argument("--data-dir", default="data")
    p_collect.add_argument("--max-pages", type=int, default=5)
    p_collect.add_argument("--detail-delay", type=float, default=0.65)
    p_collect.add_argument("--no-details", action="store_true")

    p_build = sub.add_parser("build")
    p_build.add_argument("--data-dir", default="data")
    p_build.add_argument("--out", default="_site")

    args = parser.parse_args(argv)
    data_dir = pathlib.Path(args.data_dir)
    if args.command == "collect":
        snap = collect(
            data_dir,
            max_pages=args.max_pages,
            detail_delay=args.detail_delay,
            fetch_details=not args.no_details,
        )
        ai_count = len((snap.get("boards", {}).get("ai") or {}).get("items") or [])
        comic_count = len((snap.get("boards", {}).get("comic") or {}).get("items") or [])
        print(
            f"collected {snap['date']} ({snap['slot']}): "
            f"ai={ai_count} comic={comic_count} "
            f"items={len(snap.get('items') or {})} "
            f"requests={snap.get('requests', 0)} "
            f"errors={len(snap.get('errors') or [])}"
        )
        return 0

    if args.command == "build":
        status = build_site(data_dir, pathlib.Path(args.out))
        print(
            f"built site: date={status['latest_date']} "
            f"days={status['history_days']} tracked={status['tracked_count']}"
        )
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
