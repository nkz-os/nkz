import { describe, expect, it } from 'vitest';
import { looksLikeEmail } from '../emailForm';

const at = (name: string, domain: string) => `${name}@${domain}`;

describe('looksLikeEmail', () => {
  it.each(['', '   ', 'user', 'user example test', at('user', ''), at('user', 'example'), at('', 'example.test'), at('us er', 'example.test'), at('user', 'exa mple.test'), at('user', 'example.'), `${at('a', 'b')}${at('', 'example.test')}`])(
    'refuses %j', (value) => { expect(looksLikeEmail(value)).toBe(false); });

  it.each([at('user', 'example.test'), ` ${at('user', 'example.test')} `, at('first.last+tag', 'sub.example.org')])(
    'accepts %j', (value) => { expect(looksLikeEmail(value)).toBe(true); });
});
