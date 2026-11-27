"""Start an RQ worker that processes invoice jobs: ``python -m worker.main``."""

from __future__ import annotations

import logging

from rq import Worker

from core.settings import get_settings
from worker.queue import get_redis


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    Worker([settings.queue_name], connection=get_redis()).work(with_scheduler=True)


if __name__ == "__main__":
    main()
