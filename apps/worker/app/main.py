import logging
import time

from app.config import settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(settings.app_name)


def main() -> None:
    logger.info("%s started", settings.app_name)
    while True:
        time.sleep(30)


if __name__ == "__main__":
    main()

