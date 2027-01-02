import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { makeMockBackend, MOCK_CONTENT_BASE } from '../../tests/mock-api';
import { _resetInstallationConfigCache, fetchInstallationConfig } from './installationConfig';

beforeEach(() => {
  _resetInstallationConfigCache();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('installationConfig', () => {
  it('asks for the settings only once, also for calls that overlap', async () => {
    const fetchMock = vi.fn(makeMockBackend().fetch);
    vi.stubGlobal('fetch', fetchMock);

    await Promise.all([fetchInstallationConfig(), fetchInstallationConfig()]);

    expect((await fetchInstallationConfig()).contentBaseUrl).toBe(MOCK_CONTENT_BASE);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('does not keep a failed read, so the next call tries again', async () => {
    const fetchMock = vi
      .fn(makeMockBackend().fetch)
      .mockRejectedValueOnce(new TypeError('network down'));
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchInstallationConfig()).rejects.toThrow('network down');

    expect((await fetchInstallationConfig()).contentBaseUrl).toBe(MOCK_CONTENT_BASE);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
