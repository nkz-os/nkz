import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NKZApiError, NKZClient } from '../src/api/client';
import * as sdk from '../src/index';

const answer = (status: number, body: string, type = 'application/json', statusText = '') =>
  new Response(body, { status, statusText, headers: { 'Content-Type': type } });

let fetchMock: ReturnType<typeof vi.fn>;
const client = () => new NKZClient({ baseUrl: 'https://api.example.test/api/mod' });

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

/** The host's side of a renewal: answer the client's request with success or with a lost session. */
const hostAnswers = (outcome: 'refreshed' | 'expired') => {
  // Asynchronous, as the host's Keycloak renewal is: the answer comes after the client starts listening.
  const onExpired = () => setTimeout(() => window.dispatchEvent(
    new CustomEvent(`nekazari:${outcome === 'refreshed' ? 'token:refreshed' : 'session:expired'}`)), 0);
  window.addEventListener('nekazari:token:expired', onExpired, { once: true });
  return () => window.removeEventListener('nekazari:token:expired', onExpired);
};

describe('NKZClient errors', () => {
  it('is exported from the package', () => {
    expect(sdk.NKZApiError).toBe(NKZApiError);
  });

  it('throws an NKZApiError with the status and the JSON body, and the same message as before', async () => {
    fetchMock.mockResolvedValue(answer(409, '{"error":"taken","reference":"31:1"}', 'application/json', 'Conflict'));
    const err = await client().post('/x', {}).catch((e) => e);
    expect(err).toBeInstanceOf(NKZApiError);
    expect(err).toBeInstanceOf(Error);
    expect(err.status).toBe(409);
    expect(err.body).toEqual({ error: 'taken', reference: '31:1' });
    // What every caller reading .message has always seen.
    expect(err.message).toBe('HTTP 409 Conflict: {"error":"taken","reference":"31:1"}');
  });

  it('keeps a body that is not JSON as its text', async () => {
    fetchMock.mockResolvedValue(answer(502, '<html>bad gateway</html>', 'text/html', 'Bad Gateway'));
    const err = await client().get('/x').catch((e) => e);
    expect(err.status).toBe(502);
    expect(err.body).toBe('<html>bad gateway</html>');
    expect(err.message).toBe('HTTP 502 Bad Gateway: <html>bad gateway</html>');
  });

  it('after a 401 and a renewal, sends the request once more and gives its answer', async () => {
    const stop = hostAnswers('refreshed');
    fetchMock.mockResolvedValueOnce(answer(401, '{"error":"expired"}')).mockResolvedValueOnce(answer(201, '{"id":"p-1"}'));
    await expect(client().post('/x', { a: 1 })).resolves.toEqual({ id: 'p-1' });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    stop();
  });

  it('a 401 again after the renewal is an NKZApiError 401, and it is not sent a third time', async () => {
    const stop = hostAnswers('refreshed');
    fetchMock.mockResolvedValue(answer(401, '{"error":"expired"}', 'application/json', 'Unauthorized'));
    const err = await client().post('/x', {}).catch((e) => e);
    expect(err).toBeInstanceOf(NKZApiError);
    expect(err.status).toBe(401);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    stop();
  });

  it('a session the host could not renew is an NKZApiError 401 with the same message as before', async () => {
    const stop = hostAnswers('expired');
    fetchMock.mockResolvedValue(answer(401, ''));
    const err = await client().get('/x').catch((e) => e);
    expect(err).toBeInstanceOf(NKZApiError);
    expect(err.status).toBe(401);
    expect(err.body).toBeNull();
    expect(err.message).toBe('Session expired — please log in again');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    stop();
  });

  it('a renewal nobody answers is an NKZApiError 401 too', async () => {
    vi.useFakeTimers();
    fetchMock.mockResolvedValue(answer(401, ''));
    const pending = client().get('/x').catch((e) => e);
    await vi.advanceTimersByTimeAsync(15000);
    const err = await pending;
    expect(err).toBeInstanceOf(NKZApiError);
    expect(err.status).toBe(401);
    expect(err.message).toBe('Token refresh timed out');
  });

  it('a request waiting behind a renewal that fails gets an NKZApiError 401', async () => {
    fetchMock.mockResolvedValue(answer(401, ''));
    const c = client();
    const first = c.get('/a').catch((e) => e);
    const second = c.get('/b').catch((e) => e);
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    window.dispatchEvent(new CustomEvent('nekazari:session:expired'));
    const [a, b] = await Promise.all([first, second]);
    expect(a.status).toBe(401);
    expect(b).toBeInstanceOf(NKZApiError);
    expect(b.status).toBe(401);
    expect(b.message).toBe('Session expired — token refresh failed');
  });
});
