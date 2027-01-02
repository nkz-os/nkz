/**
 * A measured value with its decimals, written as the language writes them:
 * «3,2» in Spanish, "3.2" in English. Browsers carry no Basque number format;
 * it is written as the Spanish one.
 */
export function decimalText(value: unknown, language: string | undefined, digits = 1): string {
  const wanted = (language ?? 'en').slice(0, 2);
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString(wanted === 'eu' ? 'es' : wanted, { minimumFractionDigits: digits, maximumFractionDigits: digits, useGrouping: false })
    : '—';
}
