/**
 * Review pass 3 (F22) — the web side of the closed / no-price case.
 *
 * A hotel closed at purchase, with an engine-stamped entry NOI equal to the
 * projected Year 1 and no purchase price: `closedAtEntry()` says the cap is
 * on the normalized (run-rate) basis because the hotel is closed — not
 * because the entry NOI differs from Year 1 — and prints "n/a, no purchase
 * price" for the cap. The worker reaches the same DealMetrics by reading the
 * payload's `closed_at_entry` stamp (`memo_narrative.extract_metrics`;
 * worker test `test_closed_no_price_hotel_prints_the_run_rate_basis_from_the_stamp`),
 * and the narrative both sides print from those metrics is pinned by the
 * `closed_no_price_entry_noi_equals_year1_run_rate_note` parity case.
 */
import { describe, expect, it } from 'vitest';
import { ENTRY_NOI_BASIS_STAMP, NO_PRICE_NA, closedAtEntry } from '@/lib/purchasePrice';

describe('closedAtEntry — closed hotel, stamped entry NOI equal to Year 1, no price', () => {
  it('is normalized because the hotel is closed, and n/a for the missing price', () => {
    const at = closedAtEntry(6, 2_000_000, null, null, null, 2_000_000, ENTRY_NOI_BASIS_STAMP);
    expect(at.closed).toBe(true);
    expect(at.entryBasis).toBe('held_index');
    expect(at.normalized).toBe(true);
    expect(at.na).toBe('n/a, no purchase price');
    expect(at.cap).toBeUndefined();
  });

  it('an open hotel with the same figures is not normalized and prints the same no-price n/a as the exports (review pass 18)', () => {
    const at = closedAtEntry(0, 2_000_000, null, null, null, 2_000_000, ENTRY_NOI_BASIS_STAMP);
    expect(at.closed).toBe(false);
    expect(at.entryBasis).toBe('held_index');
    expect(at.normalized).toBe(false);
    expect(at.noPrice).toBe(true);
    expect(at.na).toBe(NO_PRICE_NA);
  });
});
