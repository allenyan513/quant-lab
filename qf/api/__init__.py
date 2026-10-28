"""The local web api (web design, issue #84): qf's results as JSON for the
pages in web/, served by `python -m qf web` on 127.0.0.1 only.

It turns what qf computes into JSON and calls qf's own functions when a page
asks for something to be done - no analysis is written here. Nothing else in
qf imports it."""

from qf.api.app import create_app

__all__ = ["create_app"]
