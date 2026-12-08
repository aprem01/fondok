/**
 * Review 11 (nit D) — the trailing-twelve basis wording has ONE source: the
 * worker's `TRAILING_12_BASIS_LABEL` (`apps/worker/app/api/market.py`), sent to
 * the web as `trailing_12_basis_label`. The web keeps a copy only as the
 * fallback for an older worker; this test reads the Python dict and fails the
 * suite if the copy drifts — as the ontology tests do for the generated
 * registry.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { TRAILING_12_BASIS_LABEL } from '@/components/project/OverviewTab';

const MARKET_PY = resolve(__dirname, '..', '..', 'worker', 'app', 'api', 'market.py');

function pythonDict(name: string): Record<string, string> {
  const src = readFileSync(MARKET_PY, 'utf8');
  const block = new RegExp(`${name}: dict\\[str, str\\] = \\{([\\s\\S]*?)\\n\\}`).exec(src);
  if (!block) throw new Error(`${name} dict not found in ${MARKET_PY}`);
  const out: Record<string, string> = {};
  const entry = /"([a-z_]+)":\s*"((?:[^"\\]|\\.)*)"/g;
  let m: RegExpExecArray | null;
  while ((m = entry.exec(block[1])) !== null) out[m[1]] = m[2].replace(/\\(.)/g, '$1');
  return out;
}

function pythonBasisLabels(): Record<string, string> {
  return pythonDict('TRAILING_12_BASIS_LABEL');
}

describe('Trailing-12 basis label — the web fallback mirrors the worker dict', () => {
  it('has the same keys and the same wording as apps/worker/app/api/market.py', () => {
    const py = pythonBasisLabels();
    expect(Object.keys(py).sort()).toEqual(['monthly_average', 'str_ttm']);
    expect(py).toEqual(TRAILING_12_BASIS_LABEL);
  });

  it('the deck short form (review 13 B) keys match, fit one 3.0in line, and never claim a "N-month" window (review-14 important B)', () => {
    const long = pythonBasisLabels();
    const deck = pythonDict('TRAILING_12_BASIS_DECK_LABEL');
    expect(Object.keys(deck).sort()).toEqual(Object.keys(long).sort());
    for (const [key, short] of Object.entries(deck)) {
      expect(short.length).toBeLessThanOrEqual(34); // presentation.KPI_VALUE_MAX_CHARS
      expect(short).not.toMatch(/\d+-month/i);
      expect(long[key]).not.toMatch(/\d+-month/i);
      expect(short).not.toBe(long[key]);
    }
    // Review 15 (nit B): the short form keeps the "complete rows" qualifier.
    expect(deck.monthly_average).toBe('mean of 12 complete STR rows');
    expect(deck.monthly_average).toMatch(/complete|both/);
  });
});
