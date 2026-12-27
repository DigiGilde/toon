import { mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { makeMockBackend, type MockBackend } from '../../../tests/mock-api';
import { makeNotificationsMock, type NotificationsMock } from '../../../tests/notifications-mock';
import type { Site } from '@/api/types';
import { _setLocaleForTest } from '@/i18n';

import FeedbackSettingsSheet from './FeedbackSettingsSheet.vue';
import { fireDetailEvent, provideSiteGroup, untilIdle } from './testHelpers';

const COLLECTING = 'Feedback staat aan op de previews. Geven kan met een account of een zelf ingevulde naam.';

let backend: MockBackend;
let mock: NotificationsMock;
let mounted: VueWrapper | null = null;

beforeEach(() => {
  backend = makeMockBackend();
  mock = makeNotificationsMock(backend.fetch);
  vi.stubGlobal('fetch', mock.fetch);
});

afterEach(() => {
  mounted?.unmount();
  vi.unstubAllGlobals();
  _setLocaleForTest('nl');
});

function site(): Site {
  return backend.data.sites[0]!;
}

/** The sheet is really teleported: a stub mounts its content again on every render. */
async function mountFor(canAdmin: boolean) {
  const wrapper = mount(FeedbackSettingsSheet, {
    props: { group: 'team-aurora', site: 'website', canAdmin, publicPreview: false },
    global: { provide: provideSiteGroup(backend) },
    attachTo: document.body,
  });
  mounted = wrapper;
  await untilIdle();
  return wrapper;
}

type Wrapper = Awaited<ReturnType<typeof mountFor>>;

function inSheet<T extends HTMLElement = HTMLElement>(testId: string): T | null {
  return document.body.querySelector<T>(`[data-testid="${testId}"]`);
}

function line(wrapper: Wrapper): string {
  return wrapper.find('[data-testid="feedback-summary"]').text();
}

function withoutEmail(): void {
  mock.email.site = { ...mock.email.site, available: false };
}

function withoutWebhooks(): void {
  mock.webhook.site = { ...mock.webhook.site, available: false };
}

describe('FeedbackSettingsSheet: what is in it', () => {
  it('gives an admin who may give feedback, the Mattermost channel and their own email, in that order', async () => {
    const wrapper = await mountFor(true);

    expect(wrapper.find('[data-testid="feedback-settings-open"]').attributes('text')).toBe('Feedbackinstellingen');
    const sheet = inSheet('feedback-settings-sheet')!;
    expect(sheet.getAttribute('accessible-label')).toBe('Feedbackinstellingen');
    expect([...sheet.querySelectorAll('h2, h3')].map((heading) => heading.textContent)).toEqual([
      'Feedbackinstellingen',
      'Feedback verzamelen',
      'Mattermost-kanaal van de site',
      'Stuur mij e-mail over nieuwe feedback',
    ]);
  });

  it('gives any other member their own email only', async () => {
    const wrapper = await mountFor(false);

    expect(wrapper.find('[data-testid="feedback-settings-open"]').exists()).toBe(true);
    expect(inSheet('feedback-email-site')).not.toBeNull();
    expect(inSheet('feedback-enabled')).toBeNull();
    expect(inSheet('feedback-webhook')).toBeNull();
    expect(mock.calls).toEqual(['/-/api/v1/sites/team-aurora/website/feedback-email']);
  });

  it('has no button for them where the installation sends no email, and still one for an admin', async () => {
    withoutEmail();
    withoutWebhooks();

    const member = await mountFor(false);
    expect(member.find('[data-testid="feedback-settings-open"]').exists()).toBe(false);
    expect(line(member)).toBe(COLLECTING);
    member.unmount();

    const admin = await mountFor(true);
    expect(admin.find('[data-testid="feedback-settings-open"]').exists()).toBe(true);
    expect(line(admin)).toBe(COLLECTING);
  });
});

describe('FeedbackSettingsSheet: the line on the tab', () => {
  it('says where feedback is on, from whom, and that email is off', async () => {
    expect(line(await mountFor(false))).toBe(`${COLLECTING} E-mail staat voor jou uit.`);
  });

  it('names the live site and each way to give feedback', async () => {
    withoutEmail();
    site().feedbackLive = true;
    site().feedbackIdentity = 'account';
    const account = await mountFor(false);
    expect(line(account)).toBe('Feedback staat aan op de previews en de live site. Geven kan alleen met een account.');
    account.unmount();

    site().feedbackIdentity = 'anonymous';
    expect(line(await mountFor(false))).toBe(
      'Feedback staat aan op de previews en de live site. Geven kan ook zonder naam.',
    );
  });

  it('says that the site follows the channel of the group', async () => {
    mock.webhook.site = { ...mock.webhook.site, groupHost: 'groep.example.nl' };

    expect(line(await mountFor(true))).toBe(
      `${COLLECTING} De site gebruikt het Mattermost-kanaal van de groep. E-mail staat voor jou uit.`,
    );
  });

  it('says that the site has a channel of its own and that email is on', async () => {
    mock.email.site = { ...mock.email.site, enabled: true, effective: true, source: 'site' };
    mock.webhook.site = {
      ...mock.webhook.site,
      configured: true,
      host: 'mattermost.example.nl',
      language: 'nl',
      setAt: '2026-12-01T10:00:00Z',
    };

    expect(line(await mountFor(true))).toBe(
      `${COLLECTING} De site heeft een eigen Mattermost-kanaal. E-mail staat voor jou aan.`,
    );
  });

  it('says so when Toon has no address of the member, whatever they chose', async () => {
    mock.email.site = { ...mock.email.site, enabled: true, effective: true, source: 'site', address: null };

    expect(line(await mountFor(false))).toBe(`${COLLECTING} Toon heeft geen bevestigd e-mailadres van je.`);
  });

  it('leaves out email where the installation sends none', async () => {
    withoutEmail();

    expect(line(await mountFor(true))).toBe(`${COLLECTING} Er is geen Mattermost-kanaal.`);
  });

  it('says why no page has the button yet', async () => {
    withoutEmail();
    backend.data.previews = [];

    expect(line(await mountFor(false))).toBe(
      `${COLLECTING} Deze site heeft geen previews, dus nu heeft geen enkele pagina de feedbackknop.`,
    );
  });

  it('says only that feedback is off, and to those who cannot change it who can', async () => {
    site().feedbackEnabled = false;

    const admin = await mountFor(true);
    expect(line(admin)).toBe('Feedback staat uit.');
    admin.unmount();

    expect(line(await mountFor(false))).toBe(
      'Feedback staat uit. Alleen een beheerder van deze site kan dat veranderen.',
    );
  });

  it('follows what is saved in the sheet, and passes the saved site on', async () => {
    withoutWebhooks();
    const wrapper = await mountFor(true);

    fireDetailEvent(inSheet('feedback-email-on')!, 'change', {});
    await untilIdle();
    expect(line(wrapper)).toBe(`${COLLECTING} E-mail staat voor jou aan.`);

    fireDetailEvent(inSheet('feedback-enabled')!, 'change', { checked: false });
    await untilIdle();
    expect(line(wrapper)).toBe('Feedback staat uit.');
    expect(wrapper.emitted('saved')![0]![0]).toMatchObject({ feedbackEnabled: false });
  });

  it('says it in English', async () => {
    _setLocaleForTest('en');
    const wrapper = await mountFor(true);

    expect(line(wrapper)).toBe(
      'Feedback is on for the previews. It can be given with an account or with a name typed in. There is no Mattermost channel. Email is off for you.',
    );
    expect(wrapper.find('[data-testid="feedback-settings-open"]').attributes('text')).toBe('Feedback settings');
  });
});

describe('FeedbackSettingsSheet: opening and closing', () => {
  it('opens from the button, and gives the focus back when it closes', async () => {
    const wrapper = await mountFor(true);
    const sheet = inSheet<HTMLElement & { show: () => void }>('feedback-settings-sheet')!;
    const show = vi.fn();
    sheet.show = show;
    const button = wrapper.find<HTMLElement>('[data-testid="feedback-settings-open"]');
    const focus = vi.spyOn(button.element, 'focus');

    await button.trigger('click');
    await untilIdle();
    expect(show).toHaveBeenCalledTimes(1);

    fireDetailEvent(sheet, 'close', {});
    await untilIdle();
    expect(focus).toHaveBeenCalledTimes(1);

    // It opens again: closing cleared the state.
    await button.trigger('click');
    await untilIdle();
    expect(show).toHaveBeenCalledTimes(2);
  });
});
