import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

// Vitest stubs CSS imports, so read from disk. The path is anchored to
// the project root, where vitest runs from.
const richText = readFileSync(
  resolve(process.cwd(), 'node_modules/@nldd/design-system/dist/css/rich-text.css'),
  'utf8',
);

describe('Global style', () => {
  it('lets a long word in a heading break', () => {
    // An unbreakable word pushes the page at 320px into a horizontal scroll.
    // Every heading outside nldd-title sits in nldd-rich-text, whose own
    // stylesheet does this, so an upgrade that drops it fails here.
    const headings = richText.match(
      /nldd-rich-text :is\(h1, h2, h3, h4, h5, h6\) \{([^}]*)\}/,
    )?.[1];
    expect(headings).toMatch(/(^|\s)hyphens:\s*auto/);
    expect(headings).toMatch(/overflow-wrap:\s*anywhere/);
  });
});
