import { inject, type ComputedRef, type InjectionKey, type Ref } from 'vue';

import type { Site, SiteDetail } from '@/api/types';

/**
 * The site a site page shows and the group it is in, fetched once by the page
 * and handed to its tabs. Tabs only render once both exist, so neither is ever
 * null here.
 */
export interface SiteGroup {
  detail: Ref<SiteDetail>;
  site: ComputedRef<Site>;
}

export const SITE_GROUP: InjectionKey<SiteGroup> = Symbol('site-group');

export function useSiteGroup(): SiteGroup {
  const siteGroup = inject(SITE_GROUP);
  if (!siteGroup) throw new Error('useSiteGroup needs a site page around it');
  return siteGroup;
}
