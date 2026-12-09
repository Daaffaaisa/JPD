__all__ = ["JPDApp", "main"]


def __getattr__(name: str):
    if name in ("JPDApp", "main"):
        from . import app

        return getattr(app, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
