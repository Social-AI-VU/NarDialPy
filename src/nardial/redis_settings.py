import os
from typing import Any, Dict


def redis_settings() -> Dict[str, Any]:
    """Return the host, port and password of the Redis server.

    They come from the environment variables ``DB_IP``, ``DB_PORT`` and ``DB_PASS``, which SIC uses for its
    own Redis connection too. The defaults are those of SIC and ``conf/redis/redis.conf``.
    """
    return {
        "host": os.getenv("DB_IP", "127.0.0.1"),
        "port": int(os.getenv("DB_PORT", "6379")),
        "password": os.getenv("DB_PASS", "changemeplease"),
    }
