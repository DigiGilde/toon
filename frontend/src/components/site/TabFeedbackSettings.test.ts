import { mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { makeMockBackend, MOCK_CONTENT_BASE, type MockBackend } from '../../../tests/mock-api';
import { makeNotificationsMock } from '../../../tests/notifications-mock';
import { _resetCurrentMemberCache } from '@/composables/currentMember';
import { _setLocaleForTest } from '@/i18n';

import TabFeedback from './TabFeedback.vue';
import { feedbackRouter, provideSiteGroup, untilIdle } from './testHelpers';

let backend: MockBackend;
let mounted: VueWrapper | null = null;

beforeEach(() => {
  backend = makeMockBackend();
  vi.stubGlobal('fetch', makeNotificationsMock(backend.fetch).fetch);
  _resetCurrentMemberCache();
});

afterEach(() => {
  mounted?.unmount();
  vi.unstubAllGlobals();
  _setLocaleForTest('nl');
});

/** The sheet is really teleported: a stub mounts its content again on every render. */
async function mountTab() {
  mounted = mount(TabFeedback, {
    props: { group: 'team-aurora', site: 'website', contentBase: MOCK_CONTENT_BASE },
    global: { provide: provideSiteGroup(backend), plugins: [feedbackRouter()] },
    attachTo: document.body,
  });
  await untilIdle();
  return mounted;
}

function onPage(selector: string): boolean {
  return document.body.querySelector(selector) !== null;
}

describe('TabFeedback: the feedback settings', () => {
  it('puts the line and the button above the list, and the settings of an admin in the sheet', async () => {
    const wrapper = await mountTab();

    const html = wrapper.html();
    expect(html.indexOf('data-testid="feedback-settings-open"')).toBeGreaterThan(-1);
    expect(html.indexOf('data-testid="feedback-settings-open"')).toBeLessThan(html.indexOf('heading-feedback-inbox'));
    expect(html).not.toContain('data-testid="feedback-enabled"');
    const sheet = '[data-testid="feedback-settings-sheet"]';
    expect(onPage(`${sheet} [data-testid="feedback-enabled"]`)).toBe(true);
    expect(onPage(`${sheet} #heading-feedback-webhook`)).toBe(true);
    expect(onPage(`${sheet} #heading-feedback-email-site`)).toBe(true);
  });

  it('gives a reader the email choice only', async () => {
    backend.data.siteRoles.push({
      groupSlug: 'team-aurora',
      siteSlug: 'website',
      identifier: 'sanne@voorbeeld.nl',
      role: 'reader',
    });
    backend.data.loggedInMemberId = 'lid-6';

    await mountTab();

    expect(onPage('#heading-feedback-email-site')).toBe(true);
    expect(onPage('#heading-feedback-webhook')).toBe(false);
    expect(onPage('[data-testid="feedback-enabled"]')).toBe(false);
  });
});
