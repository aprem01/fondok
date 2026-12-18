/**
 * missingPasses — FON-77: which post-extraction checks FAILED on a document.
 *
 * After a document is extracted the worker runs four additive checks on it:
 * the verification report, the critic review, the USALI score and the report
 * date. None of them can fail the upload, so until now a document whose USALI
 * scoring crashed looked exactly like one where everything landed.
 *
 * The worker lists the failed ones on the document (``failed_passes``). It
 * lists a check ONLY when it raised: a check that ran and had nothing to
 * write (a document that states no date, a document type USALI does not
 * apply to) is not listed, a check that has not run yet is not listed, and a
 * document processed before the worker kept this record carries no list at
 * all. So an empty or absent list means "nothing known to be missing", and
 * this module never infers a failure from a blank value.
 *
 * Kept free of React so the wording is unit-testable.
 */

export type FailedPass = 'usali_score' | 'critic_report' | 'verification_report' | 'report_as_of';

/** The marker's wording per check, in the order the chips are shown. */
export const MISSING_PASS_LABELS: ReadonlyArray<{ pass: FailedPass; label: string }> = [
  { pass: 'usali_score', label: 'USALI score missing' },
  { pass: 'critic_report', label: 'Critic review missing' },
  { pass: 'verification_report', label: 'Verification report missing' },
  { pass: 'report_as_of', label: 'Report date missing' },
];

/** Tooltip / secondary line under the marker. */
export const MISSING_PASS_HELP =
  'This check failed when the document was processed. Re-run extraction on this document to try again.';

/** The markers to show for a worker ``failed_passes`` list. A name this
 *  build has no wording for is skipped (never an invented label). */
export function missingPassLabels(
  failedPasses: ReadonlyArray<string> | null | undefined,
): { pass: FailedPass; label: string }[] {
  if (!Array.isArray(failedPasses) || failedPasses.length === 0) return [];
  const failed = new Set(failedPasses);
  return MISSING_PASS_LABELS.filter((m) => failed.has(m.pass));
}
