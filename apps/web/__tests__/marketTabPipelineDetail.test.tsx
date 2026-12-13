/**
 * Market → Supply Pipeline: the worker's detail reaches the screen (Sam QA
 * round 5, third review, important B — deal b67bfdee / run a9ff1b5d).
 *
 * The live shape names a source document (Under construction 1,326
 * `reported`) and carries NO reason, while Planned is listed-but-unsummable
 * (five projects without key counts; the report states 0). The worker says
 * so in `detail` — "Planned projects are listed without key counts (the
 * report states 0 rooms for the stage) — no room total can be summed for
 * them." — but the footer printed only the share note + Source, and the
 * Planned row was a bare "—" with nothing to open. Locked here: the detail
 * joins the footer whenever it is sent, beside the Source line; the
 * pipeline-filter note, which has its own line under the table, is not
 * repeated in it; the old footers are unchanged when there is no detail.
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, act, within } from '@testing-library/react';
import React from 'react';
import { SupplyPipeline, supplyGrowthTile, splitDetailSentences, stripPipelineFilterNote, pickSupplyDetail, pickKeyedSupplyDetail, supplySentenceKey, mergeKeyedFragments, isWorkerSentenceOpener, insideQuotes, SENTENCE_ABBREVIATIONS, mergePipelineHotels, pipelineBucketLabel, pipelineStatusTooltip } from '@/components/project/MarketTab';
import { REASONS } from '@/lib/ontology/reasons.generated';
import type { MarketSupplyGrowthBlock } from '@/lib/api';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

/** Hover a Refused trigger and let the Tooltip's show-delay elapse. */
function hover(el: HTMLElement) {
  fireEvent.mouseEnter(el);
  act(() => {
    vi.advanceTimersByTime(400);
  });
}

const DOC = 'Miami Beach-Hospitality-Submarket-2025-12-10';
const PLANNED_DETAIL =
  'Planned projects are listed without key counts (the report states 0 rooms for the stage) — no room total can be summed for them.';

const hotel = (n: number, keys: number | null, bucket: 'under_construction' | 'planned') => ({
  name: `Project ${n}`, keys, status: bucket, bucket, market: 'Miami, FL', submarket: 'Miami Beach',
  expected_open: null, doc_name: DOC, doc_id: 'doc-a', page: 15,
});

/** The live shape after the reader fixes: UC reported, Planned unsummable, no reason. */
const LIVE: MarketSupplyGrowthBlock = {
  existing_rooms: 23_100,
  existing_period_label: null,
  under_construction_rooms: 1326,
  final_planning_rooms: 1300,
  planned_rooms: null,
  under_construction_pct: 5.7,
  final_planning_pct: 5.6,
  under_construction_pct_basis: 'reported',
  final_planning_pct_basis: 'reported',
  under_construction_rooms_basis: 'reported',
  final_planning_rooms_basis: 'reported',
  planned_rooms_basis: null,
  reported_supply_change_pct: null,
  reported_supply_change_period: null,
  forecast_supply_change_pct: null,
  forecast_supply_change_period: null,
  inputs: [
    { field_name: 'ttm_performance.subject.rooms_under_construction', value: 1326, doc_name: DOC, doc_id: 'doc-a', page: 4 },
    { field_name: 'property_overview.planned_rooms', value: 0, doc_name: DOC, doc_id: 'doc-a', page: 3 },
  ],
  pipeline_hotels: [hotel(1, 147, 'under_construction'), hotel(5, null, 'planned'), hotel(6, null, 'planned')],
  pipeline_filter: null,
  reason: null,
  detail: PLANNED_DETAIL,
};

describe('SupplyPipeline — the worker detail is on the screen (review-3 important B)', () => {
  it('a sourced card with no reason still prints the unsummable-stage detail in its footer, beside the Source line', () => {
    render(<SupplyPipeline compKeyCount={344} supply={LIVE} />);
    const footer = screen.getByTestId('pipeline-footer');
    expect(footer).toHaveTextContent(PLANNED_DETAIL);
    expect(footer).toHaveTextContent(`Source: ${DOC}.`);
    expect(footer).toHaveTextContent(/^Shares are the report’s own "% of inventory" figures/);
  });

  it('the pipeline-filter note is not repeated in the footer — it has its own line under the table', () => {
    const note = '3 of 40 export rows are in Miami Beach; the rest were not counted.';
    render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{
          ...LIVE,
          detail: `${PLANNED_DETAIL} ${note}`,
          pipeline_filter: { terms: ['Miami Beach'], matched: 3, total: 40, doc_name: 'Pipeline.xlsx', note },
        }}
      />,
    );
    const footer = screen.getByTestId('pipeline-footer');
    expect(footer).toHaveTextContent(PLANNED_DETAIL);
    expect(footer).not.toHaveTextContent('3 of 40 export rows');
    expect(screen.getByTestId('pipeline-filter')).toHaveTextContent('3 of 40 export rows are in Miami Beach');
  });

  it('a listed-but-unsummable under-construction stage carries `listed_without_counts`, whose tooltip never says "none of their extracted fields" (review-4 important C)', () => {
    vi.useFakeTimers();
    const detail =
      'Under-construction projects are listed without key counts (the report states 0 rooms for the stage) — no room total can be summed for them.';
    const { container } = render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{
          ...LIVE,
          under_construction_rooms: null,
          under_construction_pct: null,
          under_construction_pct_basis: null,
          under_construction_rooms_basis: null,
          planned_rooms: 1137,
          planned_rooms_basis: 'summed',
          pipeline_hotels: [hotel(1, null, 'under_construction'), hotel(2, null, 'under_construction')],
          reason: 'listed_without_counts',
          under_construction_reason: 'listed_without_counts',
          detail,
        }}
      />,
    );
    expect(REASONS.listed_without_counts.label).toBe('Listed without counts');
    expect(REASONS.listed_without_counts.explanation).not.toContain('none of their extracted fields');
    const trigger = container.querySelector('[data-refused="listed_without_counts"]') as HTMLElement;
    expect(trigger).toBeTruthy();
    hover(trigger);
    const tip = screen.getByRole('tooltip');
    expect(tip).toHaveTextContent('Listed without counts');
    expect(tip).toHaveTextContent(REASONS.listed_without_counts.explanation);
    expect(tip).toHaveTextContent(detail);
    expect(tip).not.toHaveTextContent('none of their extracted fields');
    expect(tip).not.toHaveTextContent('No matching field');
  });

  it('the Supply Growth tile sub-line for listed_without_counts never says "awaiting" (review-5 important B)', () => {
    const detail =
      'Under-construction projects are listed without key counts (the report states 0 rooms for the stage) — no room total can be summed for them.';
    const tile = supplyGrowthTile({ ...LIVE, under_construction_pct: null, under_construction_rooms: null, reason: 'listed_without_counts', detail });
    expect(tile.sub).toBe('listed in the report without key counts (listed_without_counts)');
    expect(tile.sub).not.toMatch(/awaiting/i);
    // The other codes keep their sub-lines.
    expect(supplyGrowthTile({ ...LIVE, under_construction_pct: null, reason: 'no_source', detail: null }).sub).toBe('not in the uploaded reports (no_source)');
    expect(supplyGrowthTile({ ...LIVE, under_construction_pct: null, reason: 'no_document', detail: null }).sub).toBe('awaiting CoStar submarket report (no_document)');
  });

  it('each dashed row carries its OWN reason — only Under construction says listed_without_counts (review-5 important C)', () => {
    const detail =
      'Under-construction projects are listed without key counts (the report states 0 rooms for the stage) — no room total can be summed for them.';
    const { container } = render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{
          ...LIVE,
          under_construction_rooms: null,
          under_construction_pct: null,
          under_construction_pct_basis: null,
          under_construction_rooms_basis: null,
          planned_rooms: null,
          planned_rooms_basis: null,
          pipeline_hotels: [hotel(1, null, 'under_construction'), hotel(2, null, 'under_construction')],
          reason: 'listed_without_counts',
          detail,
          existing_reason: null,
          under_construction_reason: 'listed_without_counts',
          final_planning_reason: null,
          planned_reason: 'no_source',
          supply_change_reason: 'no_source',
        }}
      />,
    );
    // The summary rows sit above the hotel table, whose status cells repeat the stage names.
    const rowOf = (label: string) =>
      within(container)
        .getAllByText(label)
        .map((e) => e.parentElement as HTMLElement)
        .find((p) => !p.closest('[data-testid="pipeline-hotels"]')) as HTMLElement;
    expect(rowOf('Under construction').querySelector('[data-refused]')?.getAttribute('data-refused')).toBe('listed_without_counts');
    expect(rowOf('Planned').querySelector('[data-refused]')?.getAttribute('data-refused')).toBe('no_source');
    expect(rowOf('Submarket supply growth').querySelector('[data-refused]')?.getAttribute('data-refused')).toBe('no_source');
    expect(rowOf('Submarket inventory')).toHaveTextContent('23,100 rooms');
    expect(rowOf('Final planning')).toHaveTextContent('1,300 rooms (5.6%)');
    expect(container.querySelectorAll('[data-refused="listed_without_counts"]')).toHaveLength(1);
  });

  it('an older worker (no per-row codes) keeps the tile reason on every dashed row — unless it is the stage-specific one', () => {
    const base = {
      ...LIVE,
      under_construction_rooms: null,
      under_construction_pct: null,
      under_construction_pct_basis: null,
      under_construction_rooms_basis: null,
      planned_rooms: null,
      planned_rooms_basis: null,
      detail: 'under-construction rooms not in the uploaded reports.',
    };
    const { container, unmount } = render(<SupplyPipeline compKeyCount={344} supply={{ ...base, reason: 'no_source' }} />);
    expect(container.querySelectorAll('[data-refused="no_source"]').length).toBeGreaterThanOrEqual(3);
    unmount();
    const second = render(<SupplyPipeline compKeyCount={344} supply={{ ...base, reason: 'listed_without_counts' }} />);
    expect(second.container.querySelectorAll('[data-refused]')).toHaveLength(0);
  });

  it('a per-row code this build does not know falls back to the tile reason and still carries the detail — never a mute dash (review-8 nit D)', () => {
    const uc = 'under-construction rooms not in the uploaded reports.';
    const base: MarketSupplyGrowthBlock = {
      ...LIVE,
      under_construction_rooms: null,
      under_construction_pct: null,
      under_construction_pct_basis: null,
      under_construction_rooms_basis: null,
      pipeline_hotels: [],
      detail: uc,
      reason: 'no_source',
      existing_reason: null,
      under_construction_reason: 'brand_new_code_from_a_newer_worker',
      final_planning_reason: null,
      planned_reason: null,
      supply_change_reason: null,
    };
    vi.useFakeTimers();
    const { container } = render(<SupplyPipeline compKeyCount={344} supply={base} />);
    const rowEl = within(container).getByText('Under construction').parentElement as HTMLElement;
    const trigger = rowEl.querySelector('[data-refused]') as HTMLElement | null;
    expect(trigger?.getAttribute('data-refused')).toBe('no_source');
    hover(trigger!);
    const tip = screen.getByRole('tooltip').textContent ?? '';
    expect(tip).toContain(REASONS.no_source.label);
    expect(tip).toContain(uc);
    cleanup();
    vi.useRealTimers();
    // Review 9 (nit D): under a `listed_without_counts` tile the fallback is the generic `no_source` — the
    // stage-specific code is still never read onto the row (review-5 C), and the worker's sentence still reaches the user.
    vi.useFakeTimers();
    const second = render(<SupplyPipeline compKeyCount={344} supply={{ ...base, reason: 'listed_without_counts' }} />);
    const secondRow = within(second.container).getByText('Under construction').parentElement as HTMLElement;
    const secondTrigger = secondRow.querySelector('[data-refused]') as HTMLElement | null;
    expect(secondTrigger?.getAttribute('data-refused')).toBe('no_source');
    expect(second.container.querySelectorAll('[data-refused="listed_without_counts"]')).toHaveLength(0);
    hover(secondTrigger!);
    expect(screen.getByRole('tooltip').textContent).toContain(uc);
    cleanup();
    vi.useRealTimers();
    // An explicit null / '' from the worker is "no reason for this row": no tooltip.
    const third = render(<SupplyPipeline compKeyCount={344} supply={{ ...base, under_construction_reason: '' }} />);
    expect(third.container.querySelectorAll('[data-refused]')).toHaveLength(0);
  });

  it('the Supply Growth tile prints the final-planning share unsigned — "final planning 2.5%" (review-6 important A)', () => {
    const tile = supplyGrowthTile({ ...LIVE, final_planning_pct: 2.5 });
    expect(tile.sub).toContain('final planning 2.5%');
    expect(tile.sub).not.toContain('+2.5%');
  });

  it('the live shape: the Planned dash (listed_without_counts) carries the worker sentence that names it even though the tile reason is null (review-6 nit B)', () => {
    vi.useFakeTimers();
    const { container } = render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{
          ...LIVE,
          reason: null,
          planned_rooms: null,
          planned_rooms_basis: null,
          planned_reason: 'listed_without_counts',
          detail: PLANNED_DETAIL,
        }}
      />,
    );
    const planned = within(container).getByText('Planned', { selector: 'span:not([data-testid])' }).parentElement as HTMLElement;
    const trigger = planned.querySelector('[data-refused="listed_without_counts"]') as HTMLElement;
    expect(trigger).toBeTruthy();
    hover(trigger);
    expect(screen.getByRole('tooltip')).toHaveTextContent(PLANNED_DETAIL);
  });

  it('a no_source tile detail about under-construction rooms is attached to that row only; inventory / Planned / supply growth get the ontology text alone (review-6 pre-existing D)', () => {
    const detail = 'under-construction rooms not in the uploaded reports.';
    const shape: MarketSupplyGrowthBlock = {
      ...LIVE,
      existing_rooms: null,
      under_construction_rooms: null,
      under_construction_pct: null,
      under_construction_pct_basis: null,
      under_construction_rooms_basis: null,
      planned_rooms: null,
      planned_rooms_basis: null,
      pipeline_hotels: [],
      reason: 'no_source',
      detail,
      existing_reason: 'no_source',
      under_construction_reason: 'no_source',
      final_planning_reason: null,
      planned_reason: 'no_source',
      supply_change_reason: 'no_source',
    };
    const tooltipFor = (label: string): string => {
      vi.useFakeTimers();
      const { container, unmount } = render(<SupplyPipeline compKeyCount={344} supply={shape} />);
      const rowEl = within(container).getByText(label).parentElement as HTMLElement;
      hover(rowEl.querySelector('[data-refused="no_source"]') as HTMLElement);
      const text = screen.getByRole('tooltip').textContent ?? '';
      unmount();
      cleanup();
      vi.useRealTimers();
      return text;
    };
    expect(tooltipFor('Under construction')).toContain(detail);
    for (const label of ['Submarket inventory', 'Planned', 'Submarket supply growth']) {
      const text = tooltipFor(label);
      expect(text).toContain(REASONS.no_source.label);
      expect(text).not.toContain('under-construction rooms');
    }
  });

  it('with one sentence per stage, each stage dash carries only its own (review-6 nit B)', () => {
    const uc = 'Under-construction projects are listed without key counts (the report states 0 rooms for the stage) — no room total can be summed for them.';
    const shape: MarketSupplyGrowthBlock = {
      ...LIVE,
      under_construction_rooms: null,
      under_construction_pct: null,
      under_construction_pct_basis: null,
      under_construction_rooms_basis: null,
      planned_rooms: null,
      planned_rooms_basis: null,
      pipeline_hotels: [],
      reason: 'listed_without_counts',
      detail: `${uc} ${PLANNED_DETAIL}`,
      under_construction_reason: 'listed_without_counts',
      planned_reason: 'listed_without_counts',
      existing_reason: null,
      final_planning_reason: null,
      supply_change_reason: 'no_source',
    };
    const tooltipFor = (label: string): string => {
      vi.useFakeTimers();
      const { container, unmount } = render(<SupplyPipeline compKeyCount={344} supply={shape} />);
      const rowEl = within(container).getByText(label).parentElement as HTMLElement;
      hover(rowEl.querySelector('[data-refused]') as HTMLElement);
      const text = screen.getByRole('tooltip').textContent ?? '';
      unmount();
      cleanup();
      vi.useRealTimers();
      return text;
    };
    const ucText = tooltipFor('Under construction');
    expect(ucText).toContain('Under-construction projects are listed');
    expect(ucText).not.toContain('Planned projects');
    const plannedText = tooltipFor('Planned');
    expect(plannedText).toContain('Planned projects are listed');
    expect(plannedText).not.toContain('Under-construction projects');
  });

  it('the pipeline-filter note (document names, market terms) is removed before the detail is split, and a period inside "St. Louis" is not a sentence end (review-7 nit D)', () => {
    const uc = 'under-construction rooms not in the uploaded reports.';
    const note =
      'no pipeline rows for St. Louis in St. Louis Pipeline Export.xlsx. The 2 projects listed are from Under Construction Export.xlsx, not from St. Louis Pipeline Export.xlsx.';
    const shape: MarketSupplyGrowthBlock = {
      ...LIVE,
      under_construction_rooms: null,
      under_construction_pct: null,
      under_construction_pct_basis: null,
      under_construction_rooms_basis: null,
      planned_rooms: null,
      planned_rooms_basis: null,
      pipeline_hotels: [hotel(5, null, 'planned'), hotel(6, null, 'planned')],
      pipeline_filter: { terms: ['St. Louis'], matched: 0, total: 7, doc_name: 'St. Louis Pipeline Export.xlsx', note },
      reason: 'no_source',
      detail: `${PLANNED_DETAIL} ${uc} ${note}`,
      existing_reason: null,
      under_construction_reason: 'no_source',
      final_planning_reason: null,
      planned_reason: 'listed_without_counts',
      supply_change_reason: 'no_source',
    };
    const tooltipFor = (label: string): string => {
      vi.useFakeTimers();
      const { container, unmount } = render(<SupplyPipeline compKeyCount={344} supply={shape} />);
      const rowEl = within(container)
        .getAllByText(label)
        .find((el) => !el.closest('[data-testid="pipeline-hotels"]'))!.parentElement as HTMLElement;
      hover(rowEl.querySelector('[data-refused]') as HTMLElement);
      const text = screen.getByRole('tooltip').textContent ?? '';
      unmount();
      cleanup();
      vi.useRealTimers();
      return text;
    };
    const planned = tooltipFor('Planned');
    expect(planned).toContain(PLANNED_DETAIL);
    expect(planned).not.toContain('St. Louis');
    expect(planned).not.toContain('Export.xlsx');
    const ucText = tooltipFor('Under construction');
    expect(ucText).toContain(uc);
    expect(ucText).not.toContain('Under Construction Export');
    expect(ucText).not.toContain('St. Louis');
    // The note itself is on its own line, once, and not in the footer.
    render(<SupplyPipeline compKeyCount={344} supply={shape} />);
    expect(screen.getByTestId('pipeline-filter')).toHaveTextContent('St. Louis Pipeline Export.xlsx');
    expect(screen.getByTestId('pipeline-footer')).not.toHaveTextContent('Export.xlsx');
    expect(screen.getByTestId('pipeline-footer')).toHaveTextContent(PLANNED_DETAIL);
  });

  it('splitDetailSentences / stripPipelineFilterNote: ". " is a boundary, an abbreviation\'s period and " — " are not (review-7 nit D)', () => {
    expect(splitDetailSentences(`St. Louis stock is listed in the report. ${PLANNED_DETAIL}`)).toEqual([
      'St. Louis stock is listed in the report.',
      PLANNED_DETAIL,
    ]);
    expect(splitDetailSentences('Ft. Lauderdale rows were not counted. existing submarket inventory not in the uploaded reports.')).toEqual([
      'Ft. Lauderdale rows were not counted.',
      'existing submarket inventory not in the uploaded reports.',
    ]);
    expect(splitDetailSentences(PLANNED_DETAIL)).toEqual([PLANNED_DETAIL]);
    // Review 8 (nit B): an explicit allow-list — "Co.", "Inc.", "Fla." are NOT abbreviations that swallow the next sentence.
    expect(splitDetailSentences(`Rooms were stated by the Co. ${PLANNED_DETAIL}`)).toEqual(['Rooms were stated by the Co.', PLANNED_DETAIL]);
    expect(splitDetailSentences('Listed by Hilton Inc. Planned projects are listed without key counts.')).toEqual([
      'Listed by Hilton Inc.',
      'Planned projects are listed without key counts.',
    ]);
    expect(splitDetailSentences('Rows for Miami, Fla. existing submarket inventory not in the uploaded reports.')).toEqual([
      'Rows for Miami, Fla.',
      'existing submarket inventory not in the uploaded reports.',
    ]);
    expect(splitDetailSentences('Dr. Phillips rows were not counted. Mt. Pleasant rows were. No. 5 is listed.')).toEqual([
      'Dr. Phillips rows were not counted.',
      'Mt. Pleasant rows were.',
      'No. 5 is listed.',
    ]);
    expect(SENTENCE_ABBREVIATIONS).toEqual(['St', 'Ft', 'Mt', 'Dr', 'Jr', 'Sr', 'No']);
    expect(splitDetailSentences('')).toEqual([]);
    expect(splitDetailSentences(null)).toEqual([]);
    const note = 'no pipeline rows for St. Louis in St. Louis Pipeline Export.xlsx';
    expect(stripPipelineFilterNote(`${PLANNED_DETAIL} ${note}`, note)).toBe(PLANNED_DETAIL);
    expect(stripPipelineFilterNote(`${note} ${PLANNED_DETAIL}`, note)).toBe(PLANNED_DETAIL);
    expect(stripPipelineFilterNote(PLANNED_DETAIL, null)).toBe(PLANNED_DETAIL);
    expect(stripPipelineFilterNote(null, note)).toBe('');
  });

  it('with no market study the worker\'s one sentence is about every row — each no_document dash carries it unchanged (review-7 nit F)', () => {
    const detail = 'No market study / CoStar submarket report is on the deal.';
    const shape: MarketSupplyGrowthBlock = {
      ...LIVE,
      existing_rooms: null,
      under_construction_rooms: null,
      final_planning_rooms: null,
      planned_rooms: null,
      under_construction_pct: null,
      final_planning_pct: null,
      under_construction_pct_basis: null,
      final_planning_pct_basis: null,
      under_construction_rooms_basis: null,
      final_planning_rooms_basis: null,
      planned_rooms_basis: null,
      inputs: [],
      pipeline_hotels: [],
      pipeline_filter: null,
      reason: 'no_document',
      detail,
      existing_reason: 'no_document',
      under_construction_reason: 'no_document',
      final_planning_reason: 'no_document',
      planned_reason: 'no_document',
      supply_change_reason: 'no_document',
    };
    // The sentence names no row, so the per-row matcher alone would attach it nowhere.
    expect(splitDetailSentences(detail)).toEqual([detail]);
    const tooltipFor = (label: string): string => {
      vi.useFakeTimers();
      const { container, unmount } = render(<SupplyPipeline compKeyCount={344} supply={shape} />);
      const rowEl = within(container).getByText(label).parentElement as HTMLElement;
      hover(rowEl.querySelector('[data-refused="no_document"]') as HTMLElement);
      const text = screen.getByRole('tooltip').textContent ?? '';
      unmount();
      cleanup();
      vi.useRealTimers();
      return text;
    };
    for (const label of ['Submarket inventory', 'Under construction', 'Final planning', 'Planned', 'Submarket supply growth']) {
      const text = tooltipFor(label);
      expect(text, label).toContain(REASONS.no_document.label);
      expect(text, label).toContain(detail);
    }
  });

  it('a filter built from other-market rows alone (total 0, nothing listed) still prints its note on the card, once (review-7 important C)', () => {
    const note = '4 projects name another market (Fort Lauderdale); none was counted as Miami Beach supply.';
    const { container } = render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{
          ...LIVE,
          pipeline_hotels: [],
          pipeline_filter: { terms: ['miami beach'], matched: 0, total: 0, doc_name: null, note, other_market_rows: 4 },
          detail: `${PLANNED_DETAIL} ${note}`,
        }}
      />,
    );
    // No table (nothing listed, no export rows) …
    expect(screen.queryByTestId('pipeline-hotels')).not.toBeInTheDocument();
    // … but the note is on the card, on its own line, and not repeated in the footer.
    expect(screen.getByTestId('pipeline-filter')).toHaveTextContent(note);
    expect(screen.getByTestId('pipeline-footer')).toHaveTextContent(PLANNED_DETAIL);
    expect(screen.getByTestId('pipeline-footer')).not.toHaveTextContent('Fort Lauderdale');
    expect((container.textContent ?? '').split('Fort Lauderdale').length - 1).toBe(1);
  });

  it('a filter with neither a note nor rows prints no "0 of 0 rows" line (review-7 important C)', () => {
    render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{ ...LIVE, pipeline_hotels: [], pipeline_filter: { terms: ['miami beach'], matched: 0, total: 0, doc_name: null, note: null } }}
      />,
    );
    expect(screen.queryByTestId('pipeline-hotels')).not.toBeInTheDocument();
    expect(screen.queryByTestId('pipeline-filter')).not.toBeInTheDocument();
    expect(screen.getByTestId('pipeline-footer')).toHaveTextContent(PLANNED_DETAIL);
  });

  it('the Supply Growth tile tooltip carries only the inventory / under-construction sentences — not the filter note, not the Planned story (review-8 nit C)', () => {
    const uc = 'under-construction rooms not in the uploaded reports.';
    const note =
      'no pipeline rows for St. Louis in St. Louis Pipeline Export.xlsx. The 2 projects listed are from Under Construction Export.xlsx, not from St. Louis Pipeline Export.xlsx.';
    const shape: MarketSupplyGrowthBlock = {
      ...LIVE,
      under_construction_rooms: null,
      under_construction_pct: null,
      under_construction_pct_basis: null,
      under_construction_rooms_basis: null,
      planned_rooms: null,
      planned_rooms_basis: null,
      pipeline_filter: { terms: ['St. Louis'], matched: 0, total: 7, doc_name: 'St. Louis Pipeline Export.xlsx', note },
      reason: 'no_source',
      detail: `${PLANNED_DETAIL} ${uc} ${note}`,
      under_construction_reason: 'no_source',
      planned_reason: 'listed_without_counts',
    };
    vi.useFakeTimers();
    const tile = supplyGrowthTile(shape);
    const { container } = render(<span>{tile.value}</span>);
    const trigger = container.querySelector('[data-refused="no_source"]') as HTMLElement;
    expect(trigger).toBeTruthy();
    hover(trigger);
    const tip = screen.getByRole('tooltip').textContent ?? '';
    expect(tip).toContain(uc);
    expect(tip).not.toContain('Planned projects');
    expect(tip).not.toContain('St. Louis');
    expect(tip).not.toContain('Export.xlsx');
    // The matcher itself: both tile rows, the worker's order, nothing else; no_document passes whole.
    expect(pickSupplyDetail(`${PLANNED_DETAIL} existing submarket inventory not in the uploaded reports. ${uc} ${note}`, note, ['existing', 'under_construction'], 'no_source')).toBe(
      `existing submarket inventory not in the uploaded reports. ${uc}`,
    );
    expect(pickSupplyDetail(`${PLANNED_DETAIL} ${note}`, note, ['existing', 'under_construction'], 'no_source')).toBeUndefined();
    const noDoc = 'No market study / CoStar submarket report is on the deal.';
    expect(pickSupplyDetail(noDoc, null, ['existing', 'under_construction'], 'no_document')).toBe(noDoc);
    // A no_document tile keeps the whole sentence too.
    expect(supplyGrowthTile({ ...shape, pipeline_filter: null, reason: 'no_document', detail: noDoc }).sub).toBe('awaiting CoStar submarket report (no_document)');
  });

  it('an export whose rows all failed the market filter prints the no-match note alone — no four-column header over zero rows (review-8 pre-existing E)', () => {
    const note = 'no pipeline rows for Austin in Miami Beach Supply 12.10.25.xlsx';
    const { container } = render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{
          ...LIVE,
          pipeline_hotels: [],
          pipeline_filter: { terms: ['austin'], matched: 0, total: 7, doc_name: 'Miami Beach Supply 12.10.25.xlsx', note },
          detail: `${PLANNED_DETAIL} ${note}`,
        }}
      />,
    );
    expect(screen.queryByTestId('pipeline-hotel-header')).not.toBeInTheDocument();
    expect(screen.queryByTestId('pipeline-hotels')).not.toBeInTheDocument();
    expect(screen.queryAllByTestId('pipeline-hotel')).toHaveLength(0);
    expect(screen.getByTestId('pipeline-filter')).toHaveTextContent('No pipeline rows for Austin in Miami Beach Supply 12.10.25.xlsx');
    expect((container.textContent ?? '').split('pipeline rows for Austin').length - 1).toBe(1);
    expect(screen.getByTestId('pipeline-footer')).not.toHaveTextContent('Austin');
    cleanup();
    // A listed table still has its header.
    render(<SupplyPipeline compKeyCount={344} supply={LIVE} />);
    expect(screen.getByTestId('pipeline-hotel-header')).toBeInTheDocument();
    expect(screen.getAllByTestId('pipeline-hotel')).toHaveLength(3);
  });

  it('a stated inventory of 0 is a dash whose tooltip and the footer say it is treated as not stated — never "0 rooms" (review-9 pre-existing C)', () => {
    const sentence = `Submarket inventory: stated as 0 in "${DOC}" — treated as not stated.`;
    const shape: MarketSupplyGrowthBlock = {
      ...LIVE,
      existing_rooms: null,
      existing_period_label: null,
      under_construction_pct: null,
      under_construction_pct_basis: null,
      inputs: [...LIVE.inputs, { field_name: 'property_overview.existing_inventory_rooms', value: 0, doc_name: DOC, doc_id: 'doc-a', page: 3 }],
      reason: 'no_source',
      detail: sentence,
      existing_reason: 'no_source',
      under_construction_reason: null,
      final_planning_reason: null,
      planned_reason: 'listed_without_counts',
      supply_change_reason: 'no_source',
    };
    vi.useFakeTimers();
    const { container } = render(<SupplyPipeline compKeyCount={344} supply={shape} />);
    // \b: "1,300 rooms" / "23,100 rooms" are fine; a bare "0 rooms" is not.
    expect(container.textContent).not.toMatch(/\b0 rooms/);
    const rowEl = within(container).getByText('Submarket inventory').parentElement as HTMLElement;
    const trigger = rowEl.querySelector('[data-refused]') as HTMLElement | null;
    expect(trigger?.getAttribute('data-refused')).toBe('no_source');
    hover(trigger!);
    expect(screen.getByRole('tooltip').textContent).toContain(sentence);
    // Row and footer agree: the footer carries the same sentence, and the tile's sub-line matches.
    expect(screen.getByTestId('pipeline-footer')).toHaveTextContent(sentence);
    expect(supplyGrowthTile(shape).sub).toBe('not in the uploaded reports (no_source)');
    cleanup();
    vi.useRealTimers();
    // An older worker that still sends 0 with no reason is read the same way — a reasoned dash, never "0 rooms".
    const legacy = render(<SupplyPipeline compKeyCount={344} supply={{ ...LIVE, existing_rooms: 0, existing_reason: null, reason: null, detail: null }} />);
    expect(legacy.container.textContent).not.toMatch(/\b0 rooms/);
    const legacyRow = within(legacy.container).getByText('Submarket inventory').parentElement as HTMLElement;
    expect(legacyRow.querySelector('[data-refused]')?.getAttribute('data-refused')).toBe('no_source');
  });

  it('the inventory sentence routes by its leading key — a document called "CoStar Planned & Under Construction Pipeline.xlsx" never lands on the Planned or Under construction dash (review-10 nit F)', () => {
    const PIPE_DOC = 'CoStar Planned & Under Construction Pipeline.xlsx';
    const inventory = `Submarket inventory: stated as 0 in "${PIPE_DOC}" — treated as not stated.`;
    const planned = 'Planned projects are listed without key counts — no room total can be summed for them.';
    expect(supplySentenceKey(inventory)).toBe('existing');
    expect(supplySentenceKey(planned)).toBeNull();
    expect(supplySentenceKey('  Under construction: anything')).toBe('under_construction');
    // Pure routing: the keyed sentence goes to its row only; the planned sentence still routes by words.
    const detail = `${inventory} ${planned}`;
    expect(pickSupplyDetail(detail, null, ['existing'], 'no_source')).toBe(inventory);
    expect(pickSupplyDetail(detail, null, ['planned'], 'listed_without_counts')).toBe(planned);
    expect(pickSupplyDetail(detail, null, ['under_construction'], 'no_source')).toBeUndefined();
    expect(pickSupplyDetail(detail, null, ['final_planning'], 'no_source')).toBeUndefined();
    expect(pickSupplyDetail(detail, null, ['existing', 'under_construction'], 'no_source')).toBe(inventory);
    // The same words WITHOUT the key would have routed by words — the key is what protects the row.
    const unkeyed = `inventory is stated as 0 in ${PIPE_DOC} — treated as not stated.`;
    expect(pickSupplyDetail(unkeyed, null, ['planned'], 'no_source')).toBe(unkeyed);

    // Rendered: the Planned / Under construction dashes never carry the inventory sentence.
    const shape: MarketSupplyGrowthBlock = {
      ...LIVE,
      existing_rooms: null,
      existing_period_label: null,
      under_construction_rooms: null,
      under_construction_rooms_basis: null,
      under_construction_pct: null,
      under_construction_pct_basis: null,
      inputs: [{ field_name: 'property_overview.existing_inventory_rooms', value: 0, doc_name: PIPE_DOC, doc_id: 'doc-p', page: 3 }],
      pipeline_hotels: (LIVE.pipeline_hotels ?? []).map((h) => ({ ...h, doc_name: PIPE_DOC, doc_id: 'doc-p' })),
      reason: 'listed_without_counts',
      detail,
      existing_reason: 'no_source',
      under_construction_reason: 'no_source',
      final_planning_reason: null,
      planned_reason: 'listed_without_counts',
      supply_change_reason: 'no_source',
    };
    vi.useFakeTimers();
    const { container } = render(<SupplyPipeline compKeyCount={344} supply={shape} />);
    const tooltipFor = (label: string) => {
      // The hotel table's status cells also read "Planned" / "Under construction": take the summary-row label.
      const labelEl = within(container).getAllByText(label).filter((el) => !el.closest('[data-testid="pipeline-hotel-table"]'))[0];
      const rowEl = labelEl.parentElement as HTMLElement;
      const trigger = rowEl.querySelector('[data-refused]') as HTMLElement | null;
      expect(trigger).not.toBeNull();
      hover(trigger!);
      const text = screen.getByRole('tooltip').textContent ?? '';
      fireEvent.mouseLeave(trigger!);
      act(() => { vi.advanceTimersByTime(400); });
      return text;
    };
    expect(tooltipFor('Submarket inventory')).toContain(inventory);
    const plannedTip = tooltipFor('Planned');
    expect(plannedTip).toContain(planned);
    expect(plannedTip).not.toContain('Submarket inventory:');
    expect(plannedTip).not.toContain('stated as 0');
    const ucTip = tooltipFor('Under construction');
    expect(ucTip).not.toContain('stated as 0');
    expect(ucTip).not.toContain(planned);
    cleanup();
    // The tile (inventory + under-construction rows) carries the inventory sentence, not the planned one.
    const tile = supplyGrowthTile(shape);
    const tileRender = render(<span>{tile.value}</span>);
    const tileTrigger = tileRender.container.querySelector('[data-refused]') as HTMLElement;
    expect(tileTrigger).toBeTruthy();
    hover(tileTrigger);
    const tileTip = screen.getByRole('tooltip').textContent ?? '';
    expect(tileTip).toContain(inventory);
    expect(tileTip).not.toContain('Planned projects');
    cleanup();
    vi.useRealTimers();
  });

  it('a document name with ". " in it never splits the keyed inventory sentence — quoted (current worker) or glued back (older worker) (review-11 important B)', () => {
    const REV_DOC = 'CoStar Pipeline Rev. 2 Planned & UC.xlsx';
    const quoted = `Submarket inventory: stated as 0 in "${REV_DOC}" — treated as not stated.`;
    const unquoted = `Submarket inventory: stated as 0 in ${REV_DOC} — treated as not stated.`;
    const planned = 'Planned projects are listed without key counts — no room total can be summed for them.';
    // The splitter: no boundary inside the quotes; the unquoted form does split at "Rev. 2".
    expect(splitDetailSentences(`${quoted} ${planned}`)).toEqual([quoted, planned]);
    expect(splitDetailSentences(`${unquoted} ${planned}`)).toEqual([
      'Submarket inventory: stated as 0 in CoStar Pipeline Rev.',
      '2 Planned & UC.xlsx — treated as not stated.',
      planned,
    ]);
    // The merge: a keyed sentence absorbs the fragments after it up to the next key / worker opener.
    expect(mergeKeyedFragments(splitDetailSentences(`${unquoted} ${planned}`))).toEqual([unquoted, planned]);
    expect(isWorkerSentenceOpener(planned)).toBe(true);
    expect(isWorkerSentenceOpener('Supply pipeline not in the uploaded reports.')).toBe(true);
    expect(isWorkerSentenceOpener('existing submarket inventory not in the uploaded reports.')).toBe(true);
    expect(isWorkerSentenceOpener('2 Planned & UC.xlsx — treated as not stated.')).toBe(false);
    // An unkeyed sentence is never glued onto anything.
    expect(mergeKeyedFragments(['Something else here.', '2 Planned & UC.xlsx — tail.'])).toEqual(['Something else here.', '2 Planned & UC.xlsx — tail.']);
    // Routing, both forms: the whole sentence to the inventory row, nothing of it elsewhere.
    for (const inv of [quoted, unquoted]) {
      const detail = `${inv} ${planned}`;
      expect(pickSupplyDetail(detail, null, ['existing'], 'no_source')).toBe(inv);
      expect(pickSupplyDetail(detail, null, ['planned'], 'listed_without_counts')).toBe(planned);
      expect(pickSupplyDetail(detail, null, ['under_construction'], 'no_source')).toBeUndefined();
    }

    // Rendered with the current worker's quoted sentence.
    const shape: MarketSupplyGrowthBlock = {
      ...LIVE,
      existing_rooms: null,
      existing_period_label: null,
      under_construction_rooms: null,
      under_construction_rooms_basis: null,
      under_construction_pct: null,
      under_construction_pct_basis: null,
      inputs: [{ field_name: 'property_overview.existing_inventory_rooms', value: 0, doc_name: REV_DOC, doc_id: 'doc-r', page: 3 }],
      pipeline_hotels: [],
      reason: 'listed_without_counts',
      detail: `${quoted} ${planned}`,
      existing_reason: 'no_source',
      under_construction_reason: 'no_source',
      final_planning_reason: null,
      planned_reason: 'listed_without_counts',
      supply_change_reason: 'no_source',
    };
    vi.useFakeTimers();
    const { container } = render(<SupplyPipeline compKeyCount={344} supply={shape} />);
    const tooltipFor = (label: string) => {
      const rowEl = within(container).getByText(label).parentElement as HTMLElement;
      const trigger = rowEl.querySelector('[data-refused]') as HTMLElement;
      hover(trigger);
      const text = screen.getByRole('tooltip').textContent ?? '';
      fireEvent.mouseLeave(trigger);
      act(() => { vi.advanceTimersByTime(400); });
      return text;
    };
    expect(tooltipFor('Submarket inventory')).toContain(quoted);
    for (const label of ['Planned', 'Under construction']) {
      const tip = tooltipFor(label);
      expect(tip).not.toContain('stated as 0');
      expect(tip).not.toContain('Rev.');
      expect(tip).not.toContain('UC.xlsx');
      expect(tip).not.toContain('treated as not stated');
    }
    cleanup();
    vi.useRealTimers();
  });

  it('a straight quote inside the document name never swallows the sentences after it — the UC sentence still reaches the UC row (review-12 important A)', () => {
    const uc = 'under-construction rooms not in the uploaded reports.';
    // Current worker: the inner quote is written as ” — balanced quoting.
    const sanitised = 'Submarket inventory: stated as 0 in "CoStar 12\u201d Submarket Report.xlsx" — treated as not stated.';
    // Older worker (fix11-B): the raw name, three straight quotes — the third is unpaired.
    const stray = 'Submarket inventory: stated as 0 in "CoStar 12" Submarket Report.xlsx" — treated as not stated.';
    // An unclosed quote quotes nothing.
    const unclosed = 'Submarket inventory: stated as 0 in "CoStar 12 Submarket Report.xlsx — treated as not stated.';
    for (const inv of [sanitised, stray, unclosed]) {
      const detail = `${inv} ${uc}`;
      expect(splitDetailSentences(detail)).toEqual([inv, uc]);
      expect(pickSupplyDetail(detail, null, ['under_construction'], 'no_source')).toBe(uc);
      expect(pickSupplyDetail(detail, null, ['existing'], 'no_source')).toBe(inv);
    }
    // insideQuotes itself: inside a closed span only; parity resets at each close.
    const t = 'a "b. c" d. e "f. g" h. "i. j';
    expect(insideQuotes(t, t.indexOf('b.') + 1)).toBe(true);
    expect(insideQuotes(t, t.indexOf('d.') + 1)).toBe(false);
    expect(insideQuotes(t, t.indexOf('f.') + 1)).toBe(true);
    expect(insideQuotes(t, t.indexOf('h.') + 1)).toBe(false);
    expect(insideQuotes(t, t.indexOf('i.') + 1)).toBe(false); // unclosed
    expect(splitDetailSentences(t)).toEqual(['a "b. c" d.', 'e "f. g" h.', '"i.', 'j']);
    // A quoted span with ". " inside still holds (review-11 B unchanged).
    expect(splitDetailSentences('Submarket inventory: stated as 0 in "Rev. 2 Report.xlsx" — treated as not stated. ' + uc)).toHaveLength(2);

    // Rendered with the older worker's stray-quote sentence: the UC dash carries the UC sentence.
    const shape: MarketSupplyGrowthBlock = {
      ...LIVE,
      existing_rooms: null,
      existing_period_label: null,
      under_construction_rooms: null,
      under_construction_rooms_basis: null,
      under_construction_pct: null,
      under_construction_pct_basis: null,
      inputs: [{ field_name: 'property_overview.existing_inventory_rooms', value: 0, doc_name: 'CoStar 12" Submarket Report.xlsx', doc_id: 'doc-q', page: 3 }],
      pipeline_hotels: [],
      reason: 'no_source',
      detail: `${stray} ${uc}`,
      existing_reason: 'no_source',
      under_construction_reason: 'no_source',
      final_planning_reason: null,
      planned_reason: null,
      supply_change_reason: 'no_source',
    };
    vi.useFakeTimers();
    const { container } = render(<SupplyPipeline compKeyCount={344} supply={shape} />);
    const tooltipFor = (label: string) => {
      const rowEl = within(container).getByText(label).parentElement as HTMLElement;
      const trigger = rowEl.querySelector('[data-refused]') as HTMLElement;
      hover(trigger);
      const text = screen.getByRole('tooltip').textContent ?? '';
      fireEvent.mouseLeave(trigger);
      act(() => { vi.advanceTimersByTime(400); });
      return text;
    };
    const ucTip = tooltipFor('Under construction');
    expect(ucTip).toContain(uc);
    expect(ucTip).not.toContain('stated as 0');
    const invTip = tooltipFor('Submarket inventory');
    expect(invTip).toContain(stray);
    expect(invTip).not.toContain(uc);
    cleanup();
    vi.useRealTimers();
  });

  it('a stated share with no room count prints the share on the row, as the tile does (review-4 pre-existing D)', () => {
    render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{
          ...LIVE,
          under_construction_rooms: null,
          under_construction_rooms_basis: null,
          under_construction_pct: 3.1,
          under_construction_pct_basis: 'reported',
          final_planning_rooms: null,
          final_planning_rooms_basis: null,
          final_planning_pct: 1.0,
          final_planning_pct_basis: 'reported',
          pipeline_hotels: [],
          detail: null,
        }}
      />,
    );
    // label span (dot + text) → the row div.
    const ucRow = screen.getByText('Under construction').parentElement as HTMLElement;
    expect(ucRow).toHaveTextContent('— rooms · 3.1% of inventory, as reported');
    const fpRow = screen.getByText('Final planning').parentElement as HTMLElement;
    expect(fpRow).toHaveTextContent('— rooms · 1.0% of inventory, as reported');
    // Neither row is a bare muted dash any more (other rows — Expected deliveries — legitimately are).
    expect(within(ucRow).queryByText(/^—$/)).toBeNull();
    expect(within(fpRow).queryByText(/^—$/)).toBeNull();
  });

  it('without a detail the footer is unchanged: share note + Source, or the default sentence', () => {
    const { unmount } = render(<SupplyPipeline compKeyCount={344} supply={{ ...LIVE, detail: null }} />);
    expect(screen.getByTestId('pipeline-footer')).toHaveTextContent(
      `Shares are the report’s own "% of inventory" figures (no inventory room count is stated). Source: ${DOC}.`,
    );
    unmount();
    render(<SupplyPipeline compKeyCount={null} supply={null} />);
    expect(screen.getByTestId('pipeline-footer')).toHaveTextContent(
      'Submarket inventory and pipeline populate from a CoStar submarket report (Market Study).',
    );
  });
});


// ── Review 13 (nit E): a stated 0 overridden by the summed list is said on its row ──

describe('SupplyPipeline — the stated-0 → summed sentence reaches the valued row and the footer (review-13 nit E)', () => {
  const PLANNED_ZERO = 'Planned: the report states 0 rooms; the listed projects were summed instead.';
  const UC_ZERO = 'Under construction: the report states 0 rooms; the listed projects were summed instead.';
  const keys = [193, 140, 103, 308, 393];
  /** The live a9ff1b5d shape after the reader fix: Planned 0 stated, five listed = 1,137 summed. */
  const A9FF: MarketSupplyGrowthBlock = {
    ...LIVE,
    planned_rooms: 1137,
    planned_rooms_basis: 'summed',
    pipeline_hotels: [hotel(1, 147, 'under_construction'), ...keys.map((k, i) => hotel(5 + i, k, 'planned'))],
    detail: PLANNED_ZERO,
  };

  it('routes by the row key — hyphenated or not — and a valued row takes only KEYED sentences', () => {
    expect(supplySentenceKey(PLANNED_ZERO)).toBe('planned');
    expect(supplySentenceKey(UC_ZERO)).toBe('under_construction');
    expect(supplySentenceKey('Under-construction: anything')).toBe('under_construction');
    expect(supplySentenceKey('Final-planning: anything')).toBe('final_planning');
    expect(supplySentenceKey('Final planning: anything')).toBe('final_planning');
    // The sentence's semicolon is not a boundary; it stays whole.
    expect(splitDetailSentences(PLANNED_ZERO)).toEqual([PLANNED_ZERO]);
    const detail = `${PLANNED_DETAIL} ${PLANNED_ZERO} ${UC_ZERO}`;
    expect(pickKeyedSupplyDetail(detail, null, 'planned')).toBe(PLANNED_ZERO);
    expect(pickKeyedSupplyDetail(detail, null, 'under_construction')).toBe(UC_ZERO);
    expect(pickKeyedSupplyDetail(detail, null, 'final_planning')).toBeUndefined();
    // By words, PLANNED_DETAIL would have joined the Planned row — a valued row never borrows by words.
    expect(pickKeyedSupplyDetail(PLANNED_DETAIL, null, 'planned')).toBeUndefined();
    // The dash picker still keys it: an Under construction dash never shows the Planned sentence.
    expect(pickSupplyDetail(PLANNED_ZERO, null, ['under_construction'], 'no_source')).toBeUndefined();
    expect(pickSupplyDetail(PLANNED_ZERO, null, ['planned'], 'no_source')).toBe(PLANNED_ZERO);
  });

  it('live a9ff1b5d: the Planned row prints 1,137 rooms with the sentence on hover, and the footer carries it', () => {
    vi.useFakeTimers();
    render(<SupplyPipeline compKeyCount={344} supply={A9FF} />);
    const trigger = screen.getByTestId('pipeline-row-note-planned');
    expect(trigger).toHaveTextContent('1,137 rooms');
    expect(trigger).toHaveAttribute('aria-label', PLANNED_ZERO);
    hover(trigger);
    expect(screen.getByRole('tooltip')).toHaveTextContent(PLANNED_ZERO);
    expect(screen.getByTestId('pipeline-footer')).toHaveTextContent(PLANNED_ZERO);
    expect(screen.getByTestId('pipeline-footer')).toHaveTextContent(`Source: ${DOC}.`);
    // The reported rows (1,326 / 1,300) carry no note; nothing is refused.
    expect(screen.queryByTestId('pipeline-row-note-under_construction')).toBeNull();
    expect(screen.queryByTestId('pipeline-row-note-final_planning')).toBeNull();
    expect(document.querySelector('[data-refused]')).toBeNull();
    // The listed caption still says Planned is the sum of the list.
    expect(screen.getByTestId('pipeline-listed')).toHaveTextContent('planned is the sum of the listed projects by status');
  });

  it('a summed row with no stated 0 — and a row whose sentence is about another row — carries no note', () => {
    render(<SupplyPipeline compKeyCount={344} supply={{ ...A9FF, detail: null }} />);
    expect(screen.queryByTestId('pipeline-row-note-planned')).toBeNull();
    cleanup();
    // Review 14 (nit G): a SUMMED Under construction row (673 from the four listed
    // projects, the report stated 0) carries its keyed sentence; Planned does not.
    const ucSummed: MarketSupplyGrowthBlock = {
      ...A9FF,
      under_construction_rooms: 673,
      under_construction_rooms_basis: 'summed',
      under_construction_pct: 2.9,
      under_construction_pct_basis: 'computed',
      detail: UC_ZERO,
    };
    render(<SupplyPipeline compKeyCount={344} supply={ucSummed} />);
    expect(screen.queryByTestId('pipeline-row-note-planned')).toBeNull();
    expect(screen.getByTestId('pipeline-row-note-under_construction')).toHaveTextContent('673 rooms');
    expect(screen.getByTestId('pipeline-footer')).toHaveTextContent(UC_ZERO);
  });

  it('a REPORTED row never carries the "listed projects were summed" sentence, even when the worker sends one keyed to it (review-14 nit G)', () => {
    // A9FF's Under construction is the report's stated 1,326 (`reported`): the
    // summed-override sentence cannot be true of it, so the note is withheld —
    // the footer still prints what the worker sent.
    render(<SupplyPipeline compKeyCount={344} supply={{ ...A9FF, detail: UC_ZERO }} />);
    expect(screen.queryByTestId('pipeline-row-note-under_construction')).toBeNull();
    expect(screen.queryByTestId('pipeline-row-note-planned')).toBeNull();
    expect(screen.getByText('1,326 rooms (5.7%)')).toBeInTheDocument();
    expect(screen.getByTestId('pipeline-footer')).toHaveTextContent(UC_ZERO);
    // The Planned row (summed 1,137) keeps its note only with its own keyed sentence.
    cleanup();
    render(<SupplyPipeline compKeyCount={344} supply={{ ...A9FF, planned_rooms_basis: 'reported', detail: PLANNED_ZERO }} />);
    expect(screen.queryByTestId('pipeline-row-note-planned')).toBeNull();
  });
});

// ─────────────────────────────────────────────────────────────────────────
// Review pass 6 (F38) — the live b67 shape is stated-0 → summed Planned. The
// worker's stage-unread sentence (F36) is neither keyed nor was it a known
// opener, so `mergeKeyedFragments` glued it onto the keyed "Planned: …"
// sentence before it: the Planned tooltip printed it and the footer printed it
// again. Pinned with the exact live-shaped detail in BOTH worker orders.
// ─────────────────────────────────────────────────────────────────────────
describe('SupplyPipeline — the stage-unread sentence never rides into a keyed tooltip (review pass 6, F38)', () => {
  const RENOV =
    '5 listed renovation projects (1,137 rooms) are existing inventory and are not counted as new supply (4 read from the same sentence as a named renovation project).';
  const PLANNED_ZERO = 'Planned: the report states 0 rooms; the listed projects were summed instead.';
  const STAGE = 'Stage not read for 1 listed project ("Opening 2026"): it is shown with the status as printed and counted in no stage.';
  const OLD_ORDER = `${RENOV} ${PLANNED_ZERO} ${STAGE}`; // the pass-5 worker: stage sentence last
  const NEW_ORDER = `${RENOV} ${STAGE} ${PLANNED_ZERO}`; // the pass-6 worker: before the keyed sentences
  const keys = [193, 140, 103, 308, 393];
  const supplyWith = (detail: string): MarketSupplyGrowthBlock => ({
    ...LIVE,
    planned_rooms: 1137,
    planned_rooms_basis: 'summed',
    pipeline_hotels: [hotel(1, 147, 'under_construction'), ...keys.map((k, i) => hotel(5 + i, k, 'planned'))],
    detail,
  });
  const count = (haystack: string, needle: string) => haystack.split(needle).length - 1;

  it('the stage sentence is a worker opener: the splitter keeps it apart from the keyed sentence in either order', () => {
    expect(isWorkerSentenceOpener(STAGE)).toBe(true);
    expect(mergeKeyedFragments(splitDetailSentences(OLD_ORDER))).toEqual([RENOV, PLANNED_ZERO, STAGE]);
    expect(mergeKeyedFragments(splitDetailSentences(NEW_ORDER))).toEqual([RENOV, STAGE, PLANNED_ZERO]);
    for (const detail of [OLD_ORDER, NEW_ORDER]) {
      // The failure scenario: the Planned tooltip carried "… summed instead. Stage not read for …".
      expect(pickKeyedSupplyDetail(detail, null, 'planned')).toBe(PLANNED_ZERO);
      expect(pickKeyedSupplyDetail(detail, null, 'under_construction')).toBeUndefined();
    }
  });

  it.each([['old order', OLD_ORDER], ['new order', NEW_ORDER]])(
    'live shape (%s): the Planned tooltip holds only its own sentence; the footer holds the stage sentence once and the renovation sentence not at all',
    (_label, detail) => {
      vi.useFakeTimers();
      render(<SupplyPipeline compKeyCount={344} supply={supplyWith(detail)} />);
      const trigger = screen.getByTestId('pipeline-row-note-planned');
      expect(trigger).toHaveAttribute('aria-label', PLANNED_ZERO);
      hover(trigger);
      expect(screen.getByRole('tooltip').textContent).toBe(PLANNED_ZERO);
      const footer = screen.getByTestId('pipeline-footer').textContent ?? '';
      expect(count(footer, STAGE)).toBe(1);
      expect(count(footer, PLANNED_ZERO)).toBe(1);
      expect(footer).not.toContain('listed renovation projects'); // the card's own footnote carries it
    },
  );
});

// ─────────────────────────────────────────────────────────────────────────
// Review pass 18 — the worker names a refused stated figure ("Not read as a
// stage total: …") and a status-less listed project ("… (no status): …").
// Both are worker openers: never glued onto a keyed tooltip, printed once in
// the footer, in either order around the keyed sentence.
// ─────────────────────────────────────────────────────────────────────────
describe('SupplyPipeline — refused-figure and no-status sentences stay out of keyed tooltips (review pass 18)', () => {
  const PLANNED_ZERO = 'Planned: the report states 0 rooms; the listed projects were summed instead.';
  const STAGE =
    'Stage not read for 2 listed projects ("under_construction", no status): they are shown with the status as printed (or none) and counted in no stage.';
  const REFUSED =
    'Not read as a stage total: "supply planned on hold rooms" (300); it is a qualified figure (renovation, closed, on hold, shelved, delivered, existing or excluding), not the stage\'s own room total.';
  const RENO_NOTED =
    'Renovation noted beside the stage for 1 listed project ("Bank Tower Hotel"): it is shown and counted in no stage, as the note may describe works on an existing hotel rather than new rooms.';
  const count = (haystack: string, needle: string) => haystack.split(needle).length - 1;
  const supplyWith = (detail: string): MarketSupplyGrowthBlock => ({
    ...LIVE,
    planned_rooms: 1137,
    planned_rooms_basis: 'summed',
    pipeline_hotels: [hotel(1, 147, 'under_construction'), hotel(5, 193, 'planned')],
    detail,
  });

  it.each([
    ['refused after keyed', `${PLANNED_ZERO} ${REFUSED}`, [PLANNED_ZERO, REFUSED]],
    ['stage + refused before keyed', `${STAGE} ${REFUSED} ${PLANNED_ZERO}`, [STAGE, REFUSED, PLANNED_ZERO]],
    ['keyed then stage then refused', `${PLANNED_ZERO} ${STAGE} ${REFUSED}`, [PLANNED_ZERO, STAGE, REFUSED]],
    ['keyed then renovation-noted', `${PLANNED_ZERO} ${RENO_NOTED}`, [PLANNED_ZERO, RENO_NOTED]],
  ])('%s: split apart and the Planned tooltip holds only its own sentence', (_label, detail, parts) => {
    expect(isWorkerSentenceOpener(REFUSED)).toBe(true);
    expect(isWorkerSentenceOpener(RENO_NOTED)).toBe(true);
    expect(mergeKeyedFragments(splitDetailSentences(detail))).toEqual(parts);
    expect(pickKeyedSupplyDetail(detail, null, 'planned')).toBe(PLANNED_ZERO);
  });

  it('the footer prints each sentence once', () => {
    render(<SupplyPipeline compKeyCount={344} supply={supplyWith(`${STAGE} ${REFUSED} ${PLANNED_ZERO}`)} />);
    const footer = screen.getByTestId('pipeline-footer').textContent ?? '';
    expect(count(footer, STAGE)).toBe(1);
    expect(count(footer, REFUSED)).toBe(1);
    expect(screen.getByTestId('pipeline-row-note-planned')).toHaveAttribute('aria-label', PLANNED_ZERO);
  });
});

describe('2026-12-13 — the deferred market-reader items (web side)', () => {
  // The worker's exact sentences (market_study_reader.filed_under_sentence,
  // stage_conflict_sentence, foreign_figures_sentence).
  const FILED = 'Filed under "on hold" in the report: 1 listed project ("Bay Tower") is shown and counted in no stage.';
  const CONFLICT =
    'Listed more than once with different stages: "Ocean Terrace" — it is shown once and counted at most once, as its row in the table reads.';
  const FOREIGN =
    'Figures stated in "CoStar US Pipeline.xlsx" (its rows name projects in other markets) were not read as this submarket\'s.';

  it('each new worker sentence opens a sentence and is never glued onto a keyed one', () => {
    for (const s of [FILED, CONFLICT, FOREIGN]) expect(isWorkerSentenceOpener(s)).toBe(true);
    const keyed = 'Planned: the report states 0 rooms; the listed projects were summed instead.';
    expect(mergeKeyedFragments([keyed, FILED, CONFLICT, FOREIGN])).toEqual([keyed, FILED, CONFLICT, FOREIGN]);
  });

  it('the conflict and foreign-export sentences route onto no stage row by their words', () => {
    for (const s of [CONFLICT, FOREIGN]) {
      expect(pickSupplyDetail(s, null, ['under_construction', 'final_planning', 'planned', 'existing'], null)).toBeUndefined();
    }
  });

  it('a merged row takes its status, stage and renovation note from one copy', () => {
    const [row] = mergePipelineHotels([
      { name: 'Ocean Terrace', keys: 120, status: null, bucket: 'under_construction', expected_open: '2027' },
      { name: 'Ocean Terrace', keys: null, status: 'Planned', bucket: 'planned', market: 'Miami Beach' },
    ]);
    expect(row).toMatchObject({ status: 'Planned', bucket: 'planned', keys: 120, expected_open: '2027', market: 'Miami Beach' });

    const [noted] = mergePipelineHotels([
      { name: 'Bank Tower', keys: 200, status: 'Under Construction', bucket: 'under_construction' },
      { name: 'Bank Tower', keys: 200, status: 'UNDER CONSTRUCTION — renovation', bucket: null, renovation_noted: true },
    ]);
    expect(noted).toMatchObject({ status: 'Under Construction', bucket: 'under_construction' });
    expect(noted.renovation_noted).toBeFalsy();
  });

  it('keeps distinct keys apart and carries keys forward like the worker', () => {
    const rows = mergePipelineHotels([
      { name: 'Bay Hotel', keys: null, status: 'Under Construction', bucket: 'under_construction' },
      { name: 'Bay Hotel', keys: 100, status: 'Opening 2027', bucket: null },
      { name: 'Bay Hotel', keys: 200, status: 'Opening 2028', bucket: null },
    ]);
    expect(rows.map((r) => [r.keys, r.status, r.bucket])).toEqual([
      [100, 'Under Construction', 'under_construction'],
      [200, 'Opening 2028', null],
    ]);
  });
});

describe('2026-12-13 review — filed-under rows and footer-only sentences', () => {
  it('a sentence whose quoted label or file name carries a stage word lands on no stage row', () => {
    const filed =
      'Filed under "planned on hold" in the report: 1 listed project ("Bay Tower") is shown and counted in no stage.';
    const foreign =
      'Figures stated in "CoStar Planned & Under Construction Pipeline.xlsx" (its header names "Inland Empire") were not read as this submarket\'s.';
    for (const s of [filed, foreign]) {
      expect(pickSupplyDetail(s, null, ['under_construction', 'final_planning', 'planned', 'existing'], null)).toBeUndefined();
    }
  });

  it('a filed-under row reads "Not counted" whatever its status, with the group in the tooltip', () => {
    expect(pipelineBucketLabel(null, 'Under Construction', null, 'on hold')).toBe('Not counted');
    expect(pipelineStatusTooltip(null, 'Under Construction', null, 'on hold')).toBe(
      'Status as listed: Under Construction. Filed under "on hold" in the report, so it is counted in no stage.',
    );
  });

  it('a held copy listed first leads the merged row, as on the worker', () => {
    const [row] = mergePipelineHotels([
      { name: 'Hotel X', keys: 200, status: null, bucket: null, filed_under: 'on hold' },
      { name: 'Hotel X', keys: 200, status: null, bucket: 'under_construction' },
    ]);
    expect(row).toMatchObject({ bucket: null, filed_under: 'on hold' });
  });
});

describe('2026-12-13 second review — a copy that decides leads the merge', () => {
  it('a copy printing "Open" never takes a staged copy\'s stage, as on the worker', () => {
    const [row] = mergePipelineHotels([
      { name: 'Ocean Tower', keys: null, status: 'Open', bucket: null },
      { name: 'Ocean Tower', keys: 200, status: 'Under Construction', bucket: 'under_construction' },
    ]);
    expect(row).toMatchObject({ status: 'Under Construction', bucket: 'under_construction', keys: 200 });
  });
});

describe('2026-12-13 parity review — the row shows the lead copy\'s own status', () => {
  it('a deciding copy without a status never borrows "Open" from another copy', () => {
    const [row] = mergePipelineHotels([
      { name: 'Ocean Tower', keys: null, status: 'Open', bucket: null },
      { name: 'Ocean Tower', keys: 200, status: null, bucket: 'under_construction' },
    ]);
    expect(row).toMatchObject({ status: null, bucket: 'under_construction', keys: 200 });
  });
});

describe('2026-12-13 methodology review — a filed-under row renders "Not counted"', () => {
  it('the table labels the row and puts the group in its tooltip', () => {
    const supply: MarketSupplyGrowthBlock = {
      ...LIVE,
      pipeline_hotels: [
        { ...hotel(1, 147, 'under_construction') },
        { name: 'Bay Tower', keys: 210, status: 'Under Construction', bucket: null, filed_under: 'on hold',
          market: null, submarket: null, expected_open: null, doc_name: DOC, doc_id: 'doc-a', page: 19 },
      ],
    };
    render(<SupplyPipeline compKeyCount={344} supply={supply} />);
    const cell = screen.getByText('Not counted');
    expect(cell.getAttribute('title') ?? cell.closest('[title]')?.getAttribute('title')).toBe(
      'Status as listed: Under Construction. Filed under "on hold" in the report, so it is counted in no stage.',
    );
  });
});

describe('2026-12-13 live-render review — the blank Planned row says what a foreign workbook stated', () => {
  // The worker's exact live sentences (foreign_figures_sentence, foreign_stage_sentence).
  const FOREIGN =
    'Figures stated in "Miami Beach Supply 12.10.25.xlsx" (its header names "Inland Empire", "Palm Springs") were not read as this submarket\'s.';
  const PLANNED_KEYED =
    'Planned: stated as 0 in "Miami Beach Supply 12.10.25.xlsx", not read as this submarket\'s figure (its header names "Inland Empire", "Palm Springs").';
  const NOTE =
    'Miami Beach Supply 12.10.25.xlsx names no market for any of its 45 pipeline rows; none was counted as Miami Beach supply.';
  const detail = `${FOREIGN} ${PLANNED_KEYED} ${NOTE}`;

  it('the Planned dash carries the keyed sentence; no other row takes either sentence', () => {
    expect(pickSupplyDetail(detail, NOTE, ['planned'], 'no_source')).toBe(PLANNED_KEYED);
    expect(pickSupplyDetail(detail, NOTE, ['under_construction'], null)).toBeUndefined();
    expect(pickSupplyDetail(detail, NOTE, ['final_planning'], null)).toBeUndefined();
    expect(pickSupplyDetail(detail, NOTE, ['existing'], null)).toBeUndefined();
  });

  it('the footer prints both sentences once', () => {
    render(<SupplyPipeline compKeyCount={344} supply={{ ...LIVE, detail, pipeline_filter: { terms: ['miami beach'], matched: 0, total: 45, doc_name: 'Miami Beach Supply 12.10.25.xlsx', note: NOTE, market_unknown_rows: 45, other_market_rows: 0, listed_count: 1, listed_docs: [DOC] } as never }} />);
    const footer = screen.getByTestId('pipeline-footer').textContent ?? '';
    expect(footer.split(FOREIGN).length - 1).toBe(1);
    expect(footer.split(PLANNED_KEYED).length - 1).toBe(1);
  });
});
