import { mount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { defineComponent, h } from 'vue';
import { createMemoryHistory, createRouter, RouterView, type Router } from 'vue-router';

import { makeMockBackend, MOCK_CONTENT_BASE, type MockBackend } from '../../tests/mock-api';
import type { Role } from '@/api/types';
import TabDeploy from '@/components/site/TabDeploy.vue';
import FeedbackItemPage from '@/components/site/FeedbackItemPage.vue';
import TabFeedback from '@/components/site/TabFeedback.vue';
import TabOverview from '@/components/site/TabOverview.vue';
import TabPreviews from '@/components/site/TabPreviews.vue';
import TabAccess from '@/components/site/TabAccess.vue';
import TabSettings from '@/components/site/TabSettings.vue';
import TabVersions from '@/components/site/TabVersions.vue';
import {
  fireDetailEvent,
  serverErrorFetch,
  untilIdle,
} from '@/components/site/testHelpers';
import { _resetCurrentMemberCache } from '@/composables/currentMember';
import { _resetInstallationConfigCache } from '@/composables/installationConfig';
import { _resetBreadcrumbs, breadcrumbsFor } from '@/composables/breadcrumbs';
import { titleAfterNavigation } from '@/router';
import Site from './Site.vue';

let backend: MockBackend;

beforeEach(() => {
  backend = makeMockBackend();
  vi.stubGlobal('fetch', backend.fetch);
  // Module-level session cache: every test starts with a fresh /me.
  _resetCurrentMemberCache();
  _resetInstallationConfigCache();
  _resetBreadcrumbs();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const Empty = defineComponent({ render: () => h('div', { 'data-testid': 'elsewhere' }) });
const Host = defineComponent({ render: () => h(RouterView) });

// A route table of its own (the same shape as router.ts) so this test does not
// have to load the whole app router with every other page.
function makeRouter(): Router {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'overview', component: Empty },
      { path: '/:group', name: 'group', component: Empty },
      // Without group and site in the route: the page should load nothing.
      { path: '/-/los', name: 'los', component: Site },
      {
        path: '/:group/:site',
        component: Site,
        children: [
          { path: '', name: 'site-overview', component: TabOverview },
          { path: 'previews', name: 'site-previews', component: TabPreviews },
          { path: 'feedback', name: 'site-feedback', component: TabFeedback },
          {
            path: 'feedback/:item',
            name: 'site-feedback-item',
            component: FeedbackItemPage,
            meta: { tab: 'site-feedback', ownTitle: true, panelHeading: true },
          },
          { path: 'versions', name: 'site-versions', component: TabVersions },
          { path: 'access', name: 'site-access', component: TabAccess },
          { path: 'deploy', name: 'site-deploy', component: TabDeploy },
          { path: 'settings', name: 'site-settings', component: TabSettings },
        ],
      },
    ],
  });
}

async function makeWrapper(path: string) {
  const router = makeRouter();
  await router.push(path);
  await router.isReady();
  const wrapper = mount(Host, { global: { plugins: [router], stubs: { teleport: true } } });
  await untilIdle();
  return { wrapper, router };
}

describe('Site: structure', () => {
  it('shows title, visibility and the eight tabs with clean hrefs', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website');

    expect(wrapper.find('h1').text()).toBe('Team Aurora website');
    expect(wrapper.find('[data-testid="visibility-tag"]').attributes('text')).toBe('Publiek');

    const tabs = wrapper.findAll('nldd-tab-bar-item');
    expect(tabs.map((t) => t.attributes('text'))).toEqual([
      'Overzicht',
      'Previews',
      'Feedback (2)',
      'Versies',
      'Toegang',
      'Leden',
      'Deploy',
      'Instellingen',
    ]);
    expect(wrapper.find('[data-testid="tab-overview"]').attributes('current')).toBeDefined();
    expect(wrapper.find('[data-testid="tab-previews"]').attributes('href')).toBe(
      '/team-aurora/website/previews',
    );
    expect(wrapper.find('[data-testid="tab-settings"]').attributes('href')).toBe(
      '/team-aurora/website/settings',
    );
    expect(wrapper.find('[data-testid="tab-overview"]').attributes('href')).toBe(
      '/team-aurora/website',
    );
    expect(wrapper.find('[data-testid="tab-feedback"]').attributes('href')).toBe(
      '/team-aurora/website/feedback',
    );
  });

  it('names the Feedback tab without a count while nothing is open', async () => {
    for (const item of backend.data.feedback) item.status = 'resolved';

    const { wrapper } = await makeWrapper('/team-aurora/website');

    expect(wrapper.find('[data-testid="tab-feedback"]').attributes('text')).toBe('Feedback');
  });

  it('counts down the Feedback tab when an item is resolved in it', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website/feedback');
    expect(wrapper.find('[data-testid="tab-feedback"]').attributes('text')).toBe('Feedback (2)');

    wrapper.find('[data-testid="feedback-fb-1"]').element.dispatchEvent(new Event('click'));
    await untilIdle();
    await wrapper.find('[data-testid="feedback-mark-resolved"]').trigger('click');
    await untilIdle();

    expect(backend.data.feedback.find((item) => item.id === 'fb-1')!.status).toBe('resolved');
    expect(wrapper.find('[data-testid="tab-feedback"]').attributes('text')).toBe('Feedback (1)');
  });

  it('falls back to the slug for the heading when the site has no title', async () => {
    backend.data.sites.find((p) => p.slug === 'website')!.title = '';

    const { wrapper } = await makeWrapper('/team-aurora/website');

    expect(wrapper.find('h1').text()).toBe('website');
  });

  it('shows the error when the settings of the installation cannot be fetched', async () => {
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).endsWith('/config')
        ? Promise.reject(new TypeError('network down'))
        : backend.fetch(input, init),
    );

    const { wrapper } = await makeWrapper('/team-aurora/website');

    expect(wrapper.find('nldd-banner[variant="critical"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="site-tabs"]').exists()).toBe(false);
  });

  it('opens the Overzicht tab by default', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website');

    expect(router.currentRoute.value.name).toBe('site-overview');
    expect(wrapper.text()).toContain('Status');
    // Deleting the site moved to the Instellingen tab.
    expect(wrapper.text()).not.toContain('Gevarenzone');
  });

  it('shows a 404 message for an unknown site, without tabs', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/bestaat-niet');

    expect(wrapper.html()).toContain('Onbekende site');
    expect(wrapper.find('[data-testid="site-tabs"]').exists()).toBe(false);
  });

  it('points to the overview when the site is not found, in case it was renamed', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/bestaat-niet');

    expect(wrapper.find('[data-testid="renamed-hint"]').text()).toBe(
      'Is de site of groep hernoemd? Zoek hem dan in je overzicht.',
    );
    const link = wrapper.find('[data-testid="renamed-overview"]');
    expect(link.attributes('text')).toBe('Naar het overzicht');
    expect(link.attributes('href')).toBe('/');
  });

  it('points to the overview when the group of the site is not found either', async () => {
    const { wrapper } = await makeWrapper('/onbekend/website');

    expect(wrapper.find('[data-testid="renamed-overview"]').exists()).toBe(true);
  });

  it('recovers when the route moves from an unknown site to a real one', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/bestaat-niet');
    expect(wrapper.html()).toContain('Onbekende site');

    await router.push('/team-aurora/website');
    await untilIdle();

    expect(wrapper.find('[data-testid="site-tabs"]').exists()).toBe(true);
    expect(wrapper.html()).not.toContain('Onbekende site');
  });

  it('loads nothing without group and site in the route', async () => {
    const { wrapper } = await makeWrapper('/-/los');

    expect(wrapper.find('nldd-activity-indicator').attributes('text')).toBe('Site laden');
    expect(wrapper.find('[data-testid="site-tabs"]').exists()).toBe(false);
  });

  it('shows an error message on a server error', async () => {
    vi.stubGlobal('fetch', serverErrorFetch());
    const { wrapper } = await makeWrapper('/team-aurora/website');

    expect(wrapper.html()).toContain('Serverfout');
  });

  it('suggests no rename for a server error: the site is there, it just does not load', async () => {
    vi.stubGlobal('fetch', serverErrorFetch());
    const { wrapper } = await makeWrapper('/team-aurora/website');

    expect(wrapper.find('[data-testid="renamed-hint"]').exists()).toBe(false);
  });
});

describe('Site: who it opens for', () => {
  /** Sanne (lid-6) has no role in the group; with `role` she has one on this site alone. */
  function signInAsSanne(role?: Role): void {
    backend.data.loggedInMemberId = 'lid-6';
    if (!role) return;
    backend.data.siteRoles.push({
      groupSlug: 'team-aurora',
      siteSlug: 'website',
      identifier: 'sanne@voorbeeld.nl',
      role,
    });
  }

  it.each(['reader', 'editor', 'admin'] as const)(
    'opens for someone who is only %s of this site, without asking for the group',
    async (role) => {
      signInAsSanne(role);
      const asked = vi.fn(backend.fetch);
      vi.stubGlobal('fetch', asked);

      const { wrapper, router } = await makeWrapper('/team-aurora/website');
      for (const path of ['previews', 'feedback', 'versions', 'access', 'deploy', 'settings']) {
        await router.push(`/team-aurora/website/${path}`);
        await untilIdle();
        expect(wrapper.find('h1').text(), path).toBe('Team Aurora website');
      }

      expect(asked.mock.calls.filter(([url]) => String(url).includes('/groups/'))).toEqual([]);
    },
  );

  it('names the group in the path without a link for someone with a role on this site alone', async () => {
    signInAsSanne('admin');
    await makeWrapper('/team-aurora/website');

    expect(breadcrumbsFor('/team-aurora/website')).toEqual([
      { text: 'Overzicht', href: '/' },
      { text: 'Team Aurora', href: undefined },
      { text: 'Team Aurora website' },
    ]);
  });

  it('is not found for someone without any role, and names nothing but the address', async () => {
    signInAsSanne();
    const { wrapper } = await makeWrapper('/team-aurora/website');

    expect(wrapper.html()).toContain('Onbekende site');
    expect(wrapper.find('[data-testid="site-tabs"]').exists()).toBe(false);
    expect(wrapper.html()).not.toContain('Team Aurora website');
  });

  it('opens for a platform admin without a role, who can read the group too', async () => {
    backend.data.groupMembers = [];
    await makeWrapper('/team-aurora/website');

    expect(breadcrumbsFor('/team-aurora/website')[1]).toEqual({ text: 'Team Aurora', href: '/team-aurora' });
  });
});

describe('Site: the site is fetched once', () => {
  it('asks for the site once for a whole visit across the tabs', async () => {
    const realFetch = backend.fetch;
    const siteRequests: string[] = [];
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url === '/-/api/v1/sites/team-aurora/website') siteRequests.push(url);
      return realFetch(input, init);
    });
    const { router } = await makeWrapper('/team-aurora/website');

    for (const path of ['previews', 'versions', 'access', 'deploy', '']) {
      await router.push(`/team-aurora/website/${path}`);
      await untilIdle();
    }

    expect(siteRequests).toHaveLength(1);
  });
});

describe('Site: tab navigation', () => {
  it('navigates per tab to the matching subpath', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website');

    await wrapper.find('[data-testid="tab-previews"]').trigger('click');
    await untilIdle();
    expect(router.currentRoute.value.name).toBe('site-previews');
    expect(router.currentRoute.value.path).toBe('/team-aurora/website/previews');
    expect(wrapper.find('[data-testid="preview-pr-42"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="tab-previews"]').attributes('current')).toBeDefined();
    expect(wrapper.find('[data-testid="tab-overview"]').attributes('current')).toBeUndefined();

    await wrapper.find('[data-testid="tab-access"]').trigger('click');
    await untilIdle();
    expect(router.currentRoute.value.path).toBe('/team-aurora/website/access');
    expect(wrapper.text()).toContain('Wie kan deze site bekijken?');

    await wrapper.find('[data-testid="tab-deploy"]').trigger('click');
    await untilIdle();
    expect(router.currentRoute.value.path).toBe('/team-aurora/website/deploy');
    expect(wrapper.text()).toContain('Publiceren vanuit GitHub of Forgejo');

    await wrapper.find('[data-testid="tab-versions"]').trigger('click');
    await untilIdle();
    expect(router.currentRoute.value.path).toBe('/team-aurora/website/versions');
    expect(wrapper.find('[data-testid="live-marker-versie-1"]').exists()).toBe(true);

    await wrapper.find('[data-testid="tab-settings"]').trigger('click');
    await untilIdle();
    expect(router.currentRoute.value.name).toBe('site-settings');
    expect(router.currentRoute.value.path).toBe('/team-aurora/website/settings');
    expect(wrapper.find('[data-testid="site-title"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="tab-settings"]').attributes('current')).toBeDefined();
  });

  it('gives every tab the reading width except deploy, which keeps it itself', async () => {
    const { wrapper, router } = await makeWrapper('/nldd/website');
    const section = () => wrapper.find('nldd-simple-section');
    expect(section().classes()).toContain('reading-width');

    await router.push('/nldd/website/deploy');
    await untilIdle();
    expect(section().classes()).not.toContain('reading-width');
  });

  it('also loads each tab directly via its URL', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website/access');

    expect(wrapper.text()).toContain('Wie kan deze site bekijken?');
    expect(wrapper.find('[data-testid="tab-access"]').attributes('current')).toBeDefined();
  });

  it('opens a tab chosen from the "Meer tabs" menu within the app', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website');
    // The bar renders the tabs that do not fit as menu items with their href;
    // jsdom lays nothing out, so put one where the bar's click handler sees it.
    const item = document.createElement('nldd-menu-item');
    item.setAttribute('href', '/team-aurora/website/versions');
    wrapper.find('[data-testid="site-tabs"]').element.append(item);

    const click = new MouseEvent('click', { bubbles: true, cancelable: true });
    item.dispatchEvent(click);
    await untilIdle();

    expect(click.defaultPrevented).toBe(true);
    expect(router.currentRoute.value.name).toBe('site-versions');
  });
});

describe('Site: content origin', () => {
  it('passes the content origin from /config to the tabs for shared links', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website');

    // Overview: public URL on the content host, not on the admin origin.
    const publicHref = wrapper.find('[data-testid="public-url"]').attributes('href');
    expect(publicHref).toBe(`${MOCK_CONTENT_BASE}/team-aurora/website/`);
    expect(publicHref).not.toContain(window.location.origin);

    await router.push('/team-aurora/website/versions');
    await untilIdle();
    expect(wrapper.find('[data-testid="view-versie-0"]').attributes('href')).toBe(
      `${MOCK_CONTENT_BASE}/team-aurora/website/_version/versie-0/`,
    );

    await router.push('/team-aurora/website/previews');
    await untilIdle();
    expect(
      wrapper.find('[data-testid="preview-pr-42"]').find('nldd-link').attributes('href'),
    ).toBe(`${MOCK_CONTENT_BASE}/team-aurora/website/_preview/pr-42/`);

    await router.push('/team-aurora/website/deploy');
    await untilIdle();
    // Deploy shows the CI audience (the admin origin), not the content host:
    // the workflow snippet uploads there, it does not link to the site itself.
    expect(wrapper.find('[data-testid="workflow-snippet"]').text()).not.toContain(
      MOCK_CONTENT_BASE,
    );
  });
});

describe('Site: breadcrumb path', () => {
  it('supplies the breadcrumb path to the app shell instead of putting it at the top itself', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website');

    expect(wrapper.find('nldd-breadcrumbs').exists()).toBe(false);
    expect(breadcrumbsFor('/team-aurora/website')).toEqual([
      { text: 'Overzicht', href: '/' },
      { text: 'Team Aurora', href: '/team-aurora' },
      { text: 'Team Aurora website' },
    ]);
  });

  it('names the site by its address in the path while it loads and when it is not found', async () => {
    const { router } = await makeWrapper('/team-aurora/bestaat-niet');
    expect(breadcrumbsFor('/team-aurora/bestaat-niet').at(-1)).toEqual({ text: 'bestaat-niet' });

    await router.push('/');
    let answer: () => void = () => undefined;
    const held = new Promise<void>((resolve) => (answer = resolve));
    vi.stubGlobal('fetch', async (...args: Parameters<typeof fetch>) => {
      await held;
      return backend.fetch(...args);
    });
    await router.push('/team-aurora/website');
    expect(breadcrumbsFor('/team-aurora/website').at(-1)).toEqual({ text: 'website' });

    answer();
    await untilIdle();
    expect(breadcrumbsFor('/team-aurora/website').at(-1)).toEqual({ text: 'Team Aurora website' });
  });

  it('names a site without a title by its address in the path', async () => {
    backend.data.sites[0]!.title = '';
    await makeWrapper('/team-aurora/website');

    expect(breadcrumbsFor('/team-aurora/website').at(-1)).toEqual({ text: 'website' });
  });

  it('puts the site name and the tab in the browser tab title', async () => {
    // Every route was called "Toon", so a row of tabs said nothing and a
    // screen reader reported no location after navigating (WCAG 2.4.2).
    const { router } = await makeWrapper('/team-aurora/website');
    expect(document.title).toBe('Team Aurora website - Toon');

    await router.push('/team-aurora/website/versions');
    await untilIdle();

    expect(document.title).toBe('Team Aurora website - Versies - Toon');
  });

  it('marks the Feedback tab current on the page of one item, which names itself in the title', async () => {
    const id = '6f1c2b3a-4d5e-4f60-8a7b-9c0d1e2f3a4b';
    backend.data.feedback.find((item) => item.id === 'fb-2')!.id = id;
    const { wrapper } = await makeWrapper(`/team-aurora/website/feedback/${id}`);

    expect(wrapper.find('[data-testid="tab-feedback"]').attributes('current')).toBeDefined();
    expect(wrapper.find('[data-testid="tab-versions"]').attributes('current')).toBeUndefined();
    expect(wrapper.find('[data-tab-panel] h2').text()).toBe('Feedback op Team Aurora');
    expect(document.title).toBe('Feedback op Team Aurora - Team Aurora website - Toon');
  });

  it('counts down the Feedback tab when an item is resolved on its page', async () => {
    const id = '6f1c2b3a-4d5e-4f60-8a7b-9c0d1e2f3a4b';
    backend.data.feedback.find((item) => item.id === 'fb-2')!.id = id;
    const { wrapper } = await makeWrapper(`/team-aurora/website/feedback/${id}`);
    expect(wrapper.find('[data-testid="tab-feedback"]').attributes('text')).toBe('Feedback (2)');

    await wrapper.find('[data-testid="feedback-mark-resolved"]').trigger('click');
    await untilIdle();

    expect(wrapper.find('[data-testid="tab-feedback"]').attributes('text')).toBe('Feedback (1)');
  });

  it('keeps the count of the Feedback tab out of the browser tab title', async () => {
    await makeWrapper('/team-aurora/website/feedback');

    expect(document.title).toBe('Team Aurora website - Feedback - Toon');
  });

  // The group slug is whatever the visitor's URL decoded to, and the trail is
  // set without waiting for the API, so a 404 group gets a crumb too.
  it.each(['//example.com', '/\\example.com', '/\\/example.com'])(
    'leaves the group crumb of %s without an href',
    async (slug) => {
      const { router } = await makeWrapper(`/${encodeURIComponent(slug)}/website`);

      const crumbs = breadcrumbsFor(router.currentRoute.value.path);
      expect(crumbs[1]).toEqual({ text: slug, href: undefined });
    },
  );

  it('moves the breadcrumb path along to the path of the open tab', async () => {
    const { router } = await makeWrapper('/team-aurora/website');

    await router.push('/team-aurora/website/versions');
    await untilIdle();

    expect(breadcrumbsFor('/team-aurora/website')).toEqual([]);
    expect(breadcrumbsFor('/team-aurora/website/versions')).toEqual([
      { text: 'Overzicht', href: '/' },
      { text: 'Team Aurora', href: '/team-aurora' },
      { text: 'Team Aurora website' },
    ]);
  });
});

describe('Site: renaming', () => {
  async function rename(wrapper: ReturnType<typeof mount>, title: string): Promise<void> {
    fireDetailEvent(wrapper.find('[data-testid="site-title"]').element, 'input', { value: title });
    await wrapper.find('[data-testid="site-title-form"]').trigger('submit');
    await untilIdle();
  }

  it('shows the new title in the header and the browser tab, without rebuilding the page', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website/settings');
    const bar = wrapper.find('[data-testid="site-tabs"]').element;
    const title = wrapper.find('h1').element;

    await rename(wrapper, 'Documentatie');

    expect(backend.data.sites[0]!.title).toBe('Documentatie');
    expect(wrapper.find('h1').text()).toBe('Documentatie');
    expect(document.title).toBe('Documentatie - Instellingen - Toon');
    // The confirmation lives in the tab, which the refresh must leave alone.
    expect(wrapper.find('[data-testid="site-title-notice"]').text()).toBe(
      'Titel opgeslagen.',
    );
    expect(wrapper.find('[data-testid="site-tabs"]').element).toBe(bar);
    expect(wrapper.find('h1').element).toBe(title);
    expect(wrapper.find('[data-testid="site-title"]').attributes('value')).toBe('Documentatie');
  });

  it('shows the new title in the breadcrumb path', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website/settings');

    await rename(wrapper, 'Documentatie');

    expect(breadcrumbsFor('/team-aurora/website/settings')).toEqual([
      { text: 'Overzicht', href: '/' },
      { text: 'Team Aurora', href: '/team-aurora' },
      { text: 'Documentatie' },
    ]);
  });

  it('keeps the old header when the member is not allowed to rename', async () => {
    // lid-3 (Ada Vermeer) is editor in the group: the form is not offered.
    backend.data.loggedInMemberId = 'lid-3';
    const { wrapper } = await makeWrapper('/team-aurora/website/settings');

    expect(wrapper.find('[data-testid="site-title-form"]').exists()).toBe(false);
    expect(wrapper.find('h1').text()).toBe('Team Aurora website');
  });
});

describe('Site: changing the address', () => {
  const ADDRESS = 'section[aria-labelledby="heading-site-address"]';

  beforeEach(() => {
    // Today is the 8th of October 2026 in Amsterdam.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-10-08T10:00:00Z'));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  async function openForm(wrapper: ReturnType<typeof mount>): Promise<void> {
    await wrapper.find('[data-testid="site-address-start"]').trigger('click');
    await untilIdle();
  }

  async function changeAddress(wrapper: ReturnType<typeof mount>, slug: string): Promise<void> {
    await openForm(wrapper);
    fireDetailEvent(wrapper.find('[data-testid="site-address"]').element, 'input', { value: slug });
    await wrapper.find('[data-testid="site-address-form"]').trigger('submit');
    await untilIdle();
    await wrapper.find(`${ADDRESS} [data-testid="confirm-continue"]`).trigger('click');
    await untilIdle();
  }

  /** The dialog is gone, and the sheet after it: this is when the browser says so, and the status line speaks. */
  async function dialogClosed(wrapper: ReturnType<typeof mount>): Promise<void> {
    await wrapper.find(`${ADDRESS} nldd-modal-dialog`).trigger('close');
    await untilIdle();
    await wrapper.find(`${ADDRESS} nldd-sheet`).trigger('close');
    await untilIdle();
  }

  it('moves the route to the new address on the same tab', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website/settings');

    await changeAddress(wrapper, 'handboek');

    expect(backend.data.sites[0]!.slug).toBe('handboek');
    expect(router.currentRoute.value.name).toBe('site-settings');
    expect(router.currentRoute.value.path).toBe('/team-aurora/handboek/settings');
    expect(wrapper.find('[data-testid="tab-settings"]').attributes('current')).toBeDefined();
  });

  it('leaves the tab where it is: nothing is rebuilt and nothing loads in front of it', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website/settings');
    const bar = wrapper.find('[data-testid="site-tabs"]').element;
    const section = wrapper.find(ADDRESS).element;
    const status = wrapper.find('[data-testid="site-address-notice"]').element;

    await changeAddress(wrapper, 'handboek');

    expect(wrapper.find('[data-testid="site-tabs"]').element).toBe(bar);
    expect(wrapper.find(ADDRESS).element).toBe(section);
    expect(wrapper.find('[data-testid="site-address-start"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="site-address-notice"]').element).toBe(status);
    expect(wrapper.find('nldd-activity-indicator[text="Site laden"]').exists()).toBe(false);
  });

  it('asks for nothing but the roles, and never lets the tab go inert while it moves', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website/settings');
    const indicator = wrapper.find('nldd-activity-indicator[text="Instellingen laden"]').element;
    // A loading indicator makes what it wraps inert: no focus, and a status
    // line that is not heard.
    const completeness: boolean[] = [];
    new MutationObserver(() => completeness.push(indicator.hasAttribute('complete'))).observe(
      indicator,
      { attributes: true, attributeFilter: ['complete'] },
    );
    const sent: string[] = [];
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
      sent.push(`${init?.method ?? 'GET'} ${new URL(String(input), 'http://toon.test').pathname}`);
      return backend.fetch(input, init);
    });

    await changeAddress(wrapper, 'handboek');

    expect(sent).toEqual(['PUT /-/api/v1/sites/team-aurora/website/slug', 'GET /-/api/v1/me']);
    expect(completeness).toEqual([]);
  });

  it('says what happened where the member is, and leaves the focus on the button', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website/settings');
    await changeAddress(wrapper, 'handboek');
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');

    await dialogClosed(wrapper);

    expect(wrapper.find('[data-testid="site-address-notice"]').text()).toBe(
      'Het adres is gewijzigd. team-aurora/website stuurt tot en met 7 november 2026 door naar team-aurora/handboek. Gebruik je automatisch publiceren of toon publish? Pas het adres daar nu aan.',
    );
    expect(focus.mock.contexts).toEqual([
      wrapper.find('[data-testid="site-address-start"]').element,
    ]);
    focus.mockRestore();
  });

  it('shows the new address in the header, the crumbs, the tab bar and the section', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website/settings');

    await changeAddress(wrapper, 'handboek');

    expect(wrapper.find('nldd-title p[slot="supporting-text"]').text()).toBe('team-aurora/handboek');
    expect(breadcrumbsFor('/team-aurora/handboek/settings')).toEqual([
      { text: 'Overzicht', href: '/' },
      { text: 'Team Aurora', href: '/team-aurora' },
      { text: 'Team Aurora website' },
    ]);
    expect(wrapper.find('[data-testid="tab-previews"]').attributes('href')).toBe(
      '/team-aurora/handboek/previews',
    );
    expect(wrapper.find('[data-testid="site-address-current"]').text()).toContain(
      `${MOCK_CONTENT_BASE}/team-aurora/handboek/`,
    );
    expect(wrapper.find('[data-testid="site-address-previous"] nldd-text-cell').find('code').text()).toBe('team-aurora/website');
    expect(wrapper.find('[data-testid="site-address-previous"] nldd-text-cell').attributes('supporting-text')).toBe(
      'Stuurt door tot en met 7 november 2026',
    );
    expect(document.title).toBe('Team Aurora website - Instellingen - Toon');
  });

  it('keeps the title in the header and the page title: only the address has changed', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website/settings');

    await changeAddress(wrapper, 'handboek');

    expect(wrapper.find('h1').text()).toBe('Team Aurora website');
  });

  it('keeps the title of the browser tab after the router has put the new address in it', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website/settings');
    // As the app does on every navigation, before the page has had its say.
    router.afterEach(titleAfterNavigation);

    await changeAddress(wrapper, 'handboek');

    expect(document.title).toBe('Team Aurora website - Instellingen - Toon');
  });

  it('takes the roles of the member along: an admin of this site alone stays one', async () => {
    // lid-4 (Zoë de Wit) is a reader in the group and admin of this site, by a role named after its address.
    backend.data.loggedInMemberId = 'lid-4';
    const { wrapper } = await makeWrapper('/team-aurora/website/settings');
    const title = wrapper.find('[data-testid="site-title-form"]').element;

    await changeAddress(wrapper, 'handboek');

    expect(wrapper.find('[data-testid="site-address-start"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="site-title-form"]').element).toBe(title);
    expect(wrapper.find('[data-testid="delete-site"]').exists()).toBe(true);
  });

  it('can change the address once more straight away, from the address it has now', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website/settings');
    await changeAddress(wrapper, 'handboek');
    await dialogClosed(wrapper);

    await changeAddress(wrapper, 'gids');

    expect(backend.data.sites[0]!.slug).toBe('gids');
    expect(router.currentRoute.value.path).toBe('/team-aurora/gids/settings');
    expect(backend.data.sites[0]!.previousSlugs.map((p) => p.slug)).toEqual(['handboek', 'website']);
  });

  it('changes an address back from the list of the old ones', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website/settings');
    await changeAddress(wrapper, 'handboek');
    await dialogClosed(wrapper);

    await wrapper.find('[data-testid="site-address-restore-website"]').trigger('click');
    await untilIdle();
    await wrapper.find(`${ADDRESS} [data-testid="confirm-continue"]`).trigger('click');
    await untilIdle();

    expect(backend.data.sites[0]!.slug).toBe('website');
    expect(router.currentRoute.value.path).toBe('/team-aurora/website/settings');
    expect(wrapper.find('[data-testid="site-address-previous"]').text()).toContain('handboek');
  });

  it('tells the Deploy tab that workflows with the old address no longer publish', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website/settings');
    await changeAddress(wrapper, 'handboek');

    await router.push('/team-aurora/handboek/deploy');
    await untilIdle();

    expect(wrapper.find('[data-testid="deploy-moved"] nldd-rich-text').text()).toBe(
      'Workflows met site: team-aurora/website publiceren niet meer. Gebruik site: team-aurora/handboek en het site-ID.',
    );
  });

  it('shows the Deploy tab of a site that has an old address from before the page opened', async () => {
    backend.data.sites[0]!.previousSlugs = [
      { slug: 'oude-naam', redirectsUntil: '2099-11-06T23:00:00Z' },
    ];

    const { wrapper } = await makeWrapper('/team-aurora/website/deploy');

    expect(wrapper.find('[data-testid="deploy-moved"] nldd-rich-text').text()).toContain(
      'site: team-aurora/oude-naam',
    );
  });

  it('shows the Deploy tab of a site whose group changed its address', async () => {
    backend.data.groups[0]!.previousSlugs = [
      { slug: 'team-oud', redirectsUntil: '2099-11-06T23:00:00Z' },
    ];

    const { wrapper } = await makeWrapper('/team-aurora/website/deploy');

    expect(wrapper.find('[data-testid="deploy-moved"] nldd-rich-text').text()).toBe(
      'Workflows met site: team-oud/website publiceren niet meer. Gebruik site: team-aurora/website en het site-ID.',
    );
  });

  it('has no such notice on the Deploy tab of a site that kept its address', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website/deploy');

    expect(wrapper.find('[data-testid="deploy-moved"]').exists()).toBe(false);
  });

  it('leaves the other sites of the group as they are', async () => {
    backend.data.sites.push({ ...backend.data.sites[0]!, id: 'tweede-id', slug: 'tweede', title: 'Tweede site' });
    const { wrapper, router } = await makeWrapper('/team-aurora/website/settings');

    await changeAddress(wrapper, 'handboek');
    await router.push('/team-aurora/tweede/settings');
    await untilIdle();

    expect(wrapper.find('h1').text()).toBe('Tweede site');
    expect(wrapper.find('[data-testid="site-address-current"]').text()).toContain('/team-aurora/tweede/');
  });

  it('loads the page again for any other address, so the old one finds nothing', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website/settings');
    await changeAddress(wrapper, 'handboek');

    // Back to the old address, as the back button does: the API follows no old address.
    await router.push('/team-aurora/website/settings');
    await untilIdle();
    expect(wrapper.html()).toContain('Onbekende site');
    expect(wrapper.find('[data-testid="site-tabs"]').exists()).toBe(false);

    // And forward again to the new one: a page that loaded in between does load again.
    await router.push('/team-aurora/handboek/settings');
    await untilIdle();
    expect(wrapper.find('[data-testid="site-tabs"]').exists()).toBe(true);
    expect(wrapper.find('nldd-title p[slot="supporting-text"]').text()).toBe('team-aurora/handboek');
  });

  it('moves on even when the roles cannot be fetched again, and the member can go on from there', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website/settings');
    await openForm(wrapper);
    typeAddress(wrapper, 'handboek');
    await wrapper.find('[data-testid="site-address-form"]').trigger('submit');
    await untilIdle();
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).endsWith('/me')
        ? Promise.reject(new TypeError('network down'))
        : backend.fetch(input, init),
    );
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');

    await wrapper.find(`${ADDRESS} [data-testid="confirm-continue"]`).trigger('click');
    await untilIdle();
    await dialogClosed(wrapper);

    expect(backend.data.sites[0]!.slug).toBe('handboek');
    expect(router.currentRoute.value.path).toBe('/team-aurora/handboek/settings');
    // The roles the tab was given when it opened still hold: the start button is still there.
    expect(wrapper.find('[data-testid="site-address-start"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="site-address-notice"]').text()).toContain(
      'Het adres is gewijzigd.',
    );
    expect(focus.mock.contexts).toEqual([
      wrapper.find('[data-testid="site-address-start"]').element,
    ]);
    focus.mockRestore();
  });

  function typeAddress(wrapper: ReturnType<typeof mount>, slug: string): void {
    fireDetailEvent(wrapper.find('[data-testid="site-address"]').element, 'input', { value: slug });
  }
});

describe('Site: deleting', () => {
  it('returns to the overview after deleting the site', async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website/settings');

    await wrapper.find('[data-testid="delete-site"]').trigger('click');
    fireDetailEvent(wrapper.find('[data-testid="confirm-phrase"]').element, 'input', {
      value: 'team-aurora/website',
    });
    // The address section has a dialog of its own, earlier on the page.
    await wrapper
      .find('section[aria-labelledby="heading-danger-zone"] [data-testid="confirm-continue"]')
      .trigger('click');
    await untilIdle();

    expect(backend.data.sites).toHaveLength(0);
    expect(router.currentRoute.value.path).toBe('/');
  });
});

describe('Site: refreshing after a change', () => {
  it("leaves the tab's confirmation in place and doesn't rebuild the tab bar", async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website');
    const bar = wrapper.find('[data-testid="site-tabs"]').element;

    fireDetailEvent(wrapper.find('[data-testid="upload-input"]').element, 'change', {
      files: [new File(['<html></html>'], 'dist.zip', { type: 'application/zip' })],
    });
    await untilIdle();
    await wrapper.find('[data-testid="upload-form"]').trigger('submit');
    await untilIdle();

    expect(wrapper.find('nldd-notification[text="Versie gepubliceerd"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="site-tabs"]').element).toBe(bar);
  });

  it("refreshes the page without swallowing the Toegang tab's notification", async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website/access');
    const bar = wrapper.find('[data-testid="site-tabs"]').element;

    fireDetailEvent(wrapper.find('[data-testid="base-site_team"]').element, 'change', {
      checked: true,
    });
    await untilIdle();

    // Access has recently moved to only the Overzicht tab, next to the
    // status; the heading no longer carries it.
    expect(wrapper.find('[data-testid="visibility-tag"]').exists()).toBe(false);
    expect(wrapper.find('nldd-notification[text="Toegang opgeslagen"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="site-tabs"]').element).toBe(bar);
  });

  it('keeps the page in place when the refresh itself fails', async () => {
    const { wrapper } = await makeWrapper('/team-aurora/website');
    const bar = wrapper.find('[data-testid="site-tabs"]').element;

    vi.stubGlobal('fetch', serverErrorFetch());
    wrapper.findComponent(TabOverview).vm.$emit('changed');
    await untilIdle();

    expect(wrapper.find('[data-testid="site-tabs"]').element).toBe(bar);
    expect(wrapper.find('h1').text()).toBe('Team Aurora website');
  });
});

describe('Site: tab switch', () => {
  it("doesn't rebuild the site header when switching tabs", async () => {
    const { wrapper, router } = await makeWrapper('/team-aurora/website');
    const bar = wrapper.find('[data-testid="site-tabs"]').element;
    const title = wrapper.find('h1').element;

    await router.push('/team-aurora/website/versions');
    await untilIdle();

    expect(wrapper.find('[data-testid="site-tabs"]').element).toBe(bar);
    expect(wrapper.find('h1').element).toBe(title);
  });
});
