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

/** One chip: which check, its wording, and its help sentence. ``unknown``
 *  stands for every failed check this build has no wording for. */
export interface MissingPassMarker {
  pass: FailedPass | 'unknown';
  label: string;
  help: string;
}

/** Help for a check that belongs to this document: re-running the document
 *  re-runs the check. */
export const MISSING_PASS_HELP =
  'This check failed when the document was processed. Re-run extraction on this document to try again.';

/** Help for the critic. It is a deal-level review: the worker clears the
 *  marker from every document of the deal the next time the review runs
 *  without failing, whichever document triggered it. */
export const MISSING_CRITIC_HELP =
  'The deal-level review failed when this document was processed. It clears the next time the review runs successfully, for example after re-running extraction on any document.';

/** Wording for a failed check this build does not know by name (a newer
 *  worker). The raw name is never shown. */
export const UNKNOWN_MISSING_PASS_LABEL = 'A processing check is missing';

/** The marker's wording per check, in the order the chips are shown. */
export const MISSING_PASS_LABELS: ReadonlyArray<MissingPassMarker> = [
  { pass: 'usali_score', label: 'USALI score missing', help: MISSING_PASS_HELP },
  { pass: 'critic_report', label: 'Critic review missing', help: MISSING_CRITIC_HELP },
  { pass: 'verification_report', label: 'Verification report missing', help: MISSING_PASS_HELP },
  { pass: 'report_as_of', label: 'Report date missing', help: MISSING_PASS_HELP },
];

/** The markers to show for a worker ``failed_passes`` list.
 *
 *  A name this build has no wording for is NOT dropped: the worker says a
 *  check failed, and hiding that would make the document look clean again.
 *  All such names share one generic chip, shown last. */
export function missingPassLabels(
  failedPasses: ReadonlyArray<unknown> | null | undefined,
): MissingPassMarker[] {
  if (!Array.isArray(failedPasses) || failedPasses.length === 0) return [];
  const failed = new Set<unknown>(failedPasses);
  const known = MISSING_PASS_LABELS.filter((m) => failed.has(m.pass));
  const knownNames = new Set<unknown>(MISSING_PASS_LABELS.map((m) => m.pass));
  const hasUnknown = failedPasses.some((name) => !knownNames.has(name));
  return hasUnknown
    ? [...known, { pass: 'unknown', label: UNKNOWN_MISSING_PASS_LABEL, help: MISSING_PASS_HELP }]
    : known;
}
