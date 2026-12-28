import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { acceptedChanges, ApiError, errorText, request, sendJson, signedOutRefusals } from './client';
import { _setLocaleForTest } from '../i18n';

let calls: Array<{ url: string; init: RequestInit }>;

function ok(body: unknown = {}): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'content-type': 'application/json' },
  });
}

beforeEach(() => {
  calls = [];
  vi.stubGlobal('fetch', (url: string, init: RequestInit) => {
    calls.push({ url, init });
    return Promise.resolve(ok());
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function headersOf(index = 0): Headers {
  return new Headers(calls[index]!.init.headers);
}

describe('Accept-Language', () => {
  afterEach(() => {
    _setLocaleForTest('nl');
  });

  it('asks the API for the language the interface is in', async () => {
    _setLocaleForTest('nl');
    await request('/-/api/me');

    expect(headersOf().get('Accept-Language')).toBe('nl');
  });

  it('follows a change of language, so a refusal comes back in the language on screen', async () => {
    _setLocaleForTest('en');
    await request('/-/api/me');

    expect(headersOf().get('Accept-Language')).toBe('en');
  });

  it('asks for it on a mutation too, beside the CSRF header', async () => {
    _setLocaleForTest('nl');
    await request('/-/api/groups', { method: 'POST', body: '{}' });

    expect(headersOf().get('Accept-Language')).toBe('nl');
  });

  it('does not lose the headers the caller passed in', async () => {
    _setLocaleForTest('nl');
    await request('/-/api/me', { headers: { 'Content-Type': 'application/json' } });

    expect(headersOf().get('Content-Type')).toBe('application/json');
    expect(headersOf().get('Accept-Language')).toBe('nl');
  });
});

describe('CSRF header', () => {
  afterEach(() => {
    // __Host- cookies require an explicit Secure (and Path=/, no Domain).
    document.cookie = '__Host-toon-csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/; secure';
  });

  it('sends no CSRF header when there is no cookie to double-submit', async () => {
    await request('/-/api/groups', { method: 'POST', body: '{}' });

    expect(headersOf().get('X-CSRF-Token')).toBeNull();
  });
});

describe('error responses', () => {
  it('fills in defaults for a problem+json body missing optional fields', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({}), {
          status: 500,
          statusText: 'Server Error',
          headers: { 'content-type': 'application/problem+json' },
        }),
      ),
    );

    const error = (await request('/-/api/sites/x').catch((e: unknown) => e)) as ApiError;

    expect(error.problem).toEqual({
      type: 'about:blank',
      title: 'Server Error',
      status: 500,
      detail: undefined,
      code: undefined,
    });
  });

  it('builds a generic problem from a non-problem+json error response', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response('Internal Server Error', {
          status: 500,
          statusText: 'Internal Server Error',
          headers: { 'content-type': 'text/plain' },
        }),
      ),
    );

    const error = (await request('/-/api/sites/x').catch((e: unknown) => e)) as ApiError;

    expect(error.problem).toEqual({
      type: 'about:blank',
      title: 'Internal Server Error',
      status: 500,
    });
  });

  it('treats a response without a content-type header as non-problem+json', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response(null, { status: 500, statusText: 'Server Error' })),
    );

    const error = (await request('/-/api/sites/x').catch((e: unknown) => e)) as ApiError;

    expect(error.problem).toEqual({ type: 'about:blank', title: 'Server Error', status: 500 });
  });

  it('falls back to a generic title when the response has none', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response('', {
          status: 500,
          statusText: '',
        }),
      ),
    );

    const error = (await request('/-/api/sites/x').catch((e: unknown) => e)) as ApiError;

    expect(error.problem.title).not.toBe('');
  });
});

describe('response bodies', () => {
  it('returns undefined for a 204 No Content, without reading a body', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 204 })));

    const result = await request('/-/api/sites/x', { method: 'DELETE' });

    expect(result).toBeUndefined();
  });

  it('parses the JSON body for an ordinary 2xx response', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ id: '1' }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        }),
      ),
    );

    const result = await request<{ id: string }>('/-/api/sites/x');

    expect(result).toEqual({ id: '1' });
  });
});

describe('sendJson', () => {
  it('sends the body as JSON with the method asked for', async () => {
    await sendJson('PUT', '/-/api/thing', { name: 'x' });

    expect(calls[0]!.url).toBe('/-/api/thing');
    expect(calls[0]!.init.method).toBe('PUT');
    expect(calls[0]!.init.body).toBe('{"name":"x"}');
    expect(headersOf().get('content-type')).toBe('application/json');
  });
});

describe('errorText', () => {
  it('prefers the detail of the problem, then its title', () => {
    const detailed = new ApiError({ type: 'about:blank', title: 'Titel', status: 422, detail: 'Reden' });
    const bare = new ApiError({ type: 'about:blank', title: 'Titel', status: 500 });

    expect(errorText(detailed, 'terugval')).toBe('Reden');
    expect(errorText(bare, 'terugval')).toBe('Titel');
  });

  it('uses the fallback for anything that is not an ApiError', () => {
    expect(errorText(new TypeError('network down'), 'terugval')).toBe('terugval');
  });
});

describe('an accepted change', () => {
  it.each([
    ['POST', 1],
    ['GET', 0],
  ])('a %s that goes through counts %i', async (method, counted) => {
    const before = acceptedChanges.value;
    await request('/-/api/groups', { method });

    expect(acceptedChanges.value - before).toBe(counted);
  });

  it('does not count when it is refused', async () => {
    vi.stubGlobal('fetch', () => Promise.resolve(new Response('', { status: 500 })));
    const before = acceptedChanges.value;
    await request('/-/api/groups', { method: 'POST' }).catch(() => undefined);

    expect(acceptedChanges.value).toBe(before);
  });
});

describe('a request without a session', () => {
  async function refused(method: string, path: string, status = 401): Promise<{ error: ApiError; counted: number }> {
    vi.stubGlobal('fetch', () =>
      Promise.resolve(
        new Response(JSON.stringify({ title: 'Nee', detail: 'Geen bearer-token.', status, code: 'NEE' }), {
          status,
          headers: { 'content-type': 'application/problem+json' },
        }),
      ),
    );
    const before = signedOutRefusals.value;
    const error = await request(path, { method }).catch((f: unknown) => f as ApiError);
    return { error: error as ApiError, counted: signedOutRefusals.value - before };
  }

  it('counts for a change, so the notice offers the login', async () => {
    const { error, counted } = await refused('POST', '/-/api/groups');

    expect(counted).toBe(1);
    expect(error.noticed).toBe(true);
  });

  it('says to sign in again, in the words of the interface, and keeps the code', async () => {
    const { error } = await refused('GET', '/-/api/groups');

    expect(errorText(error, '')).toBe('Je bent niet meer ingelogd. Log opnieuw in en probeer het nog eens.');
    expect(error.problem.title).toBe('Je bent niet meer ingelogd');
    expect(error.problem.code).toBe('NEE');
  });

  it.each([
    ['a failed read, which the page tells itself', 'GET', '/-/api/groups', 401],
    ['linking a device, which has a login of its own', 'POST', '/-/api/cli/device-authorizations/approve', 401],
    ['a refusal of another kind', 'POST', '/-/api/groups', 403],
  ])('does not count for %s', async (_name, method, path, status) => {
    const { error, counted } = await refused(method, path, status);

    expect(counted).toBe(0);
    expect(error.noticed).toBe(false);
  });
});
