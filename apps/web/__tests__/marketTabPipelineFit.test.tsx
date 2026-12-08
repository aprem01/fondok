/**
 * Market → Supply Pipeline hotel table fits its card (Sam QA round 5,
 * 2026-12-07, deal b67bfdee).
 *
 * The table's grid was `minmax(160px,2fr) 60px minmax(110px,1fr) minmax(80px,1fr)`
 * + 3 × 8px gaps = 434px of fixed minimum, but the card sits in a
 * `repeat(auto-fit,minmax(400px,1fr))` grid and can be ~364px wide inside
 * its 18px padding — so the Opens column was clipped off the right edge.
 *
 * Locked here: the header has four columns (Pipeline hotel · Keys · Status ·
 * Opens), the template carries no fixed pixel minimum but the name column's
 * 80px floor (the fr columns can shrink to 0 and the content-sized ones take
 * only their text), every cell may shrink (`minWidth: 0`), and — review 9
 * (important A) — the header cells and every row's cells are cells of ONE
 * grid container, so the `auto` tracks resolve once for the whole table and
 * the column boundaries cannot zig-zag row to row.
 */
import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup, within } from '@testing-library/react';
import React from 'react';
import { SupplyPipeline, PIPELINE_TABLE_COLUMNS } from '@/components/project/MarketTab';
import type { MarketSupplyGrowthBlock } from '@/lib/api';

afterEach(cleanup);

const DOC = 'Miami Beach-Hospitality-Submarket-2025-12-10';

/** The live shape: 4 under construction (673 keys) + 5 planned (1,137 keys). */
const SUPPLY: MarketSupplyGrowthBlock = {
  existing_rooms: 23_100,
  existing_period_label: null,
  under_construction_rooms: 1326,
  final_planning_rooms: 1300,
  planned_rooms: 1137,
  under_construction_pct: 5.7,
  final_planning_pct: 5.6,
  under_construction_pct_basis: 'reported',
  final_planning_pct_basis: 'reported',
  under_construction_rooms_basis: 'reported',
  final_planning_rooms_basis: 'reported',
  planned_rooms_basis: 'summed',
  reported_supply_change_pct: null,
  reported_supply_change_period: null,
  forecast_supply_change_pct: null,
  forecast_supply_change_period: null,
  inputs: [{ field_name: 'ttm_performance.subject.rooms_under_construction', value: 1326, doc_name: DOC, doc_id: 'doc-a', page: 4 }],
  pipeline_hotels: [
    { name: 'A very long pipeline hotel name that would otherwise push the columns', keys: 147, status: 'under_construction', bucket: 'under_construction', market: 'Miami, FL', submarket: 'Miami Beach', expected_open: 'Q3 2027', doc_name: DOC, doc_id: 'doc-a', page: 15 },
    { name: 'Project B', keys: 289, status: 'under_construction', bucket: 'under_construction', market: 'Miami, FL', submarket: 'Miami Beach', expected_open: null, doc_name: DOC, doc_id: 'doc-a', page: 15 },
    { name: 'Project E', keys: 193, status: 'planned', bucket: 'planned', market: 'Miami, FL', submarket: 'Miami Beach', expected_open: '2028', doc_name: DOC, doc_id: 'doc-a', page: 15 },
  ],
  pipeline_filter: null,
  reason: null,
  detail: null,
};

describe('SupplyPipeline — the hotel table fits its card at every width', () => {
  it('header cells and every row\'s cells are cells of ONE grid container (review-9 important A), with no fixed pixel minimum but the name floor', () => {
    render(<SupplyPipeline compKeyCount={344} supply={SUPPLY} />);
    const list = screen.getByTestId('pipeline-hotels');
    const table = within(list).getByTestId('pipeline-hotel-table');
    expect(table.style.display).toBe('grid');
    expect(table.style.gridTemplateColumns).toBe(PIPELINE_TABLE_COLUMNS);

    const header = within(table).getByTestId('pipeline-hotel-header');
    const headerCells = Array.from(header.children) as HTMLElement[];
    expect(headerCells.map((c) => c.textContent)).toEqual(['Pipeline hotel', 'Keys', 'Status', 'Opens']);

    const rows = within(table).getAllByTestId('pipeline-hotel');
    expect(rows).toHaveLength(3);
    // The header and each row are `display: contents` wrappers — not grids of
    // their own — so their cells are laid out by the ONE grid above them.
    for (const el of [header, ...rows]) {
      expect(el.parentElement).toBe(table);
      expect(el.style.display).toBe('contents');
      expect(el.style.gridTemplateColumns).toBe('');
      expect(el.children).toHaveLength(4);
      for (const cell of Array.from(el.children) as HTMLElement[]) expect(cell.style.minWidth).toMatch(/^0(px)?$/);
    }
    // Review 10 (nit D): no column gap on the grid — a gap would dash the per-cell
    // hairline; the spacing is paddingRight on every cell but the last.
    expect(table.style.columnGap).toBe('');
    expect(table.style.gap).toBe('');
    for (const el of [header, ...rows]) {
      const cells = Array.from(el.children) as HTMLElement[];
      for (const c of cells.slice(0, 3)) expect(c.style.paddingRight).toBe('8px');
      expect(['', '0px']).toContain(cells[3].style.paddingRight);
    }
    // Review 10 (nit E): every row cell is a flex box centred on the cross axis — the
    // name cell too; its ellipsis lives on an inner span, so a wrapped Status never
    // leaves the name sitting at the top.
    for (const row of rows) {
      for (const c of Array.from(row.children) as HTMLElement[]) {
        expect(c.style.display).toBe('flex');
        expect(c.style.alignItems).toBe('center');
      }
      const name = within(row).getByTestId('pipeline-hotel-name');
      expect(name.parentElement).toBe(row.children[0]);
      expect(name.style.overflow).toBe('hidden');
      expect(name.style.textOverflow).toBe('ellipsis');
      expect(name.style.whiteSpace).toBe('nowrap');
    }
    // No other grid container inside the table: one template, resolved once.
    const nestedGrids = Array.from(table.querySelectorAll<HTMLElement>('*')).filter((el) => el.style.display === 'grid');
    expect(nestedGrids).toHaveLength(0);
    // 4 header cells + 4 × 3 row cells all sit under the one grid.
    expect(table.querySelectorAll('[data-testid="pipeline-hotel-header"] > *, [data-testid="pipeline-hotel"] > *')).toHaveLength(16);

    // The only pixels the template reserves are the name column's 80px floor
    // (review nit 7: with no floor the name collapsed to 0px at ~364px beside
    // wide Keys / Opens text); 80 + gaps fits the narrowest card.
    const tracks = PIPELINE_TABLE_COLUMNS.trim().split(/\s+/);
    expect(tracks).toHaveLength(4);
    expect(tracks[0]).toBe('minmax(80px,2fr)');
    expect(tracks.slice(1).join(' ')).not.toMatch(/\d+px/);
    expect(tracks[1]).toBe('auto');
    expect(tracks[3]).toBe('auto');

    // The Opens column renders its content (it was the clipped one).
    expect(within(rows[0]).getByText('Q3 2027')).toBeInTheDocument();
    expect(within(rows[2]).getByText('2028')).toBeInTheDocument();
  });

  it('a long Opens value wraps inside its cell instead of widening the table past the card', () => {
    const long = 'Q4 2027 (estimated, per developer)';
    render(
      <SupplyPipeline
        compKeyCount={344}
        supply={{ ...SUPPLY, pipeline_hotels: [{ ...SUPPLY.pipeline_hotels![0], expected_open: long }] }}
      />,
    );
    const row = screen.getByTestId('pipeline-hotel');
    const opens = within(row).getByText(long);
    expect(opens.style.whiteSpace).not.toBe('nowrap');
    expect(opens.style.overflowWrap).toBe('anywhere');
    // The name keeps its ellipsis (on the inner span, review 10) and its floor-bearing track (on the one grid, review 9).
    const name = within(row).getByTestId('pipeline-hotel-name');
    expect(name.style.textOverflow).toBe('ellipsis');
    expect(screen.getByTestId('pipeline-hotel-table').style.gridTemplateColumns.split(/\s+/)[0]).toBe('minmax(80px,2fr)');
  });
});
