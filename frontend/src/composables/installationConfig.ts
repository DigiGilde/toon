/**
 * The settings of this installation, from `GET /config`: one module-level
 * cache, because they are the same for every member and on every page.
 */
import { installationConfig } from '@/api/toon';
import type { InstallationConfig } from '@/api/types';

let fetchPromise: Promise<InstallationConfig> | null = null;

/** The settings, from cache once they are in. A failed read is not kept, so the next call tries again. */
export function fetchInstallationConfig(): Promise<InstallationConfig> {
  fetchPromise ??= installationConfig().catch((error: unknown) => {
    fetchPromise = null;
    throw error;
  });
  return fetchPromise;
}

/** For tests only: forces a fresh fetch on the next call. */
export function _resetInstallationConfigCache(): void {
  fetchPromise = null;
}
