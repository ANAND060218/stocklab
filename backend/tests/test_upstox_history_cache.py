import asyncio

import pandas as pd

from backend.app.market_data.upstox_history import CandleFrameCache


def test_candle_frame_cache_shares_inflight_load_and_returns_copies():
    async def verify():
        cache = CandleFrameCache()
        calls = 0
        frame = pd.DataFrame([{"close": 100.0}])

        async def loader():
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.01)
            return frame

        first, second = await asyncio.gather(
            cache.get_or_load(("NIFTY", "5m"), 30, loader),
            cache.get_or_load(("NIFTY", "5m"), 30, loader),
        )
        first.loc[0, "close"] = 0
        third = await cache.get_or_load(("NIFTY", "5m"), 30, loader)

        assert calls == 1
        assert second.loc[0, "close"] == 100
        assert third.loc[0, "close"] == 100

    asyncio.run(verify())
