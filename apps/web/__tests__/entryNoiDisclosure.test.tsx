/**
 * Sam's round 7 (2026-12-17).
 *
 * FON-130 — the engine's sentences on the Entry NOI (management-fee basis, the
 * level the entry year ran at) and on a T-12 whose lines do not foot print
 * verbatim, and only beside the figure they describe.
 * FON-147 — the CAPEX formula strip runs price in, cap out, and divides; the
 * Entry NOI row note says "before FF&E reserve" once.
 * FON-140 — the MOIC grid's note is about its own two axes.
 */
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';
import type { EngineOutputsResponse } from '@/lib/api';
import EntryNoiDisclosure from '@/components/project/EntryNoiDisclosure';
import { SENSITIVITY_FOOTNOTE } from '@/components/project/ReturnsTab';
import { ENTRY_NOI_BASIS, ENTRY_NOI_BASIS_STAMP, entryCapFormulaLine, entryNoiDisclosureLines, entryNoiRowNote } from '@/lib/purchasePrice';
import { NOI_BEFORE_RESERVE_DEFINITION } from '@/lib/engines/noi';

const FEE = 'Management fee at the contractual 3.25% of revenue + $76,000 in lieu ($524,824); the T-12 fee was $638,924';
const LEVEL = "Occupancy and ADR hold today's index to the comp set";
const T12 = "The statement's own NOI is $13,310 above its revenue less the expense lines read from it";

const outputs = (expense: Record<string, unknown>) =>
  ({ deal_id: 'd', engines: { expense: { engine: 'expense', status: 'complete', outputs: expense } } }) as unknown as EngineOutputsResponse;

describe('FON-130 — the Entry NOI and T-12 NOI sentences', () => {
  it('prints both, each labelled with the figure it describes', () => {
    render(
      <EntryNoiDisclosure
        outputs={outputs({
          run_rate_noi_basis: ENTRY_NOI_BASIS_STAMP, run_rate_noi_at_entry: 2_465_238, t12_ebitda: 2_346_714,
          entry_noi_disclosures: [FEE, LEVEL], t12_noi_disclosure: T12,
        })}
      />,
    );
    expect(screen.getByTestId('entry-noi-disclosure').textContent).toBe(`Entry NOI. ${FEE}. ${LEVEL}.T-12 NOI. ${T12}.`);
  });

  it('prints nothing on a run from before the sentences existed', () => {
    const { container } = render(<EntryNoiDisclosure outputs={outputs({ run_rate_noi_at_entry: 2_465_238 })} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('says nothing about an entry NOI the engine did not stamp, or a T-12 NOI that is not stated', () => {
    expect(entryNoiDisclosureLines({ basisStamp: null, entryNoi: 1, entrySentences: [FEE], t12Sentence: T12, t12Noi: null })).toEqual([]);
    expect(entryNoiDisclosureLines({ basisStamp: ENTRY_NOI_BASIS_STAMP, entryNoi: 0, entrySentences: [FEE] })).toHaveLength(1);
  });
});

describe('FON-147 — the CAPEX Acquisition section', () => {
  const fmt = { currency: (v: number) => `$${Math.round(v).toLocaleString('en-US')}`, pct: (v: number) => `${(v * 100).toFixed(2)}%` };

  it('the strip runs NOI ÷ price → cap, never cap → price', () => {
    expect(entryCapFormulaLine(2_465_238, 36_400_000, 2_465_238 / 36_400_000, fmt)).toBe(
      'Entry NOI $2,465,238 ÷ Purchase Price $36,400,000 → Entry Cap 6.77%',
    );
  });

  it('prints nothing when a term is missing', () => {
    expect(entryCapFormulaLine(undefined, 36_400_000, 0.07, fmt)).toBeUndefined();
    expect(entryCapFormulaLine(2_465_238, 0, 0.07, fmt)).toBeUndefined();
    expect(entryCapFormulaLine(2_465_238, 36_400_000, undefined, fmt)).toBeUndefined();
  });

  it('the Entry NOI note says "before FF&E reserve" once', () => {
    const note = entryNoiRowNote({ entryBasis: 'held_index' }, NOI_BEFORE_RESERVE_DEFINITION) ?? '';
    expect(note).toBe(`After property tax and insurance · ${ENTRY_NOI_BASIS}`);
    expect(note.match(/before (the )?FF&E reserve/gi)).toHaveLength(1);
  });
});

it('FON-140 — the MOIC note names the axes of the MOIC grid, not leverage', () => {
  const note = SENSITIVITY_FOOTNOTE['Equity Multiple (MOIC)'];
  expect(note).toMatch(/exit cap/);
  expect(note).toMatch(/RevPAR growth/);
  expect(note).not.toMatch(/leverage/i);
});
