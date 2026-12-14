"""Non-blocking batched Loki HTTP push handler (ADR-004, no docker.sock)."""

from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Any

import httpx


class LokiPushHandler(logging.Handler):
    """Pushes formatted JSON log lines to Grafana Alloy / Loki in a background thread.

    - Never blocks application request handling.
    - Flushes every `flush_interval_seconds` (default 1.0s) or when `batch_size` is reached.
    - Drops records and increments `dropped_count` when the queue is full or the collector is down.
    - Uses ONLY low-cardinality stream labels: `service` and `level`.
    """

    def __init__(
        self,
        push_url: str,
        service_name: str,
        *,
        batch_size: int = 50,
        flush_interval_seconds: float = 1.0,
        max_queue_size: int = 2000,
    ) -> None:
        super().__init__()
        self.push_url = push_url
        self.service_name = service_name
        self.batch_size = batch_size
        self.flush_interval_seconds = flush_interval_seconds
        self._queue: queue.Queue[tuple[str, str, str]] = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self.dropped_count = 0
        self.sent_count = 0
        self._worker = threading.Thread(
            target=self._run_loop,
            name=f"loki-push-{service_name}",
            daemon=True,
        )
        self._worker.start()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
            ts_ns = str(int(time.time() * 1_000_000_000))
            level = record.levelname.lower()
            self._queue.put_nowait((level, ts_ns, line))
        except queue.Full:
            self.dropped_count += 1
        except Exception:
            self.dropped_count += 1

    def _run_loop(self) -> None:
        client = httpx.Client(timeout=2.0, trust_env=False)
        try:
            while not self._stop_event.is_set():
                batch: list[tuple[str, str, str]] = []
                deadline = time.monotonic() + self.flush_interval_seconds
                while len(batch) < self.batch_size:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        item = self._queue.get(timeout=remaining)
                        batch.append(item)
                    except queue.Empty:
                        break
                if batch:
                    self._flush(client, batch)
        finally:
            client.close()

    def _flush(self, client: httpx.Client, batch: list[tuple[str, str, str]]) -> None:
        by_level: dict[str, list[list[str]]] = {}
        for level, ts_ns, line in batch:
            by_level.setdefault(level, []).append([ts_ns, line])
        streams: list[dict[str, Any]] = [
            {
                "stream": {"service": self.service_name, "level": level},
                "values": values,
            }
            for level, values in by_level.items()
        ]
        try:
            resp = client.post(self.push_url, json={"streams": streams})
            if resp.status_code < 300:
                self.sent_count += len(batch)
            else:
                self.dropped_count += len(batch)
        except Exception:
            self.dropped_count += len(batch)

    def close(self) -> None:
        self._stop_event.set()
        super().close()
