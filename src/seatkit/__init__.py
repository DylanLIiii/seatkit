"""seatkit — coordination core for a project run by several agent seats.

The pieces:
  * `config`   — `.seatkit/seatkit.toml`, the only place absolute paths live
  * `store`    — the external store's layout
  * `ledger`   — append-only entries, a size budget, archiving, Markdown views
  * `registry` — which seats exist and what state they are in
  * `decisions`— the decision record and the queue of questions awaiting an owner
  * `hosts`    — adapters that declare what a host can actually do
  * `presets`  — the research and engineering setup presets
"""

from .config import Config, ConfigError, load, validate

__version__ = "0.1.0"

__all__ = ["Config", "ConfigError", "load", "validate", "__version__"]
