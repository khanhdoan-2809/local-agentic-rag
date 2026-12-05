"""Security for the API.

api_keys.py - parse API_KEYS and identify the client from the X-API-Key header
(rate limiting will live here later, e.g. rate_limit.py)
"""

from .api_keys import identify_client, parse_api_keys

__all__ = ["identify_client", "parse_api_keys"]