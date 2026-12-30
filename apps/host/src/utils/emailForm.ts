/**
 * Whether a text has the least shape of an email address: a name, an at sign and a domain
 * with a dot, with no spaces. The server decides whether the address is acceptable; this only keeps
 * an obvious slip from being sent, now that the forms do their own checks.
 */
export const looksLikeEmail = (value: string): boolean => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim());
