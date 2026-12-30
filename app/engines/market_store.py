"""QuantFlux keeps years of minute prices on disk; bravo does not. Answering "no data"
sends the engines down their own fallback, which reads Zerodha's candles instead."""


def read(*args, **kwargs):
    return None
