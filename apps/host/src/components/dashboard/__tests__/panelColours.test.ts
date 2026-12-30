/** The Panel's cards are painted with the theme tokens: no fixed palette colour, gradient or white text. */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const FILES = [
  'components/dashboard/MetricCard.tsx', 'components/dashboard/ParcelsOverviewCard.tsx', 'components/dashboard/WeatherStationsCard.tsx',
  'components/dashboard/LivestockCard.tsx', 'components/dashboard/EnvironmentalSensorsCard.tsx', 'components/dashboard/AgriculturalMachinesCard.tsx',
  'components/dashboard/PlanSummaryCard.tsx', 'components/dashboard/ProgressBar.tsx', 'pages/DashboardImproved.tsx',
];
const FIXED = /\b(?:bg-gradient-[a-z-]+|(?:from|via|to|bg|text|border)-(?:yellow|sky|purple|orange|emerald|blue|amber|indigo|green)-\d+|text-white(?:\/\d+)?|bg-white(?:\/\d+)?)\b/g;

describe('Panel colours', () => {
  it.each(FILES)('%s has no fixed colour', (file) => {
    const code = readFileSync(resolve(__dirname, `../../../${file}`), 'utf8');
    expect(code.match(FIXED) ?? []).toEqual([]);
  });
});
