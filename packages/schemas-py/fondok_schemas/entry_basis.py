"""The entry NOI's basis stamp — one word, one leaf module (fix 2026-11-28).

The expense engine writes :data:`ENTRY_NOI_BASIS_STAMP` on
``ExpenseEngineOutput.run_rate_noi_basis`` beside ``run_rate_noi_at_entry``
whenever that figure was struck under the held-index rule (Year 1 at the
T-12's own occupancy and ADR, no closure, no displacement, before the FF&E
reserve). The export labels (``apps/worker/app/export/labels.py``) and the
live payload compare against the same word; the web's
``ENTRY_NOI_BASIS_STAMP`` (``apps/web/src/lib/purchasePrice.ts``) is the same
word. A run from before the stamp carries the figure WITHOUT it and is quoted
as an earlier run's — between 2026-11-24 and 2026-11-28 the same field held an
undisplaced-but-RAMPED Year 1, so presence proves nothing about the basis.

This module has no imports and is not re-exported from the package
``__init__``: the engine and the exports both read it without either
importing the other.
"""

ENTRY_NOI_BASIS_STAMP = "year1_t12_index"
