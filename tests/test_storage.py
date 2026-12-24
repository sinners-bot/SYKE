"""Storage: one-off changes."""



def test_economy_fresh_start_wipes_players_but_keeps_settings(tmp_path):
    from syke.storage import Storage
    db = Storage(str(tmp_path / "f.db"))
    db.econ_touch(1, 10, 500)
    db.econ_adjust(1, 10, cash=900)
    db.econ_touch(2, 11, 500)
    db.econ_item_add(1, 10, "lambo", 2)
    db.econ_buff(1, 10, "lucky", 9e12)
    db.update_config(1, "stock_holdings", **{"10": {"SYKE": 3}})
    db.update_config(1, "jobs", **{"10": "dealer"})
    db.update_config(1, "economy", open=True)
    db.update_config(0, "strip_house", maintenance=False)
    db.marry(1, 10, 11, "gold")
    with db._lock:
        db._conn.execute("CREATE TABLE strip_market (x INTEGER)")
        db._conn.execute("CREATE TABLE stripes_keep (x INTEGER)")
    assert db.run_once("wipe") is True and db.run_once("wipe") is False
    gone = db.econ_fresh_start()
    assert gone["econ_wallets"] == 2 and gone["econ_items"] == 1 and gone["game_tables"] == 1
    assert db.econ_items(1, 10) == {} and db.econ_top(1) == [] and db.econ_buffs(1, 10, 0) == {}
    assert db.get_config(1, "stock_holdings") == {} and db.get_config(1, "jobs") == {}
    assert db.get_config(1, "economy") == {"open": True} and db.get_config(0, "strip_house") == {"maintenance": False}
    assert db.spouse(1, 10)["partner"] == 11
    tables = {r[0] for r in db._read("SELECT name FROM sqlite_master WHERE type = 'table'", ())}
    assert "strip_market" not in tables and "stripes_keep" in tables
    assert db._read("SELECT COUNT(*) FROM econ_wallets_before_fresh_start", ())[0][0] == 2     # a copy stays
