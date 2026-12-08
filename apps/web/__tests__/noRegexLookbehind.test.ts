/**
 * Review 7 (important A) — no regex lookbehind in the web bundle.
 *
 * `(?<=…)` / `(?<!…)` cannot be downlevelled by SWC, and Next 14's
 * browserslist still includes Safari < 16.4, which fails to PARSE any chunk
 * that contains one — the whole tab goes blank, not just the one expression.
 * A sentence splitter in MarketTab.tsx shipped one (`/(?<=\.)\s+/`); this
 * test keeps the class of bug out of `apps/web/src` for good.
 */
import { describe, it, expect } from 'vitest';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';

const SRC = resolve(__dirname, '..', 'src');
const EXT = new Set(['.ts', '.tsx', '.js', '.jsx', '.mjs']);

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) {
      if (name === 'node_modules' || name === '.next') continue;
      walk(p, out);
    } else if (EXT.has(p.slice(p.lastIndexOf('.')))) {
      out.push(p);
    }
  }
  return out;
}

describe('apps/web/src carries no regex lookbehind (review-7 important A)', () => {
  const files = walk(SRC);

  it('scans the source tree', () => {
    expect(files.length).toBeGreaterThan(100);
  });

  it('no `(?<=` or `(?<!` anywhere under apps/web/src', () => {
    const hits: string[] = [];
    for (const f of files) {
      const text = readFileSync(f, 'utf8');
      const lines = text.split('\n');
      lines.forEach((line, i) => {
        if (line.includes('(?<=') || line.includes('(?<!')) hits.push(`${f.slice(SRC.length + 1)}:${i + 1}: ${line.trim()}`);
      });
    }
    expect(hits, `regex lookbehind found (Safari < 16.4 cannot parse it):\n${hits.join('\n')}`).toEqual([]);
  });
});
