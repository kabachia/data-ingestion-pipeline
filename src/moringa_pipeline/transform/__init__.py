"""Transform: clean raw rows into staging, and quarantine the rows that fail a rule.

* ``normalise``: pure functions for one value (email, phone, date, money, ...).
* ``mappings``: business mappings from conf/mappings.yaml (program, channel, campaign).
* ``fx``: exchange rates from conf/fx_rates.csv.
* ``sources``: one cleaning function per source, DataFrame in, (clean, rejects) out.
* ``runner``: reads raw batches, writes staging and ops.rejects, records row counts.
"""

from moringa_pipeline.transform.runner import transform

__all__ = ["transform"]
