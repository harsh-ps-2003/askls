"""Where a model answers: the server IPPON_URL names, else ippon's shared one for the model, started when none runs.

A server askls starts never downloads (as one an agent starts): a model not on this Mac yet is a NotReady error that
names `askls setup`, so a download of gigabytes stays the person's call."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys

from ippon import DecisionError, UnsupportedModel, daemon

START_TIMEOUT_S = 180


class NotReady(Exception):
    """The model isn't downloaded on this Mac yet, or its server didn't start."""


class Servers:
    def __init__(self) -> None:
        self.fixed = os.environ.get("IPPON_URL")
        self.urls: dict[str, str] = {}
        self.lock = asyncio.Lock()

    async def url(self, model: str) -> str:
        if self.fixed:
            return self.fixed.rstrip("/")
        if model in self.urls:
            return self.urls[model]
        async with self.lock:  # one start per model, however many requests are waiting for it
            if model not in self.urls:
                self.urls[model] = await asyncio.to_thread(start, model)
        return self.urls[model]

    def forget(self, model: str) -> None:
        """After a request failed to connect: the server stopped, so the next request finds or starts one again."""
        self.urls.pop(model, None)


def start(model: str) -> str:
    try:
        server, _ = daemon.ensure(daemon.Wanted((model,), offline=True), None, START_TIMEOUT_S)
    except UnsupportedModel as error:
        raise NotReady(f"{model} isn't downloaded yet: run `askls setup` once (it says the size first)") from error
    except DecisionError as error:  # it didn't start: its log says why
        raise NotReady(f"ippon couldn't start {model}: {error}") from error
    return server.url


def setup(models: list[str]) -> int:
    """`askls setup`: download each model with ippon's own `pull`, which says what it takes and shows progress."""
    for model in dict.fromkeys(models):
        done = subprocess.run([sys.executable, "-m", "ippon", "pull", model])
        if done.returncode:
            return done.returncode
    return 0
