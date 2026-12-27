import http.client
import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any, Callable


CONNECT_READ_TIMEOUT_SECONDS = 2
MAX_ATTEMPTS = 2
RETRY_DELAY_SECONDS = 0.1

logger = logging.getLogger("twiggy.external_api")


def post_json(
    request: urllib.request.Request,
    *,
    operation: str,
    open_url: Callable[..., Any],
) -> Any:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with open_url(
                request,
                timeout=CONNECT_READ_TIMEOUT_SECONDS,
            ) as response:
                return json.loads(response.read().decode("utf-8"))
        except (
            http.client.HTTPException,
            OSError,
            TimeoutError,
            urllib.error.URLError,
        ) as exc:
            if attempt == MAX_ATTEMPTS:
                logger.error(
                    "%s failed after %d attempts; using deterministic fallback: %s",
                    operation,
                    attempt,
                    exc,
                )
                raise
            logger.warning(
                "%s failed on attempt %d/%d; retrying in %.1f seconds: %s",
                operation,
                attempt,
                MAX_ATTEMPTS,
                RETRY_DELAY_SECONDS,
                exc,
            )
            time.sleep(RETRY_DELAY_SECONDS)
