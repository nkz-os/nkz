import { describe, expect, it } from 'vitest';
import { looksLikeEmail } from '../emailForm';

describe('looksLikeEmail', () => {
  it.each(['', '   ', 'name', 'name.domain.com', 'name@', 'name@domain', '@domain.com', 'na me@domain.com', 'name@do main.com', 'name@domain.', 'a@b@c.com'])(
    'refuses %j', (value) => { expect(looksLikeEmail(value)).toBe(false); });

  it.each(['name@domain.com', ' name@domain.com ', 'first.last+tag@sub.domain.org'])(
    'accepts %j', (value) => { expect(looksLikeEmail(value)).toBe(true); });
});
