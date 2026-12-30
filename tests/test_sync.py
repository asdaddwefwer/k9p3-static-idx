import json
import pathlib
import tempfile
import unittest

from feed_sync.analytics import build_site
from feed_sync.collector import merge_slot_into_snapshot
from feed_sync.parser import (
    detect_adaptation,
    parse_cn_number,
    parse_detail_page,
    parse_ranking_page,
    parse_unix_date,
)


def _wrap_router(payload: dict) -> str:
    return f"<html><script>window._ROUTER_DATA = {json.dumps(payload, ensure_ascii=False)};</script></html>"


class TestFeedSync(unittest.TestCase):
    def test_parse_cn_number(self) -> None:
        self.assertEqual(parse_cn_number("6778万热度"), 67_780_000)
        self.assertEqual(parse_cn_number("67.2万收藏"), 672_000)
        self.assertEqual(parse_cn_number("1.25亿"), 125_000_000)
        self.assertEqual(parse_cn_number("945人评分"), 945)
        self.assertIsNone(parse_cn_number(""))

    def test_detect_adaptation(self) -> None:
        res = detect_adaptation("本剧改编自番茄小说《星辰剑尊》，作者：青云。")
        self.assertTrue(res["adapt_hint"])
        self.assertEqual(res["adapt_work"], "星辰剑尊")
        self.assertEqual(res["adapt_author"], "青云")

        plain = detect_adaptation("少年遭宗门废去丹田，意外觉醒太古剑骨。")
        self.assertFalse(plain["adapt_hint"])
        self.assertEqual(plain["adapt_work"], "")

    def test_parse_ranking_and_detail(self) -> None:
        rank_html = _wrap_router(
            {
                "loaderData": {
                    "rank_hot-ai-drama/page": {
                        "updatedText": "12月31日已更新",
                        "content": {
                            "isSuccess": True,
                            "pagination": {"pageNum": 1, "totalPages": 5},
                            "rankList": [
                                {
                                    "seriesId": "770001",
                                    "rank": 1,
                                    "title": "测试AI剧",
                                    "cover": "https://img.example/1.jpg",
                                    "heatText": "5120万热度",
                                    "favoriteText": "42.3万收藏",
                                    "likeText": "120万点赞",
                                    "scoreText": "9.1分",
                                    "scoreCountText": "1234人评分",
                                    "shareText": "1.2万分享",
                                    "episodeCount": 68,
                                    "statusTags": ["新剧"],
                                    "tags": ["玄幻", "主角A · 主角B"],
                                    "description": "简介",
                                }
                            ],
                        },
                    }
                }
            }
        )
        parsed = parse_ranking_page(rank_html, "hot-ai-drama")
        self.assertEqual(parsed["total_pages"], 5)
        self.assertEqual(len(parsed["rows"]), 1)
        row = parsed["rows"][0]
        self.assertEqual(row["id"], "770001")
        self.assertEqual(row["heat"], 51_200_000)
        self.assertEqual(row["fav"], 423_000)
        self.assertEqual(row["rating"], 9.1)
        self.assertEqual(row["row_tags"], ["玄幻"])

        detail_html = _wrap_router(
            {
                "loaderData": {
                    "detail_page": {
                        "seriesDetail": {
                            "series_id": "770001",
                            "series_name": "测试AI剧",
                            "series_cover": "https://img.example/hd.jpg",
                            "series_intro": "改编自《测试原著》，作者：某某。",
                            "episode_cnt": 68,
                            "first_visible_time": "1797731883",
                            "tags": ["玄幻", "逆袭", "大男主"],
                        },
                        "seriesSocialInfo": {
                            "rating": 9.2,
                            "series_favorite_count": "423100",
                            "series_like_count": "1200500",
                            "rating_count": "1250",
                            "hot_score_data": {"score": 51_234_567},
                        },
                    }
                }
            }
        )
        detail = parse_detail_page(detail_html, "770001")
        self.assertEqual(detail["heat_exact"], 51_234_567)
        self.assertEqual(detail["fav"], 423_100)
        self.assertEqual(detail["episodes"], 68)
        self.assertTrue(detail["adapt_hint"])
        self.assertEqual(detail["adapt_work"], "测试原著")
        self.assertRegex(parse_unix_date("1797731883"), r"^\d{4}-\d{2}-\d{2}$")

    def test_merge_slots_and_build_site_no_live_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = pathlib.Path(tmp) / "data"
            out_dir = pathlib.Path(tmp) / "_site"
            snap_dir = data_dir / "snapshots"
            snap_dir.mkdir(parents=True)

            day1 = merge_slot_into_snapshot(
                None,
                date_str="2026-12-30",
                slot="早班",
                fetched_at="2026-12-30T02:20:00Z",
                boards={
                    "ai": {"label": "AI剧热播榜", "updated_text": "", "items": [{"id": "101", "rank": 2, "heat": 10_000_000}]},
                    "comic": {"label": "漫剧热播榜", "updated_text": "", "items": [{"id": "201", "rank": 1, "heat": 20_000_000}]},
                },
                items={
                    "101": {"title": "AI甲", "tags": ["玄幻", "逆袭"], "status_tags": ["新剧"], "heat": 10_000_000, "heat_exact": True, "fav": 100_000, "like": 200_000, "rating": 9.0, "episodes": 60, "online_date": "2026-12-28"},
                    "201": {"title": "漫剧乙", "tags": ["末世"], "status_tags": [], "heat": 20_000_000, "heat_exact": True, "fav": 300_000, "like": 400_000, "rating": 8.8, "episodes": 75, "online_date": "2026-12-10"},
                },
                errors=[],
                requests=10,
            )
            day2_morning = merge_slot_into_snapshot(
                None,
                date_str="2026-12-31",
                slot="早班",
                fetched_at="2026-12-31T02:20:00Z",
                boards=day1["boards"],
                items=day1["items"],
                errors=[],
                requests=10,
            )
            day2 = merge_slot_into_snapshot(
                day2_morning,
                date_str="2026-12-31",
                slot="午班",
                fetched_at="2026-12-31T06:00:00Z",
                boards={
                    "ai": {"label": "AI剧热播榜", "updated_text": "", "items": [{"id": "101", "rank": 1, "heat": 15_000_000}]},
                    "comic": {"label": "漫剧热播榜", "updated_text": "", "items": [{"id": "201", "rank": 1, "heat": 24_000_000}]},
                },
                items={
                    "101": {"title": "AI甲", "tags": ["玄幻", "逆袭"], "status_tags": ["新剧"], "heat": 15_000_000, "heat_exact": True, "fav": 145_000, "like": 260_000, "rating": 9.1, "episodes": 60, "online_date": "2026-12-28"},
                    "201": {"title": "漫剧乙", "tags": ["末世"], "status_tags": [], "heat": 24_000_000, "heat_exact": True, "fav": 325_000, "like": 450_000, "rating": 8.8, "episodes": 75, "online_date": "2026-12-10"},
                },
                errors=[],
                requests=10,
            )
            self.assertEqual(len(day2["slots"]), 2)
            (snap_dir / "2026-12-30.json").write_text(json.dumps(day1), encoding="utf-8")
            (snap_dir / "2026-12-31.json").write_text(json.dumps(day2), encoding="utf-8")
            (data_dir / "catalog.json").write_text(
                json.dumps(
                    {
                        "101": {"id": "101", "title": "AI甲", "tags": ["玄幻", "逆袭"], "types": ["ai"], "episodes": 60, "online_date": "2026-12-28", "first_seen": "2026-12-30", "last_seen": "2026-12-31"},
                        "201": {"id": "201", "title": "漫剧乙", "tags": ["末世"], "types": ["comic"], "episodes": 75, "online_date": "2026-12-10", "first_seen": "2026-12-30", "last_seen": "2026-12-31"},
                    }
                ),
                encoding="utf-8",
            )

            status = build_site(data_dir, out_dir)
            self.assertEqual(status["history_days"], 2)
            self.assertEqual(set(status["boards"].keys()), {"ai", "comic"})
            self.assertNotIn("real", status["boards"])

            boards = json.loads((out_dir / "data/hongguo/boards.json").read_text(encoding="utf-8"))
            ai_row = boards["ai"]["items"][0]
            self.assertEqual(ai_row["rank"], 1)
            self.assertEqual(ai_row["rank_delta"], 1)
            self.assertEqual(ai_row["fav_delta"], 45_000)
            self.assertEqual(ai_row["heat_delta"], 5_000_000)
            self.assertAlmostEqual(ai_row["heat_rate"], 50.0, places=1)

            tags = json.loads((out_dir / "data/hongguo/tags.json").read_text(encoding="utf-8"))
            self.assertEqual(tags["ai"]["tags"][0]["tag"], "玄幻")
            self.assertEqual(tags["comic"]["tags"][0]["tag"], "末世")
            self.assertTrue((out_dir / "data/hongguo/dramas/101.json").exists())
            self.assertIn("noindex", (out_dir / "index.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
