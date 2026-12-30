"""Storage: one-off changes."""



def test_remove_economy_deletes_it_for_good_and_keeps_everything_else(tmp_path):
    from syke.storage import Storage
    db = Storage(str(tmp_path / "f.db"))
    with db._lock:                                   # what an old database still holds from the economy
        db._conn.execute("CREATE TABLE econ_wallets (guild_id INTEGER, user_id INTEGER, cash INTEGER)")
        db._conn.executemany("INSERT INTO econ_wallets VALUES (?, ?, ?)", [(1, 10, 900), (2, 11, 500)])
        db._conn.execute("CREATE TABLE econ_items (x INTEGER)")
        db._conn.execute("CREATE TABLE strip_market (x INTEGER)")
        db._conn.execute("CREATE TABLE econ_wallets_before_fresh_start (x INTEGER)")
        db._conn.execute("CREATE TABLE stripes_keep (x INTEGER)")
        db._conn.execute("INSERT INTO achievements (guild_id, user_id, badge, unlocked_at) VALUES "
                         "(1, 10, 'high_roller', 0), (1, 10, 'radio_dj', 0)")
        db._conn.commit()
    db.update_config(1, "stock_holdings", **{"10": {"SYKE": 3}})
    db.update_config(1, "jobs", **{"10": "dealer"})
    db.update_config(1, "economy", open=True)
    db.update_config(0, "strip_house", maintenance=False)
    db.update_config(1, "features", economy=False, casino=False, levels=True)
    db.update_config(1, "welcome", channel=5)
    db.marry(1, 10, 11, "gold")
    assert db.run_once("wipe") is True and db.run_once("wipe") is False
    gone = db.remove_economy()
    assert gone["econ_wallets"] == 2 and gone["econ_items"] == 0 and gone["settings"] == 4
    assert gone["high_roller"] == 1 and gone["feature_switches"] == 1
    tables = {r[0] for r in db._read("SELECT name FROM sqlite_master WHERE type = 'table'", ())}
    assert not {"econ_wallets", "econ_items", "strip_market", "econ_wallets_before_fresh_start"} & tables
    assert "stripes_keep" in tables                                       # only the economy's tables go
    assert db.get_config(1, "economy") == {} and db.get_config(0, "strip_house") == {}
    assert db.get_config(1, "features") == {"levels": True} and db.get_config(1, "welcome") == {"channel": 5}
    badges = {r[0] for r in db._read("SELECT badge FROM achievements WHERE user_id = 10", ())}
    assert badges == {"radio_dj"} and db.spouse(1, 10)["partner"] == 11
    assert db.remove_economy()["settings"] == 0                           # safe to run again


async def test_only_the_economys_app_emojis_are_deleted(tmp_path):
    import types
    from dataclasses import replace
    from syke.bot import Syke
    from syke.config import load_settings
    bot = Syke(replace(load_settings(), db_path=str(tmp_path / "e.db"), ai_provider="none", web_enabled=False))
    deleted = []

    def emoji(name):
        async def delete():
            deleted.append(name)
        return types.SimpleNamespace(name=name, delete=delete)

    async def ready():
        pass

    async def fetch():
        return [emoji("strip_sykebucks"), emoji("strip_dept_hr"), emoji("sw_ffc738"), emoji("party")]

    bot.wait_until_ready, bot.fetch_application_emojis = ready, fetch
    await bot._remove_economy_emojis()
    assert deleted == ["strip_sykebucks", "strip_dept_hr"]
