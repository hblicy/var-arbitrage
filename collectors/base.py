"""Base abstractions for market data collectors."""
from __future__ import annotations

import asyncio
import inspect
import logging
from abc import ABC, abstractmethod
from typing import Dict, Iterable, List

from curl_cffi.requests.exceptions import RequestException

from config import ExchangeSettings
from models import MarketDatum


class MarketCollector(ABC):
    """Abstract base class for exchange market data collectors."""

    def __init__(self, settings: ExchangeSettings) -> None:
        self.settings = settings
        self.last_fetch_time: float = 0
        self.last_error: Optional[str] = None

    @abstractmethod
    async def fetch_markets(self, symbols: Iterable[str]) -> Dict[str, MarketDatum]:
        """Pull market data for the given symbols.

        Collector implementations should normalise symbol keys according to
        ``settings.symbol_overrides`` so the rest of the system can work with a
        unified representation.
        """

    async def _gather_with_semaphore(self, coros: List[asyncio.Future], limit: int = 5):
        """Run coroutines with a concurrency limit."""

        semaphore = asyncio.Semaphore(limit)

        async def _run(coro):
            async with semaphore:
                return await coro

        tasks = [asyncio.create_task(_run(coro)) for coro in coros]
        try:
            return await asyncio.gather(*tasks)
        except BaseException:
            # A retry must not overlap requests left running by the failed batch.
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        finally:
            # Wrappers cancelled while waiting for the semaphore never await these.
            for coro in coros:
                if inspect.iscoroutine(coro):
                    coro.close()

    async def _gather_valid_markets(self, fetch_market, rows):
        errors = []

        async def fetch(symbol, row, volume):
            try:
                return await fetch_market(symbol, row, volume)
            except (RequestException, TimeoutError, ValueError, KeyError, TypeError) as exc:
                logging.getLogger(type(self).__module__).warning(
                    "Skipping %s %s: %s", self.settings.name, symbol, exc)
                errors.append(exc)
                return None

        results = await self._gather_with_semaphore([fetch(*row) for row in rows])
        markets = [market for market in results if market is not None]
        if not markets and errors:
            raise errors[0]
        return markets
