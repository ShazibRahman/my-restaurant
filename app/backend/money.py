def format_money(cents: int, symbol: str = "") -> str:
    return f"{symbol}{cents // 100}.{cents % 100:02d}"
