"""Background relayer — watches both chains and forwards events."""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

from .adapters.base import ChainAdapter
from .bridge import WineCertBridge


class CrossChainRelayer(WineCertBridge):
    """Long-running relayer with a polling loop.

    Adds ``start()`` / ``stop()`` to the :class:`WineCertBridge` API. The
    loop reads pending ``WineLocked`` / ``WineMirrored`` events from each
    chain and logs them; downstream components (or your own code) can
    react to entries in :attr:`CrossChainRelayer.events`.
    """

    def __init__(self, chainmaker: ChainAdapter, fabric: ChainAdapter,
                 committee, poll_interval: float = 2.0):
        super().__init__(chainmaker, fabric, committee)
        self.poll_interval = poll_interval
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.events: List[Dict[str, Any]] = []
        self._seen: set = set()

    # ----- daemon -----
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="cmfabric-relayer")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=self.poll_interval * 2)

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception as e:
                self.events.append({
                    "ts": int(time.time()), "kind": "POLL_ERR",
                    "error": str(e),
                })
            self._stop.wait(self.poll_interval)

    # ----- polling -----
    def poll_once(self) -> List[Dict[str, Any]]:
        """Pull recent cross-chain-relevant events from both chains."""
        out: List[Dict[str, Any]] = []
        for chain in (self.cm, self.fabric):
            try:
                events = self._recent_events(chain)
            except Exception:
                events = []
            for e in events:
                tx = e.get("tx_id", "")
                key = (chain.name, tx)
                if tx and key not in self._seen:
                    self._seen.add(key)
                    self.events.append(e)
                    out.append(e)
        return out

    @staticmethod
    def _recent_events(chain: ChainAdapter, limit: int = 10):
        """Return the most recent ``WineLocked`` / ``WineMirrored`` events.

        Falls back to a no-op if the adapter doesn't expose an event log.
        """
        if hasattr(chain, "get_recent_events"):
            try:
                return chain.get_recent_events(limit=limit)  # type: ignore[attr-defined]
            except Exception:
                return []
        return []
