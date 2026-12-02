import json, asyncio
from backend.app.core.db import AsyncSessionLocal
from backend.app.models import StrategyConfig
from sqlalchemy import select

async def check():
    async with AsyncSessionLocal() as db:
        stmt = select(StrategyConfig).order_by(StrategyConfig.id.desc()).limit(30)
        rows = (await db.execute(stmt)).scalars().all()
        for s in rows:
            cfg = s.config_json if isinstance(s.config_json, dict) else json.loads(s.config_json or '{}')
            if s.id == 19:
                rt = cfg.get('runtime', {})
                print('=== Strategy 19 (Pure-EMA 5M) ===')
                print(f'status: {s.status}')
                tf = cfg.get("timeframe")
                sym = cfg.get("symbol")
                src = cfg.get("source")
                mode = cfg.get("mode")
                print(f'timeframe: {tf}')
                print(f'symbol: {sym}')
                print(f'source: {src}')
                print(f'mode: {mode}')
                print(f'tick_count: {rt.get("tick_count", 0)}')
                lct = rt.get("last_candle_time")
                print(f'last_candle_time: {lct}')
                print(f'signal_count: {len(rt.get("signals", []))}')
                print(f'ws_status: {rt.get("ws_status")}')
                print(f'feed_status: {rt.get("feed_status")}')
                le = rt.get("last_error")
                print(f'last_error: {le}')
                print(f'paused_at: {rt.get("paused_at")}')
                print(f'archived: {rt.get("archived")}')
                snap = rt.get('paper_position_snapshot')
                if snap:
                    print(f'position_snapshot: {json.dumps(snap)[:200]}')
                else:
                    print('position_snapshot: None')
                sc = cfg.get('strategy_config', {})
                cases = sc.get('cases', [])
                print(f'cases_count: {len(cases)}')
                if cases:
                    c0 = cases[0]
                    ec = c0.get('entry_conditions', [])
                    print(f'entry_conditions: {json.dumps(ec)[:500]}')
                    legs = c0.get('legs', [])
                    print(f'legs: {json.dumps(legs)[:300]}')
                    exit_rules = c0.get('exit_rules', {})
                    print(f'exit_rules: {json.dumps(exit_rules)[:300]}')
                feats = sc.get('features', {})
                print(f'features: {json.dumps(feats)[:300]}')
                windows = rt.get('trading_windows', [])
                if windows:
                    print(f'trading_windows(last 3): {json.dumps(windows[-3:])}')
                else:
                    print('trading_windows: []')
                # Check all runtime keys
                print(f'runtime keys: {list(rt.keys())}')

asyncio.run(check())
