"""Logging setup shared by all modules."""
import logging


def setup_logging(level="INFO"):
    logging.basicConfig(
        level=getattr(logging, str(level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        force=True,
    )


def get_logger(name):
    return logging.getLogger(f"network.{name}")
