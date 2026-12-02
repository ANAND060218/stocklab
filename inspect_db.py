import sqlite3, json

for db_path in [
    'c:/Users/anand/Desktop/stock/stocklab/backend/stocklab.db',
    'c:/Users/anand/Desktop/stock/stocklab/stocklab.db',
    'c:/Users/anand/Desktop/stock/stocklab.db'
]:
    try:
        conn = sqlite3.connect(db_path)
        c = conn.cursor()
        c.execute("SELECT id, name, status, config_json FROM sl_strategies WHERE name LIKE '%Straddle%' OR name LIKE '%20261120-110755%'")
        rows = c.fetchall()
        if rows:
            print("==================================================")
            print("FOUND IN:", db_path)
            for r in rows:
                cfg_id, name, status, config_json_raw = r
                print(f"\n*** Strategy: id={cfg_id}, name={name}, status={status}")
                cfg = json.loads(config_json_raw) if config_json_raw else {}
                runtime = cfg.get("runtime", {})
                print("Runtime keys:", list(runtime.keys()))
                print("Runtime last_error:", runtime.get("last_error"))
                print("Runtime last_quote:", runtime.get("last_quote"))
                print("Runtime paper_position_snapshot:", runtime.get("paper_position_snapshot"))
                print("Runtime daily_pnl:", runtime.get("daily_pnl"))
                
                c.execute("SELECT id, status, current_position, realized_pnl, unrealized_pnl, total_trades, winning_trades FROM sl_strategy_instances WHERE strategy_id = ?", (cfg_id,))
                instances = c.fetchall()
                for inst in instances:
                    inst_id = inst[0]
                    print(f"  Instance: id={inst_id}, status={inst[1]}, pos={inst[2]}, realized_pnl={inst[3]}, unrealized_pnl={inst[4]}, total_trades={inst[5]}")
                    
                    c.execute("SELECT id, signal_type, price, timestamp, notes FROM sl_strategy_signals WHERE instance_id = ? ORDER BY timestamp ASC", (inst_id,))
                    print("  Signals:")
                    for sig in c.fetchall():
                        print(f"    {sig[1]} @ {sig[2]} at {sig[3]} | {sig[4]}")
                        
                    c.execute("SELECT id, trade_id, parent_trade_id, net_pnl, exit_reason, exit_indicators, meta, price_provenance, entry_indicators FROM sl_paper_trades WHERE strategy_instance_id = ?", (inst_id,))
                    trades = c.fetchall()
                    print(f"  Paper Trades count: {len(trades)}")
                    for tr in trades:
                        print(f"    id={tr[0]}, trade_id={tr[1]}, parent={tr[2]}, net_pnl={tr[3]}, reason={tr[4]}, provenance={tr[7]}")
                        print(f"      exit_indicators={tr[5]}")
                        print(f"      meta={tr[6]}")
                        print(f"      entry_indicators={tr[8]}")
                        
                    c.execute("SELECT id, parent_order_id, leg_id, status, side, quantity, avg_fill_price, pricing_provenance FROM sl_paper_orders WHERE strategy_instance_id = ?", (inst_id,))
                    orders = c.fetchall()
                    print(f"  Paper Orders count: {len(orders)}")
                    for po in orders:
                        print(f"    order_id={po[0]}, parent={po[1]}, leg={po[2]}, status={po[3]}, side={po[4]}, qty={po[5]}, fill={po[6]}, prov={po[7]}")
                        
                    c.execute("SELECT id, status, leg_id, instrument_key, quantity, entry_price, current_price, pricing_provenance FROM sl_paper_positions WHERE strategy_instance_id = ?", (inst_id,))
                    positions = c.fetchall()
                    print(f"  Paper Positions count: {len(positions)}")
                    for pp in positions:
                        print(f"    pos_id={pp[0]}, status={pp[1]}, leg={pp[2]}, key={pp[3]}, qty={pp[4]}, entry={pp[5]}, current={pp[6]}, prov={pp[7]}")
    except Exception as e:
        print(f"Error reading {db_path}: {e}")
