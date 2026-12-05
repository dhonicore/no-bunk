import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../lib/auth', () => ({
  getAccessToken: () => 'test-token',
}));

import { ApiError, fetchHome, recordAttendance } from '../lib/api';

const originalFetch = globalThis.fetch;

function jsonResponse(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

afterEach(() => {
  globalThis.fetch = originalFetch;
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('API client deadlines and retries', () => {
  it('retries a transient GET failure and succeeds', async () => {
    vi.useFakeTimers();
    const fetchSpy = vi.fn()
      .mockResolvedValueOnce(jsonResponse(503, { detail: 'unavailable' }))
      .mockResolvedValueOnce(jsonResponse(200, { dashboard: {} }));
    globalThis.fetch = fetchSpy as unknown as typeof fetch;

    const promise = fetchHome();
    await vi.advanceTimersByTimeAsync(2000);
    await expect(promise).resolves.toEqual({ dashboard: {} });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it('does not retry authentication failures', async () => {
    const fetchSpy = vi.fn().mockResolvedValue(jsonResponse(401, { detail: 'no' }));
    globalThis.fetch = fetchSpy as unknown as typeof fetch;

    await expect(fetchHome()).rejects.toMatchObject({ status: 401, ambiguous: false });
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it('respects Retry-After before retrying a GET', async () => {
    vi.useFakeTimers();
    const fetchSpy = vi.fn()
      .mockResolvedValueOnce(jsonResponse(429, { detail: 'slow down' }, { 'Retry-After': '1' }))
      .mockResolvedValueOnce(jsonResponse(200, { dashboard: {} }));
    globalThis.fetch = fetchSpy as unknown as typeof fetch;

    const promise = fetchHome();
    await vi.advanceTimersByTimeAsync(500);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(700);
    await expect(promise).resolves.toEqual({ dashboard: {} });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it('never retries an attendance mutation and marks 5xx as ambiguous', async () => {
    const fetchSpy = vi.fn().mockResolvedValue(jsonResponse(503, { detail: 'unavailable' }));
    globalThis.fetch = fetchSpy as unknown as typeof fetch;

    await expect(
      recordAttendance('subject-1', '2026-11-30', 'present'),
    ).rejects.toMatchObject({ status: 503, ambiguous: true });
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it('treats a lost mutation response as ambiguous', async () => {
    const fetchSpy = vi.fn().mockRejectedValue(new TypeError('network down'));
    globalThis.fetch = fetchSpy as unknown as typeof fetch;

    await expect(
      recordAttendance('subject-1', '2026-11-30', 'present'),
    ).rejects.toMatchObject({ status: 0, ambiguous: true });
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it('aborts a mutation at the client deadline without retrying', async () => {
    vi.useFakeTimers();
    const fetchSpy = vi.fn((_url: string, init?: RequestInit) => {
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => {
          reject(new DOMException('Aborted', 'AbortError'));
        });
      });
    });
    globalThis.fetch = fetchSpy as unknown as typeof fetch;

    const promise = recordAttendance('subject-1', '2026-11-30', 'present');
    const expectation = expect(promise).rejects.toMatchObject({
      status: 0,
      ambiguous: true,
    });
    await vi.advanceTimersByTimeAsync(16000);
    await expectation;
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it('keeps the ApiError status contract for callers', () => {
    const err = new ApiError(409, '{"detail":"x"}');
    expect(err.status).toBe(409);
    expect(err.ambiguous).toBe(false);
  });
});
