import { describe, expect, it } from 'vitest';
import { failureMessage, failureReason, statedReason } from '../requestFailure';

const t = (key: string) => key;
const answered = (status: number, data: unknown = {}) =>
  Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data } });

describe('failureReason', () => {
  it.each([
    [answered(401), 'not_allowed'], [answered(403), 'not_allowed'], [answered(404), 'not_found'],
    [answered(409), 'conflict'], [answered(400), 'invalid'], [answered(422), 'invalid'],
    [answered(408), 'timeout'], [answered(504), 'timeout'], [answered(500), 'unavailable'], [answered(502), 'unavailable'],
    [answered(418), 'unknown'],
    [Object.assign(new Error('timeout of 30000ms exceeded'), { code: 'ECONNABORTED' }), 'timeout'],
    [Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' }), 'offline'],
    [Object.assign(new Error('Network Error'), { request: {} }), 'offline'],
    [new Error('x is not a function'), 'unknown'], [null, 'unknown'], ['boom', 'unknown'],
  ])('%s', (error, reason) => {
    expect(failureReason(error)).toBe(reason);
  });
});

describe('failureMessage', () => {
  it('says what failed and why, in translated sentences', () => {
    expect(failureMessage(t, answered(502), 'Deleting failed')).toBe('Deleting failed. failure.unavailable');
    expect(failureMessage(t, answered(404), 'Use retry.')).toBe('Use retry. failure.not_found');
  });

  it('never shows the text of the response or of the error', () => {
    const leaky = answered(500, { error: 'KeyError in entity-manager', detail: 'Traceback (most recent call last)' });
    const shown = [failureMessage(t, leaky, 'Saving failed'), failureMessage(t, leaky, 'Saving failed', { withStatedReason: true }),
      failureMessage(t, answered(422, { error: 'location cannot be removed' }), 'Saving failed')].join(' ');
    expect(shown).not.toMatch(/KeyError|entity-manager|Traceback|status code|location cannot/);
  });

  it('shows the reason of a refusal only where the screen asks for it', () => {
    const refused = answered(422, { error: 'A parcel keeps its geometry' });
    expect(failureMessage(t, refused, 'Saving failed', { withStatedReason: true })).toBe('Saving failed. A parcel keeps its geometry');
    expect(failureMessage(t, answered(409, { detail: 'Name already in use' }), 'Saving failed', { withStatedReason: true }))
      .toBe('Saving failed. Name already in use');
  });

  it('can limit the reason of the server to a conflict', () => {
    const only = { withStatedReason: 'conflict' as const };
    expect(failureMessage(t, answered(409, { error: 'Already suspended' }), 'Suspending failed', only)).toBe('Suspending failed. Already suspended');
    expect(failureMessage(t, answered(422, { error: 'Internal words' }), 'Suspending failed', only)).not.toMatch(/Internal words/);
  });

  it('puts a sentence of the page in place of an invalid request where the server must not speak', () => {
    const fixed = { whenInvalid: 'The credentials were rejected.' };
    expect(failureMessage(t, answered(400, { error: 'secret abc refused' }), 'Saving failed', fixed)).toBe('Saving failed. The credentials were rejected.');
    expect(failureMessage(t, answered(422, { detail: 'secret abc refused' }), 'Saving failed', fixed)).toBe('Saving failed. The credentials were rejected.');
    expect(failureMessage(t, answered(500, { error: 'secret abc refused' }), 'Saving failed', fixed)).not.toMatch(/rejected|secret abc/);
    expect(failureMessage(t, answered(409, { error: 'secret abc refused' }), 'Saving failed', fixed)).not.toMatch(/rejected|secret abc/);
    const taken = { whenConflict: 'That name is already in use.' };
    expect(failureMessage(t, answered(409, { error: 'Service name already exists' }), 'Saving failed', taken)).toBe('Saving failed. That name is already in use.');
    expect(failureMessage(t, answered(400, { error: 'x' }), 'Saving failed', taken)).not.toMatch(/already in use/);
  });
});

describe('statedReason', () => {
  it('is null for anything that is not a short sentence of a refusal', () => {
    expect(statedReason(answered(422, { detail: [{ loc: ['body', 'name'], msg: 'field required' }] }))).toBeNull();
    expect(statedReason(answered(422, { error: 'x'.repeat(201) }))).toBeNull();
    expect(statedReason(answered(422, '<html>Bad Gateway</html>'))).toBeNull();
    expect(statedReason(answered(422, { error: '<html><body>Bad Request</body></html>' }))).toBeNull();
    expect(statedReason(answered(400, { detail: 'Invalid <script>alert(1)</script>' }))).toBeNull();
    expect(statedReason(answered(404, { error: 'No such entity' }))).toBeNull();
    expect(statedReason(answered(502, { error: 'IoT Agent unreachable' }))).toBeNull();
  });
});
