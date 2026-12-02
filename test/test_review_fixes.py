import asyncio
import base64
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx

from config import Settings
from market_state import market_price_health
from models import ArbitrageOpportunity, MarketDatum


class CollectorReviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_arcus_or_risex_book_failure_keeps_the_other_market(self):
        from collectors.factory import create_collector

        cfg = Settings()
        for name in ("arcus", "risex"):
            collector = create_collector(name, cfg.exchanges[name])
            self.addAsyncCleanup(collector.aclose)
            rows = [{
                "marketDisplayName": f"{asset}-USD", "baseAsset": asset, "volume24hNotional": 1000000,
                "config": {"name": f"{asset}/USDC"}, "quote_volume_24h": 1000000,
            } for asset in ("BTC", "ETH")]

            async def fetch_market(symbol, *_):
                if symbol == "BTCUSDT":
                    raise TimeoutError("book timed out")
                return MarketDatum(symbol, 100, 0)

            with self.subTest(exchange=name), patch.object(
                collector, "_load_markets", new_callable=AsyncMock, return_value=rows
            ), patch.object(collector, "_market", side_effect=fetch_market) as fetch:
                markets = await collector.fetch_markets([])
                self.assertEqual(set(markets), {"ETHUSDT"})
                self.assertEqual(fetch.await_count, 2)

    async def test_aster_caches_even_empty_funding_metadata_for_configured_ttl(self):
        from collectors.aster import AsterCollector

        collector = AsterCollector(Settings().aster)
        collector.settings.metadata_refresh_seconds = 60
        with patch.object(collector._client, "get", new_callable=AsyncMock) as get, patch("time.monotonic") as clock:
            get.return_value = Mock(json=Mock(return_value=[]))
            clock.return_value = 100
            await collector._refresh_intervals()
            clock.return_value = 159
            await collector._refresh_intervals()
            clock.return_value = 160
            await collector._refresh_intervals()
        self.assertEqual(get.await_count, 2)

    async def test_binance_joins_separate_book_ticker(self):
        from collectors.binance import BinanceCollector

        settings = Settings().binance
        collector = BinanceCollector(settings)
        self.addAsyncCleanup(collector.aclose)
        data = {
            "/fapi/v1/fundingInfo": [],
            "/fapi/v1/ticker/24hr": [
                {"symbol": "BTCUSDT", "lastPrice": "100", "quoteVolume": "1500"},
                {"symbol": "ETHUSDT", "lastPrice": "10"},
            ],
            settings.funding_endpoint.path: [{"symbol": "BTCUSDT", "lastFundingRate": "0.001"}],
            "/fapi/v1/ticker/bookTicker": [
                {"symbol": "BTCUSDT", "bidPrice": "99", "askPrice": "101"},
                {"symbol": "ETHUSDT", "bidPrice": "11", "askPrice": "9"},
            ],
        }
        requested = set()
        all_market_requests_started = asyncio.Event()

        async def get(path):
            if path != "/fapi/v1/fundingInfo":
                requested.add(path)
                if len(requested) == 3:
                    all_market_requests_started.set()
                await all_market_requests_started.wait()
            return Mock(json=Mock(return_value=data[path]))

        with patch.object(collector._client, "get", side_effect=get):
            markets = await asyncio.wait_for(collector.fetch_markets([]), 1)
        self.assertEqual((markets["BTCUSDT"].best_bid, markets["BTCUSDT"].best_ask), (99, 101))
        self.assertEqual(markets["BTCUSDT"].volume_24h, 1500)
        self.assertIsNone(markets["ETHUSDT"].best_bid)
        self.assertIsNone(markets["ETHUSDT"].best_ask)

    async def test_cli_discovers_symbols_shared_by_a_subset_of_exchanges(self):
        from monitor import run_cycle

        cfg = Settings()
        cfg.tracked_symbols = []
        books = {
            "binance": {"BTCUSDT": MarketDatum("BTCUSDT", 100, 0)},
            "variational": {"BTCUSDT": MarketDatum("BTCUSDT", 100, 0)},
            "qfex": {"NVDAUSDT": MarketDatum("NVDAUSDT", 100, 0)},
        }
        with patch("monitor.update_pre_settlement_rates"), patch(
            "monitor.analyse_markets", return_value=([], {}, {})
        ) as analyse:
            await run_cycle(cfg, {key: SimpleNamespace(fetch_markets=AsyncMock(return_value=book))
                                  for key, book in books.items()}, AsyncMock())
        self.assertIn("BTCUSDT", analyse.call_args.args[0])

    def test_price_health_tolerates_small_exchange_clock_skew(self):
        market = MarketDatum("BTCUSDT", 100, 0, timestamp=1000.2)
        self.assertEqual(market_price_health(market, now=1000, max_age=5)["age_seconds"], 0)
        self.assertEqual(market_price_health(market, now=994, max_age=5)["status"], "unknown")


class ApiReviewTests(unittest.IsolatedAsyncioTestCase):
    def test_import_creates_logs_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            project = str(Path(__file__).resolve().parents[1])
            result = subprocess.run(
                [sys.executable, "-c", f"import sys; sys.path.insert(0, {project!r}); import api"],
                cwd=directory, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((Path(directory) / "logs/api.log").is_file())

    async def test_cross_origin_position_write_is_not_enabled(self):
        import api

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://test") as client:
            response = await client.options("/api/positions", headers={
                "Origin": "https://other.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            })
        self.assertNotIn("access-control-allow-origin", response.headers)

    async def test_shutdown_closes_collectors_even_if_update_task_failed(self):
        import api

        async def failed():
            raise RuntimeError("update stopped")

        task = asyncio.create_task(failed())
        await asyncio.gather(task, return_exceptions=True)
        collector = SimpleNamespace(aclose=AsyncMock())
        with patch.multiple(api, update_task=task, collectors_hub={"binance": collector}), patch(
            "collectors.session_pool.session_pool.close_all", new_callable=AsyncMock
        ) as close_pool:
            with self.assertRaisesRegex(RuntimeError, "update stopped"):
                await api.shutdown_event()
            self.assertIsNone(api.update_task)
            self.assertEqual(api.collectors_hub, {})
        collector.aclose.assert_awaited_once()
        close_pool.assert_awaited_once()

    async def test_utf8_basic_login_and_invalid_hash(self):
        import api

        password = "测试口令demo"
        user = {"username": "trader", "role": "trader", "password_hash": api._hash_password(password)}
        authorization = "Basic " + base64.b64encode(f"trader:{password}".encode()).decode()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://test") as client:
            with patch.object(api, "_get_user_by_username", return_value=user):
                response = await client.get("/api/me", headers={"Authorization": authorization})
                self.assertEqual(response.status_code, 200, response.text)
                user["password_hash"] = "invalid-hash"
                response = await client.get("/api/me", headers={"Authorization": authorization})
                self.assertEqual(response.status_code, 401)

    async def test_no_admin_created_without_configured_password(self):
        import api

        cfg = SimpleNamespace(exchanges={}, notifications=Settings().notifications)
        with patch.dict("os.environ", clear=True), patch("db.init_db"), patch(
            "db.get_all_users", return_value=[]
        ), patch("db.create_user") as create, patch.object(api, "init_tracker"), patch.object(
            api, "settings", cfg
        ), patch.object(api, "FundingMonitor"), patch.object(api, "update_data_loop", new_callable=AsyncMock):
            await api.startup_event()
            try:
                create.assert_not_called()
            finally:
                await api.shutdown_event()

    async def test_startup_replaces_a_legacy_admin_password_with_configured_value(self):
        import api
        import bcrypt

        legacy = {"id": "owner", "role": "admin", "enabled": True,
                  "password_hash": bcrypt.hashpw(b"admin", bcrypt.gensalt(rounds=4)).decode()}
        cfg = SimpleNamespace(exchanges={}, notifications=Settings().notifications)
        with patch.dict("os.environ", {"POSITION_USER": "admin", "POSITION_PASS": "new-test-password"}), patch(
            "db.init_db"
        ), patch("db.get_all_users", return_value=[legacy]), patch("db.get_user_by_username", return_value=legacy), patch(
            "db.update_user"
        ) as update, patch.object(api, "init_tracker"), patch.object(api, "settings", cfg), patch.object(
            api, "FundingMonitor"
        ), patch.object(api, "update_data_loop", new_callable=AsyncMock):
            await api.startup_event()
            try:
                update.assert_called_once()
                self.assertEqual(update.call_args.args[0], legacy["id"])
                self.assertTrue(api._verify_password("new-test-password", update.call_args.kwargs["password_hash"]))
            finally:
                await api.shutdown_event()

    async def test_user_webhook_must_be_official_when_created_or_updated(self):
        import api

        with patch("db.get_user_by_id", return_value={"role": "trader"}), patch(
            "db.create_user", return_value={}
        ) as create, patch("db.update_user", return_value=True) as update:
            for url in ("https://example.invalid/path", "https://qyapi.weixin.qq.com/not-a-webhook"):
                with self.assertRaises(api.HTTPException) as rejected:
                    await api.create_user_endpoint(api.UserCreate(username="trader", password="test-password",
                                                                   wecom_webhook=url), {})
                self.assertEqual(rejected.exception.status_code, 400)
                with self.assertRaises(api.HTTPException) as rejected:
                    await api.update_user_endpoint("trader", api.UserUpdate(wecom_webhook=url), {})
                self.assertEqual(rejected.exception.status_code, 400)
            create.assert_not_called()
            update.assert_not_called()
            official = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=example"
            await api.update_user_endpoint("trader", api.UserUpdate(wecom_webhook=official), {})
            update.assert_called_once_with("trader", wecom_webhook=official)

    async def test_position_rejects_same_exchange_and_negative_inputs(self):
        import api

        default = {"symbol": "BTCUSDT", "long_exchange": "binance", "short_exchange": "variational"}
        for fields in ({"short_exchange": "BINANCE"}, {"entry_qty": -1},
                       {"entry_price_long": -1}, {"entry_price_short": -1}):
            with self.subTest(fields=fields), patch.object(api, "add_position") as add:
                pos = api.PositionCreate(**(default | fields))
                with self.assertRaises(api.HTTPException) as outcome:
                    await api.create_position(pos, {"id": "owner", "username": "trader"})
                self.assertEqual(outcome.exception.status_code, 400)
                add.assert_not_called()

    async def test_sqlite_failure_in_position_stream_does_not_stop_analysis(self):
        import api
        from collectors.variational import VariationalCollector

        cfg = Settings()
        cfg.schedule.interval_seconds = .02
        collector = Mock(spec=VariationalCollector)
        collector.fetch_markets = AsyncMock(return_value={})
        restarted = asyncio.Event()

        async def stream(*_):
            if collector.stream_position_prices.await_count == 1:
                raise sqlite3.OperationalError("database is locked")
            restarted.set()
            await asyncio.Event().wait()

        collector.stream_position_prices = AsyncMock(side_effect=stream)
        latest = {"raw_exchanges_data": {}, "exchange_status": {}, "last_update": "test"}
        with patch.multiple(api, settings=cfg, collectors_hub={"variational": collector},
                            latest_data=latest, funding_monitor=None), patch.object(
            api, "perform_analysis", new_callable=AsyncMock, return_value=[]
        ) as analyse, patch.object(api, "update_pre_settlement_rates"), patch.object(
            api, "accumulate_funding"
        ), patch.object(api, "check_exit_signals", return_value=[]):
            update = asyncio.create_task(api.update_data_loop())
            try:
                await asyncio.wait_for(restarted.wait(), .5)
                self.assertFalse(update.done())
                analyse.assert_awaited()
            finally:
                update.cancel()
                await asyncio.gather(update, return_exceptions=True)


class NotificationReviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_unapproved_webhook_never_opens_an_http_session(self):
        from notifier import WeChatNotifier

        notifier = WeChatNotifier(Settings().notifications)
        with patch("curl_cffi.requests.AsyncSession") as session:
            session.return_value.__aenter__.return_value.post = AsyncMock(return_value=Mock())
            sent = await notifier._post("https://example.invalid/cgi-bin/webhook/send?key=test", "example")
        self.assertFalse(sent)
        session.assert_not_called()

    async def test_official_webhook_accepts_success_and_disables_redirects(self):
        from notifier import WeChatNotifier

        notifier = WeChatNotifier(Settings().notifications)
        url = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=example"
        with patch("curl_cffi.requests.AsyncSession") as factory:
            client = factory.return_value.__aenter__.return_value
            client.post = AsyncMock(side_effect=[
                Mock(status_code=200, json=Mock(return_value={"errcode": 0})),
                Mock(status_code=302),
                Mock(status_code=200, json=Mock(return_value={"errcode": 93000})),
            ])
            self.assertTrue(await notifier._post(url, "message"))
            self.assertFalse(await notifier._post(url, "message"))
            self.assertFalse(await notifier._post(url, "message"))
            for call in client.post.await_args_list:
                self.assertFalse(call.kwargs["allow_redirects"])

    async def test_overlapping_alerts_respect_cooldown_and_high_funding_apr(self):
        from notifier import WeChatNotifier

        cfg = Settings().notifications
        cfg.wechat_webhook = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test"
        cfg.cooldown_seconds = 1800
        cfg.notify_minute_offset = 0
        cfg.notification_exchanges = []
        notifier = WeChatNotifier(cfg)
        opportunity = ArbitrageOpportunity(
            "BTCUSDT", "long-short", "binance", "variational", 1, 1, .001, "test",
            {"buy_exchange": "binance", "sell_exchange": "variational", "funding_daily_bps": 40},
        )
        now = time.time()
        notifier._last_sent = {"BTCUSDT_long-short": now - 700}
        async def post(*_):
            await asyncio.sleep(0)
            return True

        with tempfile.TemporaryDirectory() as directory:
            notifier._state_file = str(Path(directory) / "state.json")
            with patch.object(notifier, "_post", side_effect=post) as delivery:
                await asyncio.gather(notifier.send([opportunity]), notifier.send([opportunity]))
            delivery.assert_awaited_once()
            self.assertGreater(notifier._load_state()["BTCUSDT_long-short"], now - 700)

    def test_settlement_uses_utc_boundary(self):
        from notifier import _format_next_settlement

        with patch("notifier.datetime", wraps=datetime) as clock:
            clock.now.side_effect = lambda tz=None: (
                datetime(2026, 12, 1, 14, 15, tzinfo=timezone.utc) if tz
                else datetime(2026, 12, 1, 19, 45)
            )
            result = _format_next_settlement(8)
        self.assertIn("16:00 UTC", result)
        self.assertIn("105", result)


class PositionReviewTests(unittest.TestCase):
    def test_missing_rates_and_stale_quotes_do_not_become_zero(self):
        import position_tracker as tracker
        from notifier import _format_exit_alerts

        cfg = Settings()
        cfg.schedule.market_stale_seconds = 30
        cfg.thresholds.funding_reversal_threshold_minutes = 0
        position = {"symbol": "BTCUSDT", "long_exchange": "bulk", "short_exchange": "binance",
                    "entry_qty": 1, "entry_price_long": 100, "entry_price_short": 100}
        now = time.time()
        bulk = MarketDatum("BTCUSDT", 101, .01, timestamp=now - 31)
        binance = MarketDatum("BTCUSDT", 100, None, timestamp=now)
        data = {"bulk": {"BTCUSDT": bulk}, "binance": {"BTCUSDT": binance}}
        with patch.object(tracker, "get_all_positions", return_value={"test": position}), patch.object(
            tracker, "_unfavorable_since", {}
        ):
            self.assertEqual(tracker.check_exit_signals(data, cfg), [])
            binance.funding_rate = 0
            alert, = tracker.check_exit_signals(data, cfg)
        self.assertIsNone(alert["current_price_long"])
        self.assertIsNone(alert["pnl"]["mtm_pnl"])
        self.assertIsNone(alert["pnl"]["total_pnl"])
        self.assertEqual(alert["pnl"]["total_fees"], .17)
        self.assertIn("价差 待报价", _format_exit_alerts([alert]))

    def test_same_second_positions_get_distinct_ids(self):
        import db

        with tempfile.TemporaryDirectory() as directory, patch.object(
            db, "DB_PATH", str(Path(directory) / "positions.db")
        ), patch.object(db, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 1, 12)
            db.init_db()
            owner = db.create_user("test", "unused")["id"]
            args = "BTCUSDT", "long-short", "binance", "variational", 0, 0, 1, 100, 100, owner
            first = db.create_position(*args)
            second = db.create_position(*args)
            self.assertNotEqual(first["id"], second["id"])

    def test_forced_legacy_import_updates_only_a_position_owned_by_the_same_user(self):
        import db

        with tempfile.TemporaryDirectory() as directory, patch.object(
            db, "DB_PATH", str(Path(directory) / "positions.db")
        ):
            db.init_db()
            owner = db.create_user("owner", "unused")["id"]
            other = db.create_user("other", "unused")["id"]
            entry = ("legacy", "BTCUSDT", "long-short", "binance", "variational", 0, 0,
                     1, 100, 100, "2026-12-01T12:00:00")
            original = db.create_position_from_migration(*entry, owner, 3, [])
            with self.assertRaisesRegex(ValueError, "different owner"):
                db.create_position_from_migration(*entry, other, 7, [], replace_existing=True)
            self.assertEqual(db.get_position_by_id("LEGACY")["cumulative_funding"], 3)
            db.create_position_from_migration(*entry, owner, 5, [], replace_existing=True)
            current = db.get_position_by_id("LEGACY")
            self.assertEqual(current["cumulative_funding"], 5)
            self.assertEqual(current["created_at"], original["created_at"])
