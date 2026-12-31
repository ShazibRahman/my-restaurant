"""Shared validation for fixed-window rule inputs."""


def prepare_fixed_window_rules(rules):
    prepared = []
    seen = set()
    for logical_key, limit, window_seconds in rules:
        if logical_key in seen:
            raise ValueError(f"Duplicate rate-limit bucket: {logical_key}")
        seen.add(logical_key)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("Rate-limit limit must be a positive integer")
        if isinstance(window_seconds, bool) or not isinstance(window_seconds, int) or window_seconds < 1:
            raise ValueError("Rate-limit window must be a positive integer")
        prepared.append((logical_key, limit, window_seconds))
    return prepared
