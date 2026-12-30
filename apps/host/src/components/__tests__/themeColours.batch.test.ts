/** The weather widget, the agronomic panel and the sensors page are painted with the theme tokens. */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const FIXED = /\b(?:bg-gradient-[a-z-]+|(?:from|via|to|bg|text|border|ring)-(?:teal|purple|emerald|blue|sky|green|yellow|indigo)-\d+|bg-white\/\d+)\b/g;
// Official weather warning levels keep their own red and orange.
const WARNING_LEVELS = /^\s*(?:RED|ORANGE): '[^']*',?\s*$/;

describe('theme colours', () => {
  it.each(['components/WeatherWidget.tsx', 'components/WeatherAgroPanel.tsx', 'pages/Sensors.tsx'])('%s has no fixed colour', (file) => {
    const lines = readFileSync(resolve(__dirname, `../../${file}`), 'utf8').split('\n').filter(line => !WARNING_LEVELS.test(line));
    expect(lines.join('\n').match(FIXED) ?? []).toEqual([]);
  });
});
