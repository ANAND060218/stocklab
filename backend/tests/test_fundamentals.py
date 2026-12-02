import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from backend.app.api import fundamentals


class InstrumentCategoryTests(unittest.TestCase):
    def test_instrument_types_are_grouped_by_upstox_segment(self):
        examples = {
            "NSE_EQ": "stocks",
            "BSE_INDEX": "indices",
            "NSE_INDEX": "indices",
            "NSE_COM": "commodities",
            "MCX_FO": "commodities",
            "NSE_FO": "derivatives",
            "BCD_FO": "currencies",
            "GLOBAL_INDEX": "indices",
        }
        for segment, expected in examples.items():
            with self.subTest(segment=segment):
                self.assertEqual(
                    fundamentals.instrument_category({"segment": segment}),
                    expected,
                )

    def test_mutual_fund_instruments_use_their_own_category(self):
        self.assertEqual(
            fundamentals.instrument_category({"_catalog_type": "mutual_fund"}),
            "mutual_funds",
        )

    def test_news_is_deduplicated_and_sorted_newest_first(self):
        items = fundamentals._news_items({
            "NSE_EQ|ONE": [
                {"heading": "Older", "article_link": "https://news.test/old", "published_time": 10},
                {"heading": "Latest", "article_link": "https://news.test/new", "published_time": 30},
            ],
            "NSE_EQ|TWO": [
                {"heading": "Latest duplicate", "article_link": "https://news.test/new", "published_time": 30},
            ],
        })

        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["heading"], "Latest")
        self.assertEqual(items[1]["heading"], "Older")


class InstrumentSearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_filters_by_category_exchange_and_query_then_pages(self):
        records = [
            {
                "name": "Alpha Industries",
                "trading_symbol": "ALPHA",
                "instrument_key": "NSE_EQ|INE000A01000",
                "segment": "NSE_EQ",
                "exchange": "NSE",
            },
            {
                "name": "Beta Industries",
                "trading_symbol": "BETA",
                "instrument_key": "NSE_EQ|INE000B01000",
                "segment": "NSE_EQ",
                "exchange": "NSE",
            },
            {
                "name": "Alpha Index",
                "trading_symbol": "ALPHA50",
                "instrument_key": "NSE_INDEX|Alpha 50",
                "segment": "NSE_INDEX",
                "exchange": "NSE",
            },
        ]
        with patch.object(fundamentals, "load_catalog", new=AsyncMock(return_value=records)):
            result = await fundamentals.search_instruments(
                query="alpha",
                category="stocks",
                exchange="NSE",
                page=1,
                page_size=1,
            )

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["page_count"], 1)
        self.assertEqual(result["items"][0]["trading_symbol"], "ALPHA")

    async def test_search_rejects_unknown_category(self):
        with self.assertRaises(HTTPException) as error:
            await fundamentals.search_instruments(
                query="",
                category="unsupported",
                exchange=None,
                page=1,
                page_size=30,
            )
        self.assertEqual(error.exception.status_code, 400)
