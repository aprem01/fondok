/**
 * FON-77 — a document that lost a post-extraction check says so.
 *
 * The worker lists the checks that FAILED on a document (`failed_passes`);
 * the Data Room shows one persistent chip per failed check, on the row and
 * in the document's detail view, and the chip is the row's own "Re-run
 * extraction" action.
 *
 *  • wording is exact: "USALI score missing", "Critic review missing",
 *    "Verification report missing", "Report date missing";
 *  • a clean document, and a document from before the worker kept this
 *    record (no `failed_passes` at all), show NO marker, including when
 *    their USALI score and report date are blank: blank is not failed.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, cleanup, fireEvent, screen, within } from '@testing-library/react';
import React from 'react';

vi.mock('next/navigation', () => ({
  useParams: () => ({ id: 'deal-uuid-1' }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => ({ get: () => null }),
}));
vi.mock('@/lib/api', () => ({
  isWorkerConnected: () => true,
  workerUrl: () => 'http://worker.test',
  api: { documents: {
    downloadUrlSigned: vi.fn(), download: vi.fn(), reviewField: vi.fn(),
    reclassify: vi.fn(), acceptClassification: vi.fn(), acceptYear: vi.fn(),
  } },
}));

type Doc = {
  id: string; filename: string; doc_type: string; status: string;
  uploaded_at: string; size_bytes: number;
  failed_passes?: string[] | null; usali_score?: number | null; report_as_of?: string | null;
};
const doc = (id: string, over: Partial<Doc> = {}): Doc => ({
  id, filename: `${id}.pdf`, doc_type: 'T12', status: 'EXTRACTED',
  uploaded_at: '2026-01-01T00:00:00Z', size_bytes: 10, ...over,
});
const docsState: { documents: Doc[] } = { documents: [] };
const reextract = vi.fn();
vi.mock('@/lib/hooks/useDocuments', () => ({
  useDocuments: () => ({
    documents: docsState.documents, settled: true, loading: false,
    uploading: false, upload: vi.fn(), extractions: {}, error: null,
    refresh: vi.fn(), refreshExtraction: vi.fn().mockResolvedValue(undefined),
    reextract,
  }),
}));
vi.mock('@/lib/hooks/useEngineRun', () => ({ useEngineRun: () => ({ status: 'idle', run: vi.fn(), complete: false }) }));
vi.mock('@/lib/hooks/useEngineOutputs', () => ({ useEngineOutputs: () => ({ outputs: null }) }));
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ toast: vi.fn() }) }));
vi.mock('@/lib/auth', () => ({ useCurrentRole: () => 'org:member' }));
vi.mock('@/components/project/pl/GroundedWorksheet', () => ({ WORKSHEET_ROWS: [] }));
vi.mock('@/components/project/validation/GapChipsStrip', () => ({ GapChipsStrip: () => null }));
vi.mock('@/components/help/CoachMark', () => ({ CoachMark: ({ children }: { children: React.ReactNode }) => <>{children}</> }));

import DataRoomTab from '@/components/project/DataRoomTab';
import { MissingPassChips } from '@/components/project/validation/MissingPassChips';
import { MISSING_CRITIC_HELP, MISSING_PASS_HELP, missingPassLabels } from '@/lib/missingPasses';

afterEach(() => {
  cleanup();
  reextract.mockReset();
});

const HELP =
  'This check failed when the document was processed. Re-run extraction on this document to try again.';
const CRITIC_HELP =
  'The deal-level review failed when this document was processed. It clears the next time the review runs successfully, for example after re-running extraction on any document.';
const GENERIC = 'A processing check is missing';
const ALL = ['verification_report', 'critic_report', 'usali_score', 'report_as_of'];

describe('missingPassLabels — wording', () => {
  it('names each failed check in plain words, in a fixed order', () => {
    expect(missingPassLabels(ALL).map((m) => m.label)).toEqual([
      'USALI score missing',
      'Critic review missing',
      'Verification report missing',
      'Report date missing',
    ]);
    expect(missingPassLabels(['report_as_of']).map((m) => m.label)).toEqual(['Report date missing']);
  });

  it('shows nothing for a clean or legacy document, and never invents a label', () => {
    expect(missingPassLabels([])).toEqual([]);
    expect(missingPassLabels(null)).toEqual([]);
    expect(missingPassLabels(undefined)).toEqual([]);
  });

  it('a failed check this build cannot name gets ONE generic chip, never the raw name', () => {
    expect(missingPassLabels(['some_future_pass'])).toEqual([
      { pass: 'unknown', label: GENERIC, help: HELP },
    ]);
    // several unknown names still make one chip, after the known ones
    expect(
      missingPassLabels(['future_a', 'report_as_of', 'future_b', 42]).map((m) => m.label),
    ).toEqual(['Report date missing', GENERIC]);
    expect(missingPassLabels(ALL).map((m) => m.pass)).not.toContain('unknown');
  });

  it('the critic chip has its own help; the other three keep the document help', () => {
    const help = Object.fromEntries(missingPassLabels(ALL).map((m) => [m.pass, m.help]));
    expect(help).toEqual({
      usali_score: HELP,
      critic_report: CRITIC_HELP,
      verification_report: HELP,
      report_as_of: HELP,
    });
    expect(MISSING_CRITIC_HELP).toBe(CRITIC_HELP);
  });

  it('the help sentence is exact and has no em dash', () => {
    expect(MISSING_PASS_HELP).toBe(HELP);
    for (const text of [HELP, CRITIC_HELP, GENERIC, ...missingPassLabels(ALL).map((m) => m.label)]) {
      expect(text).not.toMatch(/[—–]/);
    }
  });
});

describe('Data Room row — missing-check marker', () => {
  it('marks a document whose checks failed, by name, with the help as tooltip', () => {
    docsState.documents = [doc('bad', { failed_passes: ['usali_score', 'report_as_of'] })];
    render(<DataRoomTab projectId="deal-uuid-1" />);
    const marker = screen.getByTestId('missing-passes');
    expect(within(marker).getByText('USALI score missing')).toBeInTheDocument();
    expect(within(marker).getByText('Report date missing')).toBeInTheDocument();
    expect(within(marker).queryByText('Critic review missing')).toBeNull();
    expect(within(marker).queryByText('Verification report missing')).toBeNull();
    expect(screen.getByTestId('missing-pass-usali_score').getAttribute('title')).toBe(HELP);
  });

  it('a critic-only marker does not tell the analyst to re-extract this document', () => {
    docsState.documents = [doc('bad', { failed_passes: ['critic_report', 'usali_score'] })];
    render(<DataRoomTab projectId="deal-uuid-1" />);
    const critic = screen.getByTestId('missing-pass-critic_report');
    expect(critic.getAttribute('title')).toBe(CRITIC_HELP);
    expect(critic.getAttribute('aria-label')).toBe(`Critic review missing for bad.pdf. ${CRITIC_HELP}`);
    const usali = screen.getByTestId('missing-pass-usali_score');
    expect(usali.getAttribute('title')).toBe(HELP);
    expect(usali.getAttribute('aria-label')).toBe(`USALI score missing for bad.pdf. ${HELP}`);
  });

  it('a check the web cannot name still marks the document, without the raw name', () => {
    docsState.documents = [doc('bad', { failed_passes: ['brand_new_pass', 'another_new_pass'] })];
    render(<DataRoomTab projectId="deal-uuid-1" />);
    const marker = screen.getByTestId('missing-passes');
    expect(marker.textContent).toBe(GENERIC);
    expect(screen.getAllByTestId('missing-pass-unknown')).toHaveLength(1);
    expect(screen.getByTestId('missing-pass-unknown').getAttribute('title')).toBe(HELP);
    expect(document.body.innerHTML).not.toMatch(/brand_new_pass|another_new_pass/);
  });

  it('shows all four when all four failed', () => {
    docsState.documents = [doc('bad', { failed_passes: ALL })];
    render(<DataRoomTab projectId="deal-uuid-1" />);
    for (const label of [
      'USALI score missing', 'Critic review missing',
      'Verification report missing', 'Report date missing',
    ]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
  });

  it('shows no marker for a clean document or one from before the record existed', () => {
    docsState.documents = [
      // clean: the worker says nothing failed
      doc('clean', { failed_passes: [], usali_score: 91, report_as_of: '2025-05-31' }),
      // legacy: no list at all, and blank score + date. Blank is not failed.
      doc('legacy', { usali_score: null, report_as_of: null }),
      doc('nulled', { failed_passes: null }),
    ];
    render(<DataRoomTab projectId="deal-uuid-1" />);
    expect(screen.getByRole('button', { name: 'Re-run extraction for legacy.pdf' })).toBeInTheDocument();
    expect(screen.queryByTestId('missing-passes')).toBeNull();
    expect(screen.queryByText(/ missing$/)).toBeNull();
  });

  it('only the affected document carries the marker', () => {
    docsState.documents = [doc('ok', { failed_passes: [] }), doc('bad', { failed_passes: ['critic_report'] })];
    render(<DataRoomTab projectId="deal-uuid-1" />);
    const markers = screen.getAllByTestId('missing-passes');
    expect(markers).toHaveLength(1);
    const row = markers[0].closest('li');
    expect(row?.textContent).toContain('bad.pdf');
    expect(row?.textContent).not.toContain('ok.pdf');
  });

  it('the chip is the existing re-run action for that document', () => {
    docsState.documents = [doc('ok'), doc('bad', { failed_passes: ['verification_report'] })];
    render(<DataRoomTab projectId="deal-uuid-1" />);
    fireEvent.click(screen.getByTestId('missing-pass-verification_report'));
    expect(reextract).not.toHaveBeenCalled(); // same confirm step first
    expect(screen.getByTestId('reextract-confirm').textContent).toMatch(/bad\.pdf will be extracted again/);
  });

  it('stays visible, but is not a button, while the document is processing', () => {
    docsState.documents = [doc('bad', { status: 'EXTRACTING', failed_passes: ['usali_score'] })];
    render(<DataRoomTab projectId="deal-uuid-1" />);
    const chip = screen.getByTestId('missing-pass-usali_score');
    expect(chip.tagName).toBe('SPAN');
    expect(chip.textContent).toBe('USALI score missing');
  });
});

describe('MissingPassChips — detail view', () => {
  it('the Data Room detail view of a document carries the marker and the help line', () => {
    docsState.documents = [doc('om', { doc_type: 'OM', failed_passes: ['critic_report', 'report_as_of'] })];
    render(<DataRoomTab projectId="deal-uuid-1" />);
    expect(screen.queryByTestId('missing-passes-help')).toBeNull(); // row: tooltip only
    fireEvent.click(screen.getByRole('button', { name: 'View data' }));
    expect(screen.getByText('← Back')).toBeInTheDocument();
    const marker = screen.getByTestId('missing-passes');
    expect(within(marker).getByText('Critic review missing')).toBeInTheDocument();
    expect(within(marker).getByText('Report date missing')).toBeInTheDocument();
    // one line per distinct help sentence among the chips shown
    expect(screen.getAllByTestId('missing-passes-help').map((n) => n.textContent)).toEqual([
      CRITIC_HELP,
      HELP,
    ]);
  });

  it('the detail view of a clean document shows no marker', () => {
    docsState.documents = [doc('om', { doc_type: 'OM' })];
    render(<DataRoomTab projectId="deal-uuid-1" />);
    fireEvent.click(screen.getByRole('button', { name: 'View data' }));
    expect(screen.getByText('← Back')).toBeInTheDocument();
    expect(screen.queryByTestId('missing-passes')).toBeNull();
  });

  it('prints the help sentence under the chips', () => {
    render(<MissingPassChips failedPasses={['critic_report']} docName="om.pdf" showHelp />);
    expect(screen.getByText('Critic review missing')).toBeInTheDocument();
    expect(screen.getByTestId('missing-passes-help').textContent).toBe(CRITIC_HELP);
    cleanup();
    render(<MissingPassChips failedPasses={['usali_score', 'report_as_of', 'x']} docName="t12.pdf" showHelp />);
    expect(screen.getByText(GENERIC)).toBeInTheDocument();
    expect(screen.getByTestId('missing-passes-help').textContent).toBe(HELP);
  });

  it('renders nothing at all when nothing failed', () => {
    const { container } = render(<MissingPassChips failedPasses={[]} docName="om.pdf" showHelp />);
    expect(container.innerHTML).toBe('');
    cleanup();
    const legacy = render(<MissingPassChips failedPasses={undefined} docName="om.pdf" showHelp />);
    expect(legacy.container.innerHTML).toBe('');
  });
});
