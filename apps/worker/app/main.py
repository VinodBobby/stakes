import logging
import sys
import time

from app.config import settings
from app.health import check_worker_readiness

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(settings.app_name)


def main() -> None:
    if "--healthcheck" in sys.argv:
        is_ready, failures = check_worker_readiness()
        if failures:
            logger.error("worker healthcheck failed: %s", ",".join(failures))
        raise SystemExit(0 if is_ready else 1)

    logger.info("%s started", settings.app_name)
    while True:
        time.sleep(30)


if __name__ == "__main__":
    main()
