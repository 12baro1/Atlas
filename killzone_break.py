"""Validity of a confirmed 5m structural break at candle close."""


def break_lost(direction, close, level):
    if level is None:
        return False
    return close <= level if direction == "LONG" else close >= level
