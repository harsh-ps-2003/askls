"""Where Kettei Core answers: the server IPPON_URL names, else ippon's shared one, started when none runs.

The first time, the model is downloaded with ippon's own `pull` (10 GB, once), which refuses a model that doesn't fit
this Mac's memory. The person is told when the download starts and when it ends."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from collections.abc import Callable

from ippon import DecisionError, UnsupportedModel, daemon

START_TIMEOUT_S = 180


class NotReady(Exception):
    """The model couldn't be downloaded, or its server didn't start."""


class NotDownloaded(Exception):
    pass


class Servers:
    def __init__(self, say: Callable[[str], None], shown: bool) -> None:
        """`say` tells the person what is happening; `shown`: the download's progress goes to stderr (a terminal)."""
        self.fixed = os.environ.get("IPPON_URL")
        self.say, self.shown = say, shown
        self.urls: dict[str, str] = {}
        self.lock = asyncio.Lock()

    async def url(self, model: str) -> str:
        if self.fixed:
            return self.fixed.rstrip("/")
        async with self.lock:  # one start (and one download) however many requests are waiting
            if model not in self.urls:
                try:
                    self.urls[model] = await asyncio.to_thread(start, model)
                except NotDownloaded:
                    self.say(f"downloading {model} (10 GB, only this once); flags start when it's done")
                    await asyncio.to_thread(download, model, self.shown)
                    self.say(f"{model} is downloaded")
                    self.urls[model] = await asyncio.to_thread(start, model)
        return self.urls[model]

    def forget(self, model: str) -> None:
        """After a request failed to connect: the server stopped, so the next request finds or starts one again."""
        self.urls.pop(model, None)


def start(model: str) -> str:
    try:
        server, _ = daemon.ensure(daemon.Wanted((model,), offline=True), None, START_TIMEOUT_S)
    except UnsupportedModel as error:
        raise NotDownloaded from error
    except DecisionError as error:  # it didn't start: its log says why
        raise NotReady(f"ippon couldn't start {model}: {error}") from error
    return server.url


def download(model: str, shown: bool) -> None:
    """ippon's `pull`. Its output never goes to stdout, which is the editor's channel to askls."""
    done = subprocess.run(
        [sys.executable, "-m", "ippon", "pull", model],
        stdout=sys.stderr if shown else subprocess.DEVNULL,
        stderr=None if shown else subprocess.PIPE,
        text=True,
    )
    if done.returncode:
        why = (done.stderr or "").strip().splitlines()[-1:] or ["see the output above"]
        raise NotReady(f"couldn't download {model}: {why[0]}")
