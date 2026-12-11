"""Public-cycle publication, chat isolation and virtual execution with offline market inputs."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import opportunity_pool
import telegram_command_service as telegram
from opportunity_pool import OpportunityPool
from scan_queue import ScanQueue
from scan_service import ScanService
from telegram_commands import TELEGRAM_COMMANDS
from tests.test_runtime_pool_integration import engine_shaped_result, make_runtime


BTC = "BTC/USDT:USDT"
DAY = 86_400_000


def observation(symbol=BTC, stamp=1, *, setup=True, broken=False):
    result = engine_shaped_result(symbol)
    candidate = make_runtime()._setup_to_candidate(result["strategy_lab"]["selected"], symbol)
    return dict(symbol=symbol, cutoff=stamp, observed=stamp,
                setup=candidate.to_dict() if setup else None,
                broken=[candidate.strategy_id] if broken else [])


@pytest.fixture
def pool(tmp_path, monkeypatch):
    value = OpportunityPool(base_path=tmp_path/"pool", auto_persist=False)
    monkeypatch.setattr(opportunity_pool, "_pool_instance", value)
    yield value
    value.stop()


def service(chat="-10"):
    return telegram.TelegramCommandService(MagicMock(), "offline", chat)


def test_50_worker_jobs_restart_publish_then_resume(tmp_path, pool):
    symbols = [BTC] + [f"S{i}/USDT:USDT" for i in range(49)]
    inventory = MagicMock()
    inventory.get_ranked_symbols.return_value = symbols
    runtime = MagicMock()
    runtime._opportunity_pool.return_value = pool
    path = tmp_path/"queue"
    checked_at = []

    def refresh_tracked(stop_event):
        assert not stop_event.is_set()
        checked_at.append(scan.queue.progress()["done"])
        assert pool.get_best_setups()[0].symbol == BTC

    def scanner():
        return ScanService(runtime, ScanQueue(path), inventory, analysis_gap_seconds=0, continuous=True,
                           refresh_tracked_setups=refresh_tracked)
    scan = scanner()
    scan.roll_cycle()
    gen = scan.queue.current_generation()
    retry = []
    def analyze(symbol):
        if symbol == symbols[1] and not retry:
            retry.append(symbol)
            return {"ok":False, "error":"temporary"}
        done = scan.queue.progress()["done"]
        if done < 10:
            assert not pool.get_best_setups()
        else:
            assert checked_at[-1] == done - done % 10
        if done == 48:
            scan._stop_event.set()
        row = observation(symbol, setup=symbol==BTC)
        return {"ok":True, "cycle_result":row}
    runtime.analyze_for_cycle.side_effect = analyze
    scan._worker_loop()
    assert scan.queue.progress()["done"] == 49 and retry
    assert checked_at == list(range(10, 50, 10))
    assert pool.get_best_setups()[0].symbol == BTC
    assert not pool.tracking.tracked("-10")
    scan.queue.close()
    scan = scanner()
    assert scan.queue.current_generation() == gen
    first = True
    def finish(symbol):
        nonlocal first
        if first:
            first = False
            return {"ok":True, "cycle_result":observation(symbol, setup=False)}
        scan._stop_event.set()
        return {"ok":False, "error":"temporary"}
    runtime.analyze_for_cycle.side_effect = finish
    scan._worker_loop()
    assert scan.queue.progress(gen)["done"] == 50
    assert checked_at == list(range(10, 51, 10))
    assert scan.queue.current_generation() == gen+1 and scan.queue.progress()["total"] == 50
    assert pool.get_best_setups()[0].symbol == BTC
    assert not pool.publish_cycle(gen, [])
    bot = service()
    assert "BTC" in bot.execute_command("/havuz")
    assert not pool.tracking.tracked(bot.chat_id)
    assert "BTC" in bot.execute_command("/eniyi5")
    assert "BTC" in bot.execute_command("/islemler")
    scan.queue.close()


def test_notification_retry_only_blocks_same_symbol_unless_rate_limited(pool, monkeypatch):
    import time
    from telegram_tracking import event

    now = [1_800_000_000]
    monkeypatch.setattr(time, "time", lambda: now[0])
    store = pool.tracking
    bnb = "BNB/USDT:USDT"
    plan = dict(entry=100, stop_loss=90, tp1=110, tp2=120, tp3=130)
    with store._transaction() as conn:
        event(conn, "chat", BTC, 1, "TP1", "BTC TP1", plan)
        event(conn, "chat", BTC, 1, "STOP", "BTC STOP", plan)
        event(conn, "chat", bnb, 1, "STOP", "BNB STOP", plan)

    first, message, attempt = store.claim_notification("chat")
    assert "BTC TP1" in message
    store.finish_notification("chat", first, attempt, "retry", retry_after=60)
    other, message, attempt = store.claim_notification("chat")
    assert "BNB STOP" in message
    store.finish_notification("chat", other, attempt, "retry", retry_after=90, rate_limit_seconds=90)
    now[0] += 60
    assert store.claim_notification("chat") is None

    now[0] += 30
    retry, _, attempt = store.claim_notification("chat")
    assert retry == first and attempt == 2
    store.finish_notification("chat", retry, attempt, "sent", message_id=1)
    _, message, _ = store.claim_notification("chat")
    assert "BTC STOP" in message



def test_restart_checks_published_batch_before_claiming_next_symbol(tmp_path, pool):
    queue = ScanQueue(tmp_path/"queue")
    symbols = [BTC] + [f"S{i}/USDT:USDT" for i in range(49)]
    generation = queue.rebuild(symbols)["generation"]
    for _ in range(10):
        claim = queue.claim_next()
        symbol = claim["symbol"]
        queue.complete(symbol, True, claim=claim, result=observation(symbol, setup=symbol == BTC))

    runtime = MagicMock()
    runtime._opportunity_pool.return_value = pool

    def interrupt(stop_event):
        stop_event.set()

    scanner = ScanService(runtime, queue, MagicMock(), continuous=True, refresh_tracked_setups=interrupt)
    scanner.roll_cycle()
    marker = pool.tracking.get_meta("published_scan_batch")
    assert marker
    assert not pool.tracking.get_meta("checked_scan_batch")
    assert queue.progress()["done"] == 10

    calls = []
    scanner = ScanService(runtime, queue, MagicMock(), continuous=True, analysis_gap_seconds=0,
                          refresh_tracked_setups=lambda _: calls.append("check"))

    def analyze(symbol):
        calls.append(symbol)
        scanner._stop_event.set()
        return {"ok": True, "cycle_result": observation(symbol, setup=False)}

    runtime.analyze_for_cycle.side_effect = analyze
    scanner._worker_loop()
    assert calls == ["check", symbols[10]]
    assert pool.tracking.get_meta("checked_scan_batch") == marker
    assert queue.progress(generation)["done"] == 11
    queue.close()


def test_smaller_persisted_scan_still_publishes_results(tmp_path, pool):
    from opportunity_pool import SetupCandidate

    other_symbol = "ETH/USDT:USDT"
    other = SetupCandidate.from_dict(observation(other_symbol)["setup"])
    pool.add_candidate(other)
    pool.validate_candidate(other.setup_id)
    queue = ScanQueue(tmp_path / "queue")
    try:
        generation = queue.rebuild([BTC])["generation"]
        claim = queue.claim_next()
        row = observation()
        row["funnel"] = {"raw": 2, "passed": 1, "rejected": ["STOP_BELOW_ATR_FLOOR"]}
        queue.complete(BTC, True, claim=claim, result=row)
        runtime = MagicMock()
        runtime._opportunity_pool.return_value = pool
        inventory = MagicMock()
        inventory.get_ranked_symbols.return_value = [BTC]
        scanner = ScanService(runtime, queue, inventory, continuous=True)
        scanner.roll_cycle()
        assert {item.symbol for item in pool.get_best_setups()} == {BTC, other_symbol}
        assert int(pool.tracking.get_meta("published_generation")) == generation
        assert queue.current_generation() > generation
        status = service().handle_pool_status()
        assert "Son havuz güncellemesi" in status
        assert "Son yayında 1 analiz · 1 seçilen setup" in status
        summary = pool.get_stats()["last_cycle_summary"]
        assert (summary["analyzed"], summary["raw"], summary["passed"]) == (1, 2, 1)
        assert summary["top_rejection"] == ["STOP_BELOW_ATR_FLOOR", 1]
    finally:
        queue.close()


@pytest.mark.parametrize("age", [5, 75])
def test_scan_publishes_market_before_waiting_for_full_batch(tmp_path, pool, monkeypatch, age):
    import time

    now = 1_800_000_000
    monkeypatch.setattr(time, "time", lambda: now)
    queue = ScanQueue(tmp_path / "queue")
    try:
        queue.rebuild([BTC] + [f"S{i}/USDT:USDT" for i in range(1, 50)])
        claim = queue.claim_next()
        row = observation(stamp=(now - age) * 1000)
        row["setup"].update(entry_type="MARKET", created_at_ms=row["observed"])
        queue.complete(BTC, True, claim=claim, result=row)
        runtime = MagicMock()
        runtime._opportunity_pool.return_value = pool
        refresh = MagicMock()
        scanner = ScanService(runtime, queue, MagicMock(), continuous=True, refresh_tracked_setups=refresh)
        scanner.roll_cycle()
        assert pool.get_best_setups()[0].symbol == BTC
        assert queue.progress()["done"] == 1
        refresh.assert_called_once()
    finally:
        queue.close()


def test_cycle_reports_selected_admitted_and_expired_as_distinct_counts(tmp_path, pool, monkeypatch):
    import time

    now = 1_800_000_000
    monkeypatch.setattr(time, "time", lambda: now)
    queue = ScanQueue(tmp_path / "queue")
    try:
        symbols = [BTC, "ETH/USDT:USDT"]
        generation = queue.rebuild(symbols)["generation"]
        for _ in symbols:
            claim = queue.claim_next()
            symbol = claim["symbol"]
            row = observation(symbol, stamp=now * 1000)
            if symbol == BTC:
                row["setup"].update(entry_type="MARKET", created_at_ms=(now - 121) * 1000)
            queue.complete(symbol, True, claim=claim, result=row)

        runtime = MagicMock()
        runtime._opportunity_pool.return_value = pool
        scanner = ScanService(runtime, queue, MagicMock(), continuous=True)
        assert scanner._publish_scan_batches(pool, generation, complete=True)
        assert [item.symbol for item in pool.get_best_setups()] == ["ETH/USDT:USDT"]

        summary = pool.get_stats()["last_cycle_summary"]
        assert summary["selected"] == 2
        assert summary["pool_admitted"] == 1
        assert summary["pool_rejected"] == {"MARKET_WINDOW_EXPIRED": 1}
        assert "2 seçilen setup · 1 havuza alınan" in service().handle_pool_status()
        assert not pool.publish_cycle(generation, [], batch_cursor=2)
    finally:
        queue.close()


def test_cycle_summarizes_latest_publication_per_reanalyzed_symbol(pool, monkeypatch):
    import time

    clock = [1_800_000_000]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    first = observation(stamp=clock[0] * 1000)
    assert pool.publish_cycle(1, [first], batch_cursor=1)
    clock[0] += 1
    second = observation(stamp=clock[0] * 1000)
    second["setup"].update(entry_type="MARKET", setup_id="btc-market-recheck",
                           created_at_ms=clock[0] * 1000)
    assert pool.publish_cycle(1, [second], batch_cursor=2)
    assert pool.publish_cycle(1, [], summary={"analyzed": 1, "selected": 1})

    summary = pool.get_stats()["last_cycle_summary"]
    assert summary["pool_admitted"] == 1
    assert summary["pool_admitted_ids"] == ["btc-market-recheck"]
    assert summary["pool_counted"] == 1

    clock[0] += 121
    report = service().handle_pool_status()
    assert "Güncel giriş adayı: 0" in report
    assert "1 seçilen setup · 1 havuza alınan" in report
    assert "Yayından sonraki havuz çıkışları · MARKET giriş süresi doldu (1)" in report


def test_cycle_reports_incomplete_publication_records_for_an_upgrade_mid_scan(pool):
    import json

    pool.tracking.set_meta("scan_publication_outcomes", json.dumps({
        "generation": 1, "selected": 4, "admitted": 2, "rejected": {},
    }))
    assert pool.publish_cycle(1, [observation(setup=False)], batch_cursor=10)
    assert pool.publish_cycle(1, [], summary={"analyzed": 10, "selected": 4})

    report = service().handle_pool_status()
    assert "Havuz kabul kaydı eksik · 0/4 seçim kayda geçmiş" in report
    assert "4 seçilen setup · 0 havuza alınan" not in report


def test_configured_300_symbol_scan_publishes_after_ten_and_refreshes_tracking(tmp_path, pool):
    queue = ScanQueue(tmp_path / "queue")
    try:
        symbols = [BTC] + [f"S{i}/USDT:USDT" for i in range(1, 300)]
        queue.rebuild(symbols, ranking_source="gateio_24h_quote_volume")
        runtime = MagicMock()
        runtime._opportunity_pool.return_value = pool
        refreshed = MagicMock()
        scanner = ScanService(runtime, queue, MagicMock(), continuous=True, universe_limit=300,
                              refresh_tracked_setups=refreshed)
        scanner.ensure_workers = MagicMock()
        assert scanner.start_scan(300)["selected"] == 300
        for i in range(10):
            claim = queue.claim_next()
            symbol = claim["symbol"]
            queue.complete(symbol, True, claim=claim, result=observation(symbol, setup=(i == 0)))
        scanner.roll_cycle()
        refreshed.assert_called_once()
        assert pool.get_best_setups()[0].symbol == BTC
        assert queue.progress()["pending"] == 290
    finally:
        queue.close()


def test_scan_publishes_and_checks_tracking_after_ten_terminal_jobs_including_failures(tmp_path, pool):
    from contextlib import closing

    symbols = [BTC] + [f"S{i}/USDT:USDT" for i in range(1, 12)]
    with closing(ScanQueue(tmp_path / "queue", max_retries=1)) as queue:
        queue.rebuild(symbols)
        runtime = MagicMock()
        runtime._opportunity_pool.return_value = pool
        checkpoints = []

        def refresh_tracked(_stop_event):
            progress = queue.progress()
            assert [candidate.symbol for candidate in pool.get_best_setups()] == [BTC]
            checkpoints.append((progress["done"], progress["failed"]))

        scanner = ScanService(runtime, queue, MagicMock(), continuous=True, universe_limit=len(symbols),
                              analysis_gap_seconds=0, refresh_tracked_setups=refresh_tracked)

        def analyze(symbol):
            if symbol == symbols[10]:
                assert checkpoints == [(9, 1)]
                scanner._stop_event.set()
            if symbol == symbols[1]:
                return {"ok": False, "error": "missing_market_data"}
            return {"ok": True, "cycle_result": observation(symbol, setup=symbol == BTC)}

        runtime.analyze_for_cycle.side_effect = analyze
        scanner._worker_loop()
        assert checkpoints == [(9, 1)]
        assert runtime.analyze_for_cycle.call_count == 12


def test_chat_lifecycle_cleanup_outbox_and_restart(pool):
    chat = service()
    other = service("13")
    pool.clean_published_if_due(100)
    first = observation()
    pool.publish_cycle(1,[first])
    chat.execute_command("/eniyi10")
    chat.execute_command("/eniyi5")
    assert len(pool.tracking.tracked(chat.chat_id)) == 1
    assert not pool.clean_published_if_due(DAY+99)
    assert pool.clean_published_if_due(DAY+100)
    assert "BTC" in chat.execute_command("/eniyi5")
    assert "GİRİŞ BEKLEYENLER" in chat.execute_command("/islemler")
    pool.publish_cycle(2,[observation(stamp=2,setup=False)])
    assert "GİRİŞ BEKLEYENLER" in chat.execute_command("/islemler")
    pool.publish_cycle(3,[observation(stamp=3,setup=False,broken=True)])
    assert "GİRİŞ BEKLEYENLER" not in chat.execute_command("/islemler")
    recovered = observation(stamp=4)
    pool.publish_cycle(4,[recovered])
    # Pool recovery alone must not re-enroll an invalidated trade.
    assert "GİRİŞ BEKLEYENLER" not in chat.execute_command("/islemler")
    assert "BTC" in chat.execute_command("/eniyi5")
    assert "GİRİŞ BEKLEYENLER" in chat.execute_command("/islemler")
    assert "BTC" not in other.execute_command("/islemler")
    chat._api = MagicMock(return_value={"message_id": 1, "chat":{"id":chat.chat_id}})
    chat._deliver_notifications()
    chat._deliver_notifications()
    assert chat._api.call_count == 2
    for call in chat._api.call_args_list:
        assert "Stop: 49500.0" in call.args[1]["text"]
        assert "TP1: 51000.0 | TP2: 52000.0 | TP3: 53000.0" in call.args[1]["text"]
    assert "TP3: 53000.0" in chat.execute_command("/islemler")
    assert "KALDIRILDI" in chat._api.call_args_list[0].args[1]["text"]
    assert "YENİ SETUP" in chat._api.call_args_list[1].args[1]["text"]
    again = OpportunityPool(base_path=pool.base_path, auto_persist=False)
    try:
        assert len(again.tracking.tracked(chat.chat_id)) == 2
        assert again.tracking.get_meta("pool_cleanup_ms") == str(DAY+100)
        assert not again.tracking.pending_notifications(chat.chat_id)
    finally:
        again.stop()


def test_manual_command_replaces_waiting_and_rejects_late_observation(pool):
    bot = service()
    row = observation(stamp=10)
    bot.runtime.normalize_symbol.return_value = BTC
    result = engine_shaped_result()
    result["strategy_lab"]["regime"] = {"label":"TREND"}
    result["strategy_lab"]["selected"].update(risk_validation={"eligible":True},
        risk_plan={"final_geometry_reconciled":True,"risk_setup_valid":True})
    bot.runtime.analyze_symbol.return_value = dict(ok=True, result=result,cycle_result=row)
    assert "LONG" in bot.execute_command("/btc")
    assert not pool.get_best_setups()
    assert len(pool.tracking.tracked(bot.chat_id)) == 1
    changed = observation(stamp=11)
    changed["setup"].update(setup_id="next",tp3=54000)
    pool.tracking.follow_analysis(bot.chat_id,changed)
    pool.publish_cycle(1,[row])
    records = pool.tracking.tracked(bot.chat_id)
    assert [r[2] for r in records] == ["WAITING","INVALIDATED"]
    assert records[0][3]["tp3"] == 54000


@pytest.mark.parametrize("finish",["targets","stop","ambiguous"])
def test_virtual_candles_and_midnight(pool, finish, monkeypatch):
    import datetime as dt
    import telegram_tracking
    from zoneinfo import ZoneInfo
    zone = ZoneInfo("Europe/Istanbul")
    now = dt.datetime(2026,11,18,20,0,tzinfo=zone)
    start = int(now.timestamp()*1000)
    monkeypatch.setattr(telegram_tracking.time,"time",lambda:start/1000)
    chat = service()
    pool.tracking.follow_analysis(chat.chat_id,observation())
    def bar(i, low, high):
        return SimpleNamespace(time=start+300000*i, low=low, high=high, open=(low+high)/2, close=(low+high)/2)
    def advance(i,low,high):
        monkeypatch.setattr(telegram_tracking.time,"time",lambda:(start+(i+1)*300000)/1000)
        pool.tracking.advance_tracking(BTC,[bar(i,low,high)])
        return pool.tracking.tracked(chat.chat_id)[0]
    assert advance(1,51000,52000)[2]=="WAITING"
    assert advance(2,49999,50050)[2]=="ACTIVE"
    pool.publish_cycle(1,[observation(stamp=3,setup=False,broken=True)])
    assert pool.tracking.tracked(chat.chat_id)[0][2]=="ACTIVE"
    if finish=="ambiguous":
        assert advance(3,49000,52000)[2]=="AMBIGUOUS"
    elif finish=="stop":
        assert advance(3,49400,49800)[3]["status"]=="SL"
    else:
        assert advance(3,50500,51100)[3]["tps_hit"]==[1]
        assert advance(4,51500,52100)[3]["tps_hit"]==[1,2]
        assert advance(5,52500,53100)[3]["status"]=="TP3"
    kinds=[m for _,m in pool.tracking.pending_notifications(chat.chat_id)]
    assert len(kinds)==len(set(kinds))
    class Tomorrow(dt.datetime):
        @classmethod
        def now(cls,tz=None):
            return now + dt.timedelta(days=1)
    monkeypatch.setattr(telegram,"datetime",Tomorrow)
    if finish!="ambiguous":
        assert "İŞLEMLERİM — 0" in chat.execute_command("/islemler")
        assert "BTC" in chat.execute_command("/gecmis")
    else:
        assert "belirsiz" in chat.execute_command("/islemler")


@pytest.mark.parametrize("cmd",TELEGRAM_COMMANDS,ids=lambda cmd:cmd.name)
def test_menu_group_dispatch_arguments_and_service_failure(cmd, monkeypatch):
    bot = service()
    bot._bot_username = "atlas"
    handler = MagicMock(return_value="sonuç")
    monkeypatch.setattr(bot,cmd.handler,handler)
    arg = "20" if cmd.parameter_name=="limit" else "BTC"
    raw = f"/{cmd.name}@atlas" + (f" {arg}" if cmd.takes_parameter else "")
    import time
    update = dict(message=dict(chat={"id":bot.chat_id},text=raw,date=int(time.time())))
    if cmd.name == "kapat":
        bot._tracking_owner_id = "123"
        update["message"]["from"] = {"id": 123}
    bot._handle_update(update)
    queued, *_ = bot._command_queue.get_nowait()
    assert bot.execute_command(queued)=="sonuç"
    if cmd.takes_parameter:
        handler.assert_called_once_with(arg)
    invalid = f"/{cmd.name}" + ("" if cmd.takes_parameter else " extra")
    if cmd.optional_parameter:
        assert bot.execute_command(invalid) == "sonuç"
        handler.assert_called_with()
    else:
        assert "KULLANIM" in bot.execute_command(invalid)
    handler.side_effect = RuntimeError("internal")
    assert bot.execute_command(raw)=="Komut tamamlanamadı. Biraz sonra tekrar deneyin."
    update["message"]["chat"]["id"]="other"
    bot._handle_update(update)
    assert bot._command_queue.empty()



def test_failed_telegram_delivery_keeps_explicit_selection_durable(pool):
    bot = service()
    pool.publish_cycle(1, [observation()])
    bot._api = MagicMock(side_effect=RuntimeError("transport"))
    bot._command_and_reply("/eniyi5")
    # The command was accepted even when Telegram's outbound delivery failed.
    # Never lose the requested portfolio as a side effect of a network error.
    assert len(pool.tracking.tracked(bot.chat_id)) == 1
    assert "BTC" in bot.handle_islemler()
    bot._api.side_effect = None
    bot._command_and_reply("/eniyi5")
    assert len(pool.tracking.tracked(bot.chat_id)) == 1


def test_concurrent_revisions_keep_newest_observation(pool):
    from concurrent.futures import ThreadPoolExecutor
    def request(stamp):
        row = observation(stamp=stamp)
        row["setup"]["setup_id"] = str(stamp)
        row["setup"]["tp3"] += stamp
        pool.tracking.follow_analysis("-1", row)
    with ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(request, [1, 10, 8, 5, 10, 7]))
    live = [plan for _,_,state,plan in pool.tracking.tracked("-1") if state=="WAITING"]
    assert len(live)==1 and live[0]["tp3"]==53010


@pytest.mark.parametrize("reject_market", [False, True])
def test_runtime_market_input_to_stage_and_manual_portfolio(pool, monkeypatch, reject_market):
    import time
    import threading
    import atlas_runtime as module
    runtime = make_runtime()
    runtime._journal_lock = threading.Lock()
    runtime.engine = MagicMock()
    runtime.engine.analyze.return_value = engine_shaped_result(entry_type="MARKET" if reject_market else "LIMIT")
    selected = runtime.engine.analyze.return_value["strategy_lab"]["selected"]
    runtime.engine.analyze.return_value["strategy_lab"]["regime"]={"label":"TREND"}
    selected.update(risk_validation={"eligible": True}, risk_plan={
        "final_geometry_reconciled": True, "risk_setup_valid": True})
    runtime._scanner_stats = {}
    runtime._strategy_telemetry = {}
    runtime._latest_analysis_by_symbol = {}
    runtime._latest_analysis_at = {}
    for name in ("_inc","_log","_set_status","_accumulate_strategy_telemetry","_register_result",
                 "_prune_latest_analyses"):
        monkeypatch.setattr(runtime,name,MagicMock())
    monkeypatch.setattr(runtime,"_get_analysis_lock",lambda symbol:threading.Lock())
    monkeypatch.setattr(runtime,"symbol_exists",lambda symbol:True)
    for name in ("get_correlation_universe","get_smt_universe"):
        monkeypatch.setattr(module,name,lambda **kwargs:{})
    bar = SimpleNamespace(time=int(time.time()*1000)-901000,open=50000,low=49900,high=50100,close=50000,volume=10)
    monkeypatch.setattr(module,"get_market_data",lambda *args,**kwargs:{"symbol":BTC,"15m":[bar], "data_provenance": {}})
    monkeypatch.setattr("market_plan_safety.check_market_plan", lambda *args, **kwargs: (False, "MARKET_1M_HISTORY_GAP"))
    if reject_market:
        def blocked_result(data, *, track_signal, market_preflight):
            assert market_preflight(selected) == (False, "MARKET_1M_HISTORY_GAP")
            result = runtime.engine.analyze.return_value
            result["strategy_lab"]["selected"] = None
            return result
        runtime.engine.analyze.side_effect = blocked_result
    result = runtime.analyze_for_cycle(BTC)
    assert result["ok"], result.get("error")
    if reject_market:
        assert result["result"]["strategy_lab"]["selected"] is None
        assert result["cycle_result"]["setup"] is None
        assert "mean_reversion" in result["cycle_result"]["broken"]
        assert runtime._strategy_telemetry["market_preflight_rejections"]["MARKET_1M_HISTORY_GAP"] == 1
        return
    assert result["cycle_result"]["setup"] and not pool.get_best_setups()
    bot = telegram.TelegramCommandService(runtime,"offline","1")
    assert "LONG" in bot.execute_command("/btc")
    assert "GİRİŞ BEKLEYENLER" in bot.execute_command("/islemler")
    assert not pool.get_best_setups()
    pool.publish_cycle(1,[result["cycle_result"]])
    assert pool.get_best_setups()[0].setup_version==1
    assert bot.execute_command("/eniyi5").count("BTC")==1


def test_delivery_claim_has_one_owner_and_unknown_result_survives_restart(pool):
    from concurrent.futures import ThreadPoolExecutor
    bot = service()
    pool.publish_cycle(1,[observation()])
    bot.execute_command("/eniyi5")
    pool.publish_cycle(2,[observation(stamp=2,setup=False,broken=True)])
    with ThreadPoolExecutor(max_workers=4) as threads:
        claims = list(threads.map(lambda _: pool.tracking.claim_notification(bot.chat_id), range(4)))
    claim, = [item for item in claims if item]
    event_id, _, attempt = claim
    assert pool.tracking.claim_notification("13") is None
    # Simulate the process disappearing after the send intent was committed.
    with pool.tracking._transaction() as conn:
        conn.execute("UPDATE chat_event_delivery SET next_at=0 WHERE event_id=?", (event_id,))
    again = OpportunityPool(base_path=pool.base_path,auto_persist=False)
    try:
        assert not again.tracking.claim_notification(bot.chat_id)
        assert again.tracking.unconfirmed_notifications(bot.chat_id)==1
        again.tracking.finish_notification("13",event_id,attempt,"sent",message_id=123)
        assert again.tracking.unconfirmed_notifications(bot.chat_id)==1
    finally:
        again.stop()


@pytest.mark.parametrize("failure", ["retry","uncertain","wrong_chat"])
def test_delivery_requires_acknowledgement_and_only_retries_definite_failure(pool, failure, monkeypatch):
    import pool_store
    bot = service()
    pool.publish_cycle(1,[observation()])
    bot.execute_command("/eniyi5")
    pool.publish_cycle(2,[observation(stamp=2,setup=False,broken=True)])
    now = [1000]
    monkeypatch.setattr(pool_store.time,"time",lambda:now[0])
    bad = telegram.TelegramDeliveryError(failure, retry_after=30) if failure!="wrong_chat" else {
        "chat":{"id":999},"message_id":321}
    bot._api = MagicMock(side_effect=[bad,{"chat":{"id":bot.chat_id},"message_id":234}])
    bot._deliver_notifications()
    bot._deliver_notifications()
    assert bot._api.call_count==1
    now[0]+=31
    bot._deliver_notifications()
    if failure=="retry":
        assert bot._api.call_count==2
        assert not pool.tracking.pending_notifications(bot.chat_id)
    else:
        assert bot._api.call_count==1
        assert pool.tracking.unconfirmed_notifications(bot.chat_id)==1


def test_replacement_during_external_reply_preserves_membership(pool):
    bot = service()
    pool.publish_cycle(1,[observation()])
    def send(*args,**kwargs):
        updated = observation(stamp=2)
        updated["setup"].update(setup_id="replacement",tp3=54000)
        pool.publish_cycle(2,[updated])
        return {"message_id":5,"chat":{"id":bot.chat_id}}
    bot._api = send
    bot._command_and_reply("/eniyi5")
    plans = pool.tracking.tracked(bot.chat_id)
    assert [(p[2],p[3]["tp3"]) for p in plans]==[("WAITING",54000),("INVALIDATED",53000)]


def test_replayed_market_snapshot_cannot_rewind_partial_pnl(pool, monkeypatch):
    import time
    start = int(time.time() // 900) * 900_000
    monkeypatch.setattr(time, "time", lambda: start / 1000)
    from types import SimpleNamespace
    bot = service()
    row = observation()
    row["setup"]["execution_costs"]={"partial_exit_weights":{"tp1":0.2,"tp2":0.3,"tp3":0.5}}
    pool.tracking.follow_analysis(bot.chat_id,row)
    start = pool.tracking.tracked(bot.chat_id)[0][3]["opened_at"]
    def bar(i, low, high, close):
        return SimpleNamespace(time=start+300000*i,low=low,high=high,close=close,open=close)
    fill, partial = bar(1,49950,50050,50000), bar(2,50600,51050,50900)
    monkeypatch.setattr(time, "time", lambda: start / 1000 + 2700)
    pool.tracking.advance_tracking(BTC,[fill,partial])
    pool.tracking.advance_tracking(BTC,[fill])
    outcome=pool.tracking.tracked(bot.chat_id)[0][3]
    assert outcome["tps_hit"]==[1]
    assert outcome["realized_r"]==pytest.approx(.4)
    assert outcome["open_r"]==pytest.approx(.8*900/500)
    assert outcome["mark_time"]==partial.time+300000


def test_published_rr_requires_finite_cost_adjusted_reward():
    runtime=make_runtime()
    selected=engine_shaped_result()["strategy_lab"]["selected"]
    selected.pop("estimated_net_rr")
    assert runtime._setup_to_candidate(selected,BTC) is None
    selected["risk_plan"]={"weighted_net_rr":1.25}
    selected["estimated_net_rr"]=2.5
    assert runtime._setup_to_candidate(selected,BTC).net_rr_after_costs==1.25


def test_pr219_jobs_without_staged_evidence_are_repaired_before_publication(tmp_path,pool):
    queue=ScanQueue(tmp_path/"old")
    symbols=[BTC]+[f"T{i}/USDT:USDT" for i in range(49)]
    generation=queue.rebuild(symbols)["generation"]
    while (claim:=queue.claim_next()):
        symbol=claim["symbol"]
        row=observation(symbol,setup=False) if symbol!=BTC else None
        queue.complete(symbol,True,claim=claim,result=row)
    runtime=MagicMock()
    runtime._opportunity_pool.return_value=pool
    scanner=ScanService(runtime,queue,MagicMock(),continuous=True)
    scanner.roll_cycle()
    assert queue.current_generation()==generation and queue.progress()["done"]==49
    assert not pool.tracking.get_meta("published_generation")
    claim=queue.claim_next()
    assert claim["symbol"]==BTC
    queue.complete(BTC,True,claim=claim,result=observation())
    scanner.roll_cycle()
    assert pool.get_best_setups()[0].symbol==BTC
    scanner.roll_cycle()
    assert queue.progress()["pending"]==0
    queue.close()


def test_smc_without_h4_and_invalid_generators_are_not_structural_invalidation(monkeypatch):
    import strategy_lab
    report=strategy_lab.SevenStrategyLab().analyze({"symbol":BTC})
    smc=next(row for row in report["strategies"] if row["strategy_id"]=="smc")
    assert smc["status"]=="MISSING_DATA"
    monkeypatch.setattr(strategy_lab,"_setup_diagnostic",lambda *args,**kwargs:"INVALID_DATA: ATR unavailable")
    report=strategy_lab.SevenStrategyLab().analyze({"symbol":BTC})
    assert {row["status"] for row in report["strategies"]}=={"INVALID_DATA"}


@pytest.mark.parametrize("command", ["/kaldir arb", "/kaldır@atlas arb", "/çıkart@atlas arb"])
def test_remove_and_resume_symbol_persists_and_is_chat_scoped(tmp_path, monkeypatch, command):
    import time
    from telegram_command_service import is_recognized_command

    path = tmp_path / "manual"
    pool = OpportunityPool(base_path=path, auto_persist=False)
    bot = service()
    other = service("other")
    arb = "ARB/USDT:USDT"
    now = int(time.time() * 1000)
    try:
        seen = observation(arb, stamp=now-5000)
        monkeypatch.setattr(opportunity_pool, "_pool_instance", pool)
        for chat in (bot, other):
            pool.tracking.follow_analysis(chat.chat_id, seen)
        pool.tracking.follow_analysis(bot.chat_id, observation())
        assert is_recognized_command(command)
        assert "çıkarıldı" in bot.execute_command(command)
        assert "listesinde yok" in bot.execute_command("/cikart ARB/USDT")
        assert "ARB" not in bot.execute_command("/işlemler")
        assert "BTC" in bot.execute_command("/işlemler")
        assert "ARB" in other.handle_islemler()
        assert "Kullanıcı takipten çıkardı" in bot.handle_history()
        pool.stop()
        pool = OpportunityPool(base_path=path, auto_persist=False)
        monkeypatch.setattr(opportunity_pool, "_pool_instance", pool)
        newer = observation(arb, stamp=now+2000)
        pool.tracking.follow_delivered(bot.chat_id, [newer])
        assert "ARB" not in bot.handle_islemler()
        assert "takip açıldı" in bot.execute_command("/ekle ARB")
        pool.tracking.follow_delivered(bot.chat_id, [seen])
        assert "ARB" not in bot.handle_islemler()
        pool.tracking.follow_analysis(bot.chat_id, observation(arb, stamp=int(time.time()*1000)+1))
        assert "ARB" in bot.handle_islemler()
        assert len([row for row in pool.tracking.tracked(bot.chat_id) if row[0]==arb]) == 2
    finally:
        pool.stop()


def test_ekle_follows_current_pool_limit_without_another_analysis(pool):
    bot = service()
    other = service("other")
    symbol = "BTR/USDT:USDT"
    observed = observation(symbol)
    assert pool.publish_cycle(1, [observed])
    pool.tracking.set_symbol_tracking(bot.chat_id, symbol, enabled=True)
    pool.tracking.set_symbol_tracking(bot.chat_id, symbol, enabled=False)
    assert not pool.tracking.tracked(bot.chat_id)

    reply = bot.execute_command("/ekle btr")

    assert "BTR için takip açıldı." in reply
    assert "/islemler listesinde takip ediliyor." in reply
    assert "BTR/USDT" in bot.handle_islemler()
    tracked_symbol, _, state, plan = pool.tracking.tracked(bot.chat_id)[0]
    assert (tracked_symbol, state) == (symbol, "WAITING")
    assert plan["entry"] == observed["setup"]["entry_price"]
    assert plan["stop_loss"] == observed["setup"]["stop_loss"]
    assert plan["tp1"] == observed["setup"]["tp1"]
    assert not pool.tracking.tracked(other.chat_id)
    bot.runtime.analyze_symbol.assert_not_called()
    assert "/islemler listesinde takip ediliyor." in bot.execute_command("/ekle BTR")
    assert len(pool.tracking.tracked(bot.chat_id)) == 1


@pytest.mark.parametrize("verified", [False, True])
def test_ekle_verifies_market_before_registering_it(pool, verified):
    import time

    bot = service()
    observed = observation(stamp=int(time.time() * 1000))
    observed["setup"]["entry_type"] = "MARKET"
    assert pool.publish_cycle(1, [observed])
    bot.runtime.verify_market_opportunity.return_value = verified

    reply = bot.execute_command("/ekle BTC")

    bot.runtime.verify_market_opportunity.assert_called_once()
    assert bool(pool.tracking.tracked(bot.chat_id)) is verified
    assert ("MARKET girişi doğrulanamadı." in reply) is not verified


@pytest.mark.parametrize("previous_state, message", [
    ("CLOSED", "işlem daha önce kapandı"),
    ("UNVERIFIED", "önceki giriş kaydı doğrulanamadı"),
])
def test_ekle_explains_terminal_duplicate_but_follows_a_distinct_setup(pool, previous_state, message):
    bot = service()
    symbol = "BTR/USDT:USDT"
    first = observation(symbol, stamp=1)
    pool.publish_cycle(1, [first])
    assert "/islemler listesinde takip ediliyor." in bot.execute_command("/ekle BTR")
    with pool.tracking._transaction() as conn:
        conn.execute(
            "UPDATE chat_plans SET state=?,payload=json_set(payload,'$.resolved_at',1) WHERE chat=? AND symbol=?",
            (previous_state, bot.chat_id, symbol),
        )
    assert "BTR/USDT" not in bot.handle_islemler()
    assert message in bot.execute_command("/ekle BTR")
    assert [row[2] for row in pool.tracking.tracked(bot.chat_id)] == [previous_state]

    distinct = observation(symbol, stamp=2)
    distinct["setup"].update(setup_id="btr-revised-target", tp3=54_000)
    pool.publish_cycle(2, [distinct])
    assert "/islemler listesinde takip ediliyor." in bot.execute_command("/ekle BTR")
    assert [row[2] for row in pool.tracking.tracked(bot.chat_id)] == ["WAITING", previous_state]


def test_ekle_reports_when_following_would_overwrite_newer_tracking_evidence(pool):
    import json

    bot = service()
    symbol = "BTR/USDT:USDT"
    pool.publish_cycle(1, [observation(symbol, stamp=1)])
    pool.tracking.set_meta(f"watch:{bot.chat_id}:{symbol}", json.dumps([2, 2]))

    assert "Takipteki son kontrol, bu havuz planından daha yeni." in bot.execute_command("/ekle BTR")
    assert not pool.tracking.tracked(bot.chat_id)


def test_delivered_top_ten_tracks_current_setups_after_explicit_reenable(pool, monkeypatch):
    import time

    bot = service()
    now = [1_800_000_000]
    monkeypatch.setattr(time, "time", lambda: now[0])
    tut, ub, morpho = ("TUT/USDT:USDT", "UB/USDT:USDT", "MORPHO/USDT:USDT")
    observations = [observation(symbol, stamp=now[0]*1000) for symbol in (tut, ub, morpho)]
    pool.publish_cycle(1, observations)

    now[0] += 1
    for symbol in (tut, ub, morpho):
        pool.tracking.set_symbol_tracking(bot.chat_id, symbol, enabled=True)
    pool.tracking.set_symbol_tracking(bot.chat_id, ub, enabled=False)

    def send(method, payload, **kwargs):
        for symbol in ("TUT/USDT", "UB/USDT", "MORPHO/USDT"):
            assert symbol in payload["text"]
        assert "Bu sembolün takibi kapalı." in payload["text"]
        assert payload["text"].count("Bu setup /islemler listesinde takip ediliyor.") == 2
        now[0] += 900
        # A newer neutral analysis should not prevent tracking the setup still in the pool.
        pool.publish_cycle(2, [observation(tut, stamp=now[0]*1000, setup=False)])
        pool.tracking.set_symbol_tracking(bot.chat_id, morpho, enabled=False)
        return {"message_id": 17, "chat": {"id": bot.chat_id}}

    bot._api = MagicMock(side_effect=send)
    bot._command_and_reply("/eniyi10")
    # The user muted MORPHO during reply delivery; it must not remain an
    # actionable trade even if the request had already been registered.
    active = [(row[0], row[2]) for row in pool.tracking.tracked(bot.chat_id)
              if row[2] in {"WAITING", "ACTIVE", "AMBIGUOUS"}]
    assert active == [(tut, "WAITING")]
    assert "TUT/USDT" in bot.execute_command("/islemler")
    assert "MORPHO/USDT" not in bot.execute_command("/islemler")


@pytest.mark.parametrize(("age_seconds", "confirmed", "can_follow"), [
    (1, False, False), (3600, True, False), (3600, False, True),
])
def test_top_setup_can_follow_new_bulla_while_expired_market_replays(
    pool, monkeypatch, age_seconds, confirmed, can_follow,
):
    import time

    bot = service()
    now = 1_800_000_000
    clock = [now - age_seconds]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    symbol = "BULLA/USDT:USDT"
    old = observation(symbol, stamp=clock[0] * 1000)
    old["setup"].update(entry_price=0.021058, stop_loss=0.01859,
                        tp1=0.024643, tp2=0.031012, tp3=0.038026, entry_type="MARKET")
    pool.tracking.follow_analysis(bot.chat_id, old)
    with pool.tracking._transaction() as conn:
        conn.execute(
            "UPDATE chat_plans SET state='AMBIGUOUS', payload=json_set(payload, "
            "'$.entry_reached', ?, '$.entry_reached_at', ?, '$.retry_count', 5) "
            "WHERE chat=? AND symbol=?",
            (int(confirmed), old["observed"] if confirmed else None, bot.chat_id, symbol),
        )
    clock[0] = now
    new = observation(symbol, stamp=now * 1000)
    new["setup"].update(setup_id="bulla-new", entry_price=0.064748, stop_loss=0.061309,
                        tp1=0.070325, tp2=0.0768, tp3=0.07922)
    pool.publish_cycle(1, [new])

    assert "takibe alınmadı" not in bot.execute_command("/havuz")
    assert [row[1] for row in pool.tracking.tracked(bot.chat_id)] == [1]
    reply = bot.execute_command("/eniyi10")
    assert "0.064748" in reply

    portfolio = bot.execute_command("/islemler")
    bot.execute_command("/eniyi10")
    revisions = [(row[1], row[2]) for row in pool.tracking.tracked(bot.chat_id)]
    assert "0.021058" in portfolio
    notification = pool.tracking.pending_notifications(bot.chat_id)[-1][1]
    if can_follow:
        assert "0.064748" in portfolio
        assert "Bu setup /islemler listesinde takip ediliyor." in reply
        assert revisions == [(2, "WAITING"), (1, "AMBIGUOUS")]
        assert "Önceki kaydın doğrulaması sürüyor." in notification
        evaluate = MagicMock(return_value=None)
        monkeypatch.setattr("telegram_tracking.evaluate", evaluate)
        pool.tracking.advance_tracking(symbol, history=object())
        assert {call.args[1] for call in evaluate.call_args_list} == {"WAITING", "AMBIGUOUS"}
    else:
        assert "0.064748" not in portfolio
        assert "Yeni setup takibe alınmadı. Önceki kayıt doğrulama bekliyor." in reply
        assert revisions == [(1, "AMBIGUOUS")]


def test_pool_hides_stale_evidence_without_ending_waiting_trade(tmp_path, monkeypatch):
    import time
    clock = [1_800_000_000]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    path = tmp_path / "pool"
    pool = OpportunityPool(base_path=path, auto_persist=False)
    row = observation(stamp=clock[0]*1000)
    try:
        pool.publish_cycle(1, [row])
        pool.follow_best("chat", 1)
        clock[0] += 900
        neutral = dict(observation(stamp=clock[0]*1000, setup=False, broken=True), structure_close=51000)
        pool.publish_cycle(2, [neutral])
        assert pool.get_best_setups()[0].setup_id == row["setup"]["setup_id"]
        assert pool.tracking.tracked("chat")[0][2] == "WAITING"
        pool.publish_cycle(3, [dict(row, cutoff=neutral["cutoff"], observed=neutral["observed"])])
        assert pool.tracking.validation_counts() == {row["setup"]["strategy_id"]:1}
        clock[0] += 3 * 3600
        assert not pool.get_best_setups() and pool.get_stats()["needs_revalidation"] == 1
        assert pool.tracking.tracked("chat")[0][2] == "WAITING"
        pool.stop()
        pool = OpportunityPool(base_path=path, auto_persist=False)
        assert pool.get_stats()["validated_stored"] == 1 and not pool.get_best_setups()
        assert not pool.get_recent_history(1)
        breach = dict(neutral, cutoff=clock[0]*1000, observed=clock[0]*1000, structure_close=49499)
        pool.publish_cycle(4, [breach])
        assert pool.get_stats()["validated_stored"] == 0
        assert pool.tracking.tracked("chat")[0][2] == "INVALIDATED"
    finally:
        pool.stop()


def test_priority_tracking_checks_waiting_structure_outside_scan_queue(pool, monkeypatch):
    import threading
    import time

    runtime = make_runtime()
    runtime._waiting_structure_checked = {}
    runtime._opportunity_pool = lambda: pool
    runtime.logger = MagicMock()
    clock = [1800000000]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    row = observation(BTC, stamp=clock[0] * 1000)
    pool.publish_cycle(1, [row])
    pool.follow_best("chat", 1)

    clock[0] += 1800
    cutoff = (clock[0] // 900 - 1) * 900000
    replacement = observation(BTC, stamp=clock[0]*1000, broken=True)
    replacement["setup"]["setup_id"] = "fresh-opportunity"
    evidence = dict(replacement, cutoff=cutoff, structure_close=51000)
    runtime.analyze_for_cycle = MagicMock(return_value={"ok": True, "cycle_result": evidence})
    stop_event = threading.Event()
    runtime._refresh_waiting_structure(stop_event)
    runtime.analyze_for_cycle.assert_called_once_with(BTC)
    assert pool.tracking.tracked("chat")[0][2] == "WAITING"
    runtime._refresh_waiting_structure(stop_event)
    runtime.analyze_for_cycle.assert_called_once_with(BTC)

    clock[0] += 900
    evidence.update(cutoff=cutoff + 900000, observed=clock[0]*1000, structure_close=49499)
    runtime._refresh_waiting_structure(stop_event)
    assert not pool.get_best_setups()
    assert [(row[1], row[2]) for row in pool.tracking.tracked("chat")] == [(1, "INVALIDATED")]
    assert "SETUP KALDIRILDI" in pool.tracking.pending_notifications("chat")[-1][1]


def test_unranked_or_rejected_plan_needs_fresh_selection_to_be_displayed(pool):
    row = observation()
    pool.publish_cycle(1, [row], [BTC])
    pool.publish_cycle(2, [], ["OTHER"])
    assert not pool.get_best_setups() and pool.get_stats()["validated_stored"] == 1
    pool.publish_cycle(3, [], [BTC])
    assert not pool.get_best_setups()
    pool.publish_cycle(4, [dict(row, observed=4)], [BTC])
    assert pool.get_best_setups()
    rejected = dict(row, observed=5, setup=None, blocked_strategies=[row["setup"]["strategy_id"]])
    pool.publish_cycle(5, [rejected], [BTC])
    assert not pool.get_best_setups() and pool.get_stats()["validated_stored"] == 1


def test_closed_setup_cannot_reenter_from_pool_refresh_even_with_new_id(pool):
    """Repeated publication of a stopped trade is not a new entry."""
    row = observation(stamp=10)
    setup = row["setup"]
    chat = "-10"
    pool.tracking.follow_analysis(chat, row)
    original = pool.tracking.tracked(chat)
    assert len(original) == 1
    with pool.tracking._transaction() as conn:
        conn.execute(
            "UPDATE chat_plans SET state='CLOSED', "
            "payload=json_set(payload,'$.status','SL','$.resolved_at',12345) "
            "WHERE chat=? AND symbol=?", (chat, BTC),
        )
    refreshed = dict(row, cutoff=11, observed=11,
                     setup=dict(setup, setup_id=setup["setup_id"] + "-republished"))
    pool.tracking.follow_analysis(chat, refreshed)
    assert len(pool.tracking.tracked(chat)) == 1
    assert pool.tracking.tracked(chat)[0][2] == "CLOSED"

    # A genuinely different entry/stop/target geometry may be followed.
    changed = dict(refreshed, cutoff=12, observed=12,
                   setup=dict(refreshed["setup"], entry_price=setup["entry_price"] * 1.01))
    pool.tracking.follow_analysis(chat, changed)
    assert len(pool.tracking.tracked(chat)) == 2
    assert pool.tracking.tracked(chat)[0][2] == "WAITING"


def test_pool_updates_do_not_create_new_trade_after_followed_trade_closes(pool):
    bot = service()
    pool.publish_cycle(1, [observation()])
    assert not pool.tracking.tracked(bot.chat_id)
    bot.execute_command("/eniyi5")
    assert len(pool.tracking.tracked(bot.chat_id)) == 1
    with pool.tracking._transaction() as conn:
        conn.execute("UPDATE chat_plans SET state='CLOSED' WHERE chat=? AND symbol=?", (bot.chat_id, BTC))
    newer = observation(stamp=2)
    newer["setup"].update(setup_id="new-market-opportunity", tp3=54000)
    pool.publish_cycle(2, [newer])
    assert [state for _, _, state, _ in pool.tracking.tracked(bot.chat_id)] == ["CLOSED"]
    # Only another explicit user command can subscribe to the newly displayed plan.
    bot.execute_command("/eniyi5")
    assert [state for _, _, state, _ in pool.tracking.tracked(bot.chat_id)] == ["WAITING", "CLOSED"]


def test_unrequested_pool_publication_never_creates_trade_from_subscription_alone(pool):
    bot = service()
    pool.tracking.set_symbol_tracking(bot.chat_id, BTC, enabled=True)
    pool.publish_cycle(1, [observation()])
    assert not pool.tracking.tracked(bot.chat_id)


def test_valid_killzone_is_published_before_the_batch_fills_and_ranks_first(tmp_path, pool, monkeypatch):
    from config import Config
    import time

    monkeypatch.setattr(Config, "KILLZONE_ENABLED", True)
    stamp = int(time.time() * 1000)
    ordinary = observation("ETH/USDT:USDT", stamp=stamp)
    pool.publish_cycle(1, [ordinary])
    queue = ScanQueue(tmp_path / "killzone-early")
    try:
        queue.rebuild([BTC] + [f"S{i}/USDT:USDT" for i in range(1, 20)])
        generation = queue.current_generation()
        # Match the next scan generation in an existing pool.
        if generation <= 1:
            queue.rebuild([BTC] + [f"S{i}/USDT:USDT" for i in range(1, 20)])
            generation = queue.current_generation()
        claim = queue.claim_next()
        observed = observation(claim["symbol"], stamp=stamp)
        observed["setup"].update(strategy_id="smc", model_id="SESSION_REVERSAL",
                                 confidence=50, killzone={"session": "LONDON"})
        queue.complete(claim["symbol"], True, claim=claim, result=observed)
        runtime = MagicMock()
        runtime._opportunity_pool.return_value = pool
        scanner = ScanService(runtime, queue, MagicMock(), continuous=True)
        scanner._publish_scan_batches(pool, generation, complete=False)

        assert queue.progress(generation)["done"] == 1
        assert pool.get_best_setups(limit=1)[0].model_id == "SESSION_REVERSAL"
        assert not pool.tracking.tracked("chat")
    finally:
        queue.close()



def test_continuous_scan_prioritizes_and_refreshes_aging_limit(tmp_path, pool, monkeypatch):
    import time

    clock = [1_800_000_000]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    other = "ETH/USDT:USDT"
    initial = observation(stamp=clock[0] * 1000)
    pool.publish_cycle(1, [initial])
    pool.follow_best("-10", 1)
    followed = pool.tracking.tracked("-10")
    runtime = MagicMock()
    runtime._opportunity_pool.return_value = pool
    queue = ScanQueue(tmp_path / "queue")
    inventory = MagicMock()
    inventory.get_ranked_symbols.return_value = [other, BTC]
    scan = ScanService(runtime, queue, inventory, continuous=True)
    try:
        queue.start_new_period()
        scan.roll_cycle()
        gen = queue.current_generation()
        assert queue.progress()["next_symbol"] == other
        clock[0] += 105 * 60
        scan.roll_cycle()
        assert queue.progress()["next_symbol"] == BTC
        assert queue.generation_ranking()["symbols"] == [other, BTC]
        runtime.analyze_for_cycle.assert_not_called()
        job = queue.claim_next()
        assert job["symbol"] == BTC
        queue.complete(BTC, True, claim=job, result=dict(initial))
        clock[0] += 16 * 60
        assert pool.get_stats()["needs_revalidation"] == 1
        assert not pool.get_best_setups()
        recent = observation(stamp=clock[0] * 1000)
        recent["setup"]["tp3"] += 1
        runtime.analyze_for_cycle.return_value = {"ok": True, "cycle_result": recent}
        visible_batch = pool.get_stats()["last_batch_result"]
        scan.roll_cycle()
        runtime.analyze_for_cycle.assert_called_once_with(BTC)
        assert pool.get_best_setups()[0].evidence_at_ms == recent["setup"]["evidence_at_ms"]
        assert pool.get_best_setups()[0].tp3 == recent["setup"]["tp3"]
        assert pool.tracking.tracked("-10") == followed
        assert queue.progress()["done"] == 1 and queue.progress()["pending"] == 1
        assert pool.get_stats()["last_batch_result"] == visible_batch
        scan.roll_cycle()
        runtime.analyze_for_cycle.assert_called_once()
    finally:
        queue.close()
