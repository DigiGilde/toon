import { mount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { nextTick } from 'vue';

import { makeMockBackend } from '../../tests/mock-api';
import { makeNotificationsMock, type NotificationsMock } from '../../tests/notifications-mock';
import type { FeedbackWebhook as Webhook } from '@/api/types';
import { _setLocaleForTest } from '@/i18n';

import ConfirmModal from './ConfirmModal.vue';
import FeedbackWebhook from './FeedbackWebhook.vue';
import { fireDetailEvent, untilIdle } from './site/testHelpers';

let mock: NotificationsMock;
let focus: ReturnType<typeof vi.spyOn>;

const URL_OK = 'https://chat.example.nl/hooks/abcdef123456';

const OWN: Webhook = {
  available: true,
  allowedHosts: ['chat.example.nl', 'mattermost.example.nl:8443'],
  configured: true,
  host: 'chat.example.nl',
  language: 'en',
  setAt: '2026-11-20T10:00:00Z',
  groupHost: null,
  groupLanguage: null,
};

beforeEach(() => {
  mock = makeNotificationsMock(makeMockBackend().fetch);
  vi.stubGlobal('fetch', mock.fetch);
  focus = vi.spyOn(HTMLElement.prototype, 'focus');
});

afterEach(() => {
  vi.unstubAllGlobals();
  focus.mockRestore();
  _setLocaleForTest('nl');
});

async function mountFor(level: 'group' | 'site') {
  const wrapper = mount(FeedbackWebhook, {
    props: level === 'site' ? { group: 'team-aurora', site: 'website' } : { group: 'team-aurora' },
    global: { stubs: { teleport: true } },
    attachTo: document.body,
  });
  await untilIdle();
  return wrapper;
}

type Wrapper = Awaited<ReturnType<typeof mountFor>>;

/** What the status says: its text and its detail, or null while there is none. */
function status(wrapper: Wrapper): string | null {
  const banner = wrapper.find('[data-testid="feedback-webhook-status"]');
  return banner.exists() ? `${banner.attributes('text')}. ${banner.attributes('supporting-text')}` : null;
}

/** jsdom does not focus a custom element, so this asks who was told to. */
function lastFocused(): unknown {
  return focus.mock.contexts.at(-1);
}

function form(wrapper: Wrapper) {
  return wrapper.find('[data-testid="feedback-webhook-form"]');
}

function replace(wrapper: Wrapper) {
  return wrapper.find('[data-testid="feedback-webhook-replace"]');
}

function languageRow(wrapper: Wrapper, code: 'nl' | 'en') {
  return wrapper.find(`[data-testid="feedback-webhook-language-${code}"]`);
}

/** The language the choice shows, or null while there is no choice. */
function language(wrapper: Wrapper): string | null {
  const codes = (['nl', 'en'] as const).filter(
    (c) => languageRow(wrapper, c).exists() && languageRow(wrapper, c).attributes('checked') !== undefined,
  );
  return codes.length === 0 ? null : codes.join();
}

function saveButton(wrapper: Wrapper) {
  return wrapper.find('[data-testid="feedback-webhook-save"]');
}

function type(wrapper: Wrapper, value: string): void {
  fireDetailEvent(wrapper.find('[data-testid="feedback-webhook-url"]').element, 'input', { value });
}

function save(wrapper: Wrapper) {
  return wrapper.find('[data-testid="feedback-webhook-form"]').trigger('submit');
}

function critical(wrapper: Wrapper) {
  return wrapper.find('nldd-notification[variant="critical"]');
}

describe('FeedbackWebhook: when there is nothing to manage', () => {
  it('draws nothing while the installation allows no webhooks', async () => {
    mock.webhook.group = { ...mock.webhook.group, available: false };

    const wrapper = await mountFor('group');

    expect(wrapper.find('section').exists()).toBe(false);
    expect(wrapper.find('nldd-notification').exists()).toBe(false);
  });

  it('says so when the channel cannot be loaded', async () => {
    mock.refuse.set('/feedback-webhook', { status: 403, body: { title: 'Geen toegang', detail: 'Alleen beheerders.' } });

    const wrapper = await mountFor('site');

    expect(wrapper.find('section').exists()).toBe(false);
    expect(critical(wrapper).attributes('text')).toBe('Kon het Mattermost-kanaal niet laden');
    expect(critical(wrapper).attributes('supporting-text')).toBe('Alleen beheerders.');
  });

  it('gives its own sentence when the network is down', async () => {
    vi.stubGlobal('fetch', () => Promise.reject(new TypeError('network down')));

    const wrapper = await mountFor('group');

    expect(critical(wrapper).attributes('supporting-text')).toBe('Laad de pagina opnieuw.');
  });
});

describe('FeedbackWebhook: what it says', () => {
  it('is a form while there is no channel, without a status, Cancel or Remove', async () => {
    const wrapper = await mountFor('group');

    expect(wrapper.find('section').attributes('aria-labelledby')).toBe('heading-feedback-webhook');
    expect(wrapper.find('h2').text()).toBe('Mattermost-kanaal van de groep');
    expect(status(wrapper)).toBeNull();
    expect(wrapper.find('[data-testid="feedback-webhook-cancel"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="feedback-webhook-url"]').attributes('value')).toBe('');
    expect(wrapper.find('[data-testid="feedback-webhook-save"]').attributes('text')).toBe('Webhook opslaan');
    expect(wrapper.find('[data-testid="feedback-webhook-remove"]').exists()).toBe(false);
    expect(language(wrapper)).toBe('nl');
  });

  it('says first that Mattermost is on, with the server, then the language, and keeps the form closed', async () => {
    mock.webhook.site = OWN;

    const wrapper = await mountFor('site');

    expect(status(wrapper)).toBe('Mattermost staat aan. Berichten gaan naar een kanaal op chat.example.nl.');
    expect(replace(wrapper).attributes('text')).toBe('Webhook vervangen');
    expect(language(wrapper)).toBe('en');
    expect(wrapper.find('[data-testid="feedback-webhook-remove"]').attributes('text')).toBe('Webhook verwijderen');
    expect(form(wrapper).exists()).toBe(false);
  });

  it('opens the form behind Replace webhook, in place of the status', async () => {
    mock.webhook.site = OWN;
    const wrapper = await mountFor('site');

    await replace(wrapper).trigger('click');

    expect(status(wrapper)).toBeNull();
    expect(wrapper.findAll('[data-testid="feedback-webhook-language"]')).toHaveLength(1);
    expect(form(wrapper).find('[data-testid="feedback-webhook-language"]').exists()).toBe(true);
    await vi.waitFor(() => expect(lastFocused()).toBe(wrapper.find('[data-testid="feedback-webhook-url"]').element));
  });

  it('asks for the URL first, then the language, then to save', async () => {
    const ids = form(await mountFor('group'))
      .findAll('[data-testid]')
      .map((element) => element.attributes('data-testid'));

    expect(ids).toEqual([
      'feedback-webhook-url',
      'feedback-webhook-language',
      'feedback-webhook-language-nl',
      'feedback-webhook-language-en',
      'feedback-webhook-save',
    ]);
  });

  it('takes the URL in a text field, which a password manager leaves alone', async () => {
    const field = (await mountFor('group')).find('[data-testid="feedback-webhook-url"]');

    expect(field.element.tagName.toLowerCase()).toBe('nldd-text-field');
    expect(field.attributes('autocomplete')).toBe('off');
  });

  it('names the servers a webhook may come from before anything is typed', async () => {
    mock.webhook.site = { ...mock.webhook.site, allowedHosts: OWN.allowedHosts };

    const wrapper = await mountFor('site');

    expect(wrapper.find('h3').text()).toBe('Mattermost-kanaal van de site');
    expect(wrapper.find('nldd-form-field').attributes('help-text')).toContain(
      'Je kunt alleen een webhook gebruiken van: chat.example.nl, mattermost.example.nl:8443.',
    );
  });

  it('tells how to create a webhook, and what to do without the option', async () => {
    const steps = (await mountFor('group')).find('[data-testid="feedback-webhook-steps"]');

    expect(steps.attributes('text')).toBe('Zo maak je een webhook in Mattermost');
    expect(steps.findAll('li')).toHaveLength(3);
    expect(steps.find('p').text()).toContain('Vraag de beheerder van je Mattermost');
  });

  it("names the group's host on a site without a channel of its own", async () => {
    mock.webhook.site = { ...mock.webhook.site, groupHost: 'groep.example.nl' };

    const wrapper = await mountFor('site');

    expect(status(wrapper)).toBe(
      'Mattermost staat aan via de groep. Berichten over deze site gaan naar het kanaal van de groep op groep.example.nl.',
    );
    expect(replace(wrapper).attributes('text')).toBe('Eigen kanaal instellen');
    expect(wrapper.find('[data-testid="feedback-webhook-remove"]').exists()).toBe(false);
    expect(form(wrapper).exists()).toBe(false);
    expect(language(wrapper)).toBeNull();

    await replace(wrapper).trigger('click');
    expect(saveButton(wrapper).attributes('disabled')).toBeDefined();
    await wrapper.find('[data-testid="feedback-webhook-cancel"]').trigger('click');
    expect(status(wrapper)).toContain('via de groep');
  });

  it('speaks English when the interface does', async () => {
    _setLocaleForTest('en');

    const wrapper = await mountFor('group');

    expect(wrapper.find('h2').text()).toBe('Mattermost channel of the group');
    expect(saveButton(wrapper).attributes('text')).toBe('Save webhook');
  });

  it('says on a group where a site gets a channel of its own', async () => {
    expect((await mountFor('group')).text()).toContain('op het tabblad "Feedback"');
    expect((await mountFor('site')).text()).not.toContain('Instellingen');
  });

  it.each([
    ['nl', 'niet de tekst of de afzender'],
    ['en', 'not the text or who sent it'],
  ] as const)('says in %s what a post leaves out', async (locale, text) => {
    _setLocaleForTest(locale);

    expect((await mountFor('group')).text()).toContain(text);
    expect((await mountFor('site')).text()).toContain(text);
  });
});

describe('FeedbackWebhook: saving', () => {
  it('holds the Save button back until there is a URL', async () => {
    const wrapper = await mountFor('group');
    const button = () => wrapper.find('[data-testid="feedback-webhook-save"]');
    expect(button().attributes('disabled')).toBeDefined();

    type(wrapper, URL_OK);
    await nextTick();
    expect(button().attributes('disabled')).toBeUndefined();

    type(wrapper, '   ');
    await nextTick();
    expect(button().attributes('disabled')).toBeDefined();
  });

  it('sends nothing for an empty field', async () => {
    const wrapper = await mountFor('group');

    type(wrapper, '  ');
    await save(wrapper);
    await untilIdle();

    expect(mock.writes).toEqual([]);
  });

  it.each(['nl', 'en'] as const)('starts a new channel in the language of the interface (%s)', async (locale) => {
    _setLocaleForTest(locale);
    const wrapper = await mountFor('group');

    type(wrapper, `  ${URL_OK}  `);
    await save(wrapper);
    await untilIdle();

    expect(mock.writes).toEqual([['/-/api/v1/groups/team-aurora/feedback-webhook', { url: URL_OK, language: locale }]]);
    expect(language(wrapper)).toBe(locale);
  });

  it('saves the language chosen for a new channel with the URL, and nothing before that', async () => {
    const wrapper = await mountFor('group');

    await languageRow(wrapper, 'en').trigger('change');
    await untilIdle();
    expect(language(wrapper)).toBe('en');
    expect(mock.writes).toEqual([]);

    type(wrapper, URL_OK);
    await save(wrapper);
    await untilIdle();
    expect(mock.writes.map(([, body]) => body)).toEqual([{ url: URL_OK, language: 'en' }]);
    expect(language(wrapper)).toBe('en');
  });

  it("starts a site's own channel in the language of the group's, and forgets a choice on Cancel", async () => {
    mock.webhook.site = { ...mock.webhook.site, groupHost: 'groep.example.nl', groupLanguage: 'en' };
    const wrapper = await mountFor('site');
    await replace(wrapper).trigger('click');
    expect(language(wrapper)).toBe('en');

    await languageRow(wrapper, 'nl').trigger('change');
    expect(language(wrapper)).toBe('nl');
    await wrapper.find('[data-testid="feedback-webhook-cancel"]').trigger('click');
    await replace(wrapper).trigger('click');
    expect(language(wrapper)).toBe('en');
  });

  it('shows the new status, and the focus goes there', async () => {
    const wrapper = await mountFor('group');

    type(wrapper, URL_OK);
    await save(wrapper);
    await untilIdle();

    expect(status(wrapper)).toBe('Mattermost staat aan. Berichten gaan naar een kanaal op chat.example.nl.');
    expect(form(wrapper).exists()).toBe(false);
    await vi.waitFor(() => expect(lastFocused()).toBe(replace(wrapper).element));
    const notice = wrapper.find('nldd-notification[variant="success"]');
    expect(notice.attributes('text')).toBe('Webhook opgeslagen');
    expect(notice.attributes('supporting-text')).toBe(
      'Berichten gaan nu naar een Mattermost-kanaal op chat.example.nl.',
    );
    expect(wrapper.find('[data-testid="feedback-webhook-remove"]').exists()).toBe(true);
  });

  it('keeps the chosen language when the webhook is replaced', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');
    await replace(wrapper).trigger('click');

    type(wrapper, URL_OK);
    await save(wrapper);
    await untilIdle();

    expect(mock.writes.map(([, body]) => body)).toEqual([{ url: URL_OK, language: 'en' }]);
    expect(language(wrapper)).toBe('en');
  });

  it('replaces with the same form, which starts in the language of the channel', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');

    await replace(wrapper).trigger('click');
    expect(language(wrapper)).toBe('en');
    await languageRow(wrapper, 'nl').trigger('change');
    await untilIdle();
    expect(language(wrapper)).toBe('nl');
    expect(mock.writes).toEqual([]);

    type(wrapper, URL_OK);
    await save(wrapper);
    await untilIdle();
    expect(mock.writes.map(([, body]) => body)).toEqual([{ url: URL_OK, language: 'nl' }]);
    expect(language(wrapper)).toBe('nl');
  });

  it('forgets on Cancel what was typed, and gives the focus back', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');
    await replace(wrapper).trigger('click');
    type(wrapper, URL_OK);
    await languageRow(wrapper, 'nl').trigger('change');

    await wrapper.find('[data-testid="feedback-webhook-cancel"]').trigger('click');
    await nextTick();

    expect(status(wrapper)).toContain('Mattermost staat aan');
    await vi.waitFor(() => expect(lastFocused()).toBe(replace(wrapper).element));
    await replace(wrapper).trigger('click');
    expect(wrapper.find('[data-testid="feedback-webhook-url"]').attributes('value')).toBe('');
    expect(language(wrapper)).toBe('en');
    expect(mock.writes).toEqual([]);
  });

  it('saves for a site on the path of the site', async () => {
    const wrapper = await mountFor('site');

    type(wrapper, URL_OK);
    await save(wrapper);
    await untilIdle();

    expect(mock.writes).toEqual([
      ['/-/api/v1/sites/team-aurora/website/feedback-webhook', { url: URL_OK, language: 'nl' }],
    ]);
  });

  it('keeps the field and shows the refusal of the server, in its own words', async () => {
    const wrapper = await mountFor('group');
    mock.refuse.set('/feedback-webhook', {
      status: 422,
      body: { title: 'Ongeldig', detail: 'Deze host is niet toegestaan.', code: 'WEBHOOK_HOST_NOT_ALLOWED' },
    });

    type(wrapper, URL_OK);
    await save(wrapper);
    await nextTick();
    expect(wrapper.find('[data-testid="feedback-webhook-url"]').attributes('disabled')).toBeDefined();
    await untilIdle();

    expect(wrapper.find('[data-testid="feedback-webhook-url"]').attributes('disabled')).toBeUndefined();
    expect(wrapper.find('[data-testid="feedback-webhook-url"]').attributes('value')).toBe(URL_OK);
    expect(critical(wrapper).attributes('text')).toBe('Kon de webhook niet opslaan');
    expect(critical(wrapper).attributes('supporting-text')).toBe('Deze host is niet toegestaan.');
    expect(form(wrapper).exists()).toBe(true);
  });

  it('gives its own sentence when the network fails', async () => {
    const wrapper = await mountFor('group');
    vi.stubGlobal('fetch', () => Promise.reject(new TypeError('network down')));

    type(wrapper, URL_OK);
    await save(wrapper);
    await untilIdle();

    expect(critical(wrapper).attributes('supporting-text')).toBe('Probeer het opnieuw.');
  });

  it('sends one call while the first is on its way', async () => {
    const wrapper = await mountFor('group');

    type(wrapper, URL_OK);
    void save(wrapper);
    void save(wrapper);
    await untilIdle();

    expect(mock.writes).toHaveLength(1);
  });

  it('reads the typed value from the element when the event carries none', async () => {
    const wrapper = await mountFor('group');
    const field = wrapper.find('[data-testid="feedback-webhook-url"]');
    (field.element as HTMLInputElement).value = URL_OK;

    field.element.dispatchEvent(new CustomEvent('input'));
    await save(wrapper);
    await untilIdle();

    expect(mock.writes).toHaveLength(1);
  });
});

describe('FeedbackWebhook: the language of the posts', () => {
  it.each(['group', 'site'] as const)('saves on change, without the URL, on a %s', async (level) => {
    mock.webhook[level] = OWN;
    const wrapper = await mountFor(level);

    await languageRow(wrapper, 'nl').trigger('change');
    expect(language(wrapper)).toBe('nl');
    // Not disabled: that would take the keyboard focus away.
    expect(languageRow(wrapper, 'en').attributes('disabled')).toBeUndefined();
    await untilIdle();

    expect(mock.writes.map(([, body]) => body)).toEqual([{ language: 'nl' }]);
    expect(language(wrapper)).toBe('nl');
    const notice = wrapper.find('nldd-notification[variant="success"]');
    expect(notice.attributes('text')).toBe('Taal opgeslagen');
    expect(notice.attributes('supporting-text')).toBe('Nieuwe berichten in Mattermost zijn in het Nederlands.');
  });

  it('sends a language chosen during a save after it', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');

    await languageRow(wrapper, 'nl').trigger('change');
    await languageRow(wrapper, 'en').trigger('change');
    await untilIdle();

    expect(mock.writes.map(([, body]) => body)).toEqual([{ language: 'nl' }, { language: 'en' }]);
    expect(language(wrapper)).toBe('en');
    expect(wrapper.find('nldd-notification[variant="success"]').attributes('supporting-text')).toBe(
      'Nieuwe berichten in Mattermost zijn in het Engels.',
    );
  });

  it('sends nothing for the language it already has', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');

    await languageRow(wrapper, 'en').trigger('change');
    await untilIdle();

    expect(mock.writes).toEqual([]);
  });

  it('goes back to the old language and says why when saving fails', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');
    mock.refuse.set('/feedback-webhook', { status: 403, body: { title: 'Geen toegang', detail: 'Alleen beheerders.' } });

    await languageRow(wrapper, 'nl').trigger('change');
    await untilIdle();

    expect(language(wrapper)).toBe('en');
    expect(critical(wrapper).attributes('text')).toBe('Kon de taal niet opslaan');
    expect(critical(wrapper).attributes('supporting-text')).toBe('Alleen beheerders.');
  });

  it('gives its own sentence when the network fails', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');
    vi.stubGlobal('fetch', () => Promise.reject(new TypeError('network down')));

    await languageRow(wrapper, 'nl').trigger('change');
    await untilIdle();

    expect(critical(wrapper).attributes('supporting-text')).toBe('Probeer het opnieuw.');
  });
});

describe('FeedbackWebhook: a test message', () => {
  function testButton(wrapper: Wrapper) {
    return wrapper.find('[data-testid="feedback-webhook-test"]');
  }

  it.each([
    ['group', '/-/api/v1/groups/team-aurora/feedback-webhook/test'],
    ['site', '/-/api/v1/sites/team-aurora/website/feedback-webhook/test'],
  ] as const)('sends one to the channel of a %s and says where to look', async (level, path) => {
    mock.webhook[level] = OWN;
    const wrapper = await mountFor(level);
    expect(testButton(wrapper).attributes('text')).toBe('Testbericht sturen');

    await testButton(wrapper).trigger('click');
    await untilIdle();

    expect(mock.writes).toEqual([[path, null]]);
    const notice = wrapper.find('nldd-notification[variant="success"]');
    expect(notice.attributes('text')).toBe('Testbericht verstuurd');
    expect(notice.attributes('supporting-text')).toBe('Kijk in het Mattermost-kanaal of het er staat.');
  });

  it('sends one message for two quick clicks', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');

    void testButton(wrapper).trigger('click');
    void testButton(wrapper).trigger('click');
    await nextTick();
    expect(testButton(wrapper).attributes('loading')).toBeDefined();
    await untilIdle();
    expect(testButton(wrapper).attributes('loading')).toBeUndefined();
    expect(mock.writes).toHaveLength(1);

    await testButton(wrapper).trigger('click');
    await untilIdle();
    expect(mock.writes).toHaveLength(2);
  });

  it('is not offered without a channel here, the one of the group included', async () => {
    mock.webhook.site = { ...mock.webhook.site, groupHost: 'groep.example.nl' };

    expect(testButton(await mountFor('site')).exists()).toBe(false);
    expect(testButton(await mountFor('group')).exists()).toBe(false);
  });

  it('shows what the server says when the message does not arrive', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');
    mock.refuse.set('/feedback-webhook/test', {
      status: 409,
      body: { title: 'Conflict', detail: 'Mattermost heeft het bericht geweigerd.', code: 'WEBHOOK_REFUSED' },
    });

    await testButton(wrapper).trigger('click');
    await untilIdle();

    expect(critical(wrapper).attributes('text')).toBe('Kon het testbericht niet versturen');
    expect(critical(wrapper).attributes('supporting-text')).toBe('Mattermost heeft het bericht geweigerd.');
  });

  it('gives its own sentence when the network fails', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');
    vi.stubGlobal('fetch', () => Promise.reject(new TypeError('network down')));

    await testButton(wrapper).trigger('click');
    await untilIdle();

    expect(critical(wrapper).attributes('supporting-text')).toBe('Probeer het opnieuw.');
  });
});

describe('FeedbackWebhook: removing', () => {
  it('asks first, and removes only when confirmed', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');
    const modal = () => wrapper.findComponent(ConfirmModal);
    expect(modal().props('open')).toBe(false);

    await wrapper.find('[data-testid="feedback-webhook-remove"]').trigger('click');
    expect(modal().props('open')).toBe(true);
    expect(modal().props('title')).toBe('De webhook verwijderen?');
    expect(mock.writes).toEqual([]);

    modal().vm.$emit('close');
    await nextTick();
    expect(modal().props('open')).toBe(false);
    expect(mock.writes).toEqual([]);

    await wrapper.find('[data-testid="feedback-webhook-remove"]').trigger('click');
    modal().vm.$emit('confirm');
    await untilIdle();

    expect(mock.writes).toEqual([['/-/api/v1/groups/team-aurora/feedback-webhook', null]]);
    expect(status(wrapper)).toBeNull();
    expect(form(wrapper).exists()).toBe(true);
    expect(wrapper.find('[data-testid="feedback-webhook-remove"]').exists()).toBe(false);
    expect(wrapper.find('nldd-notification[variant="success"]').attributes('text')).toBe('Webhook verwijderd');
    expect(modal().props('open')).toBe(false);
  });

  it('gives the focus to the form once the dialog has closed after a removal, and not before', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');
    const dialog = () => wrapper.findComponent(ConfirmModal).vm;
    const frame = () => new Promise(requestAnimationFrame);

    await wrapper.find('[data-testid="feedback-webhook-remove"]').trigger('click');
    dialog().$emit('close');
    await frame();
    await frame();
    expect(focus).not.toHaveBeenCalled();

    await wrapper.find('[data-testid="feedback-webhook-remove"]').trigger('click');
    dialog().$emit('confirm');
    await untilIdle();
    await frame();
    await frame();
    expect(focus).not.toHaveBeenCalled();

    dialog().$emit('close');
    await vi.waitFor(() =>
      expect(lastFocused()).toBe(wrapper.find('[data-testid="feedback-webhook-url"]').element),
    );
  });

  it('falls back to the channel of the group on a site, which the answer names', async () => {
    mock.webhook.site = { ...OWN, groupHost: 'groep.example.nl' };
    const wrapper = await mountFor('site');

    await wrapper.find('[data-testid="feedback-webhook-remove"]').trigger('click');
    expect(wrapper.findComponent(ConfirmModal).props('text')).toContain('in het kanaal van de groep');
    wrapper.findComponent(ConfirmModal).vm.$emit('confirm');
    await untilIdle();

    expect(mock.writes).toEqual([['/-/api/v1/sites/team-aurora/website/feedback-webhook', null]]);
    expect(status(wrapper)).toContain('van de groep op groep.example.nl');
  });

  it('keeps the channel and shows why when removing fails', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');
    mock.refuse.set('/feedback-webhook', {
      status: 500,
      body: { title: 'Serverfout', detail: 'Even geduld.' },
    });

    await wrapper.find('[data-testid="feedback-webhook-remove"]').trigger('click');
    wrapper.findComponent(ConfirmModal).vm.$emit('confirm');
    await untilIdle();

    expect(critical(wrapper).attributes('text')).toBe('Kon de webhook niet verwijderen');
    expect(critical(wrapper).attributes('supporting-text')).toBe('Even geduld.');
    expect(wrapper.find('[data-testid="feedback-webhook-remove"]').exists()).toBe(true);
  });

  it('gives its own sentence when the network fails while removing', async () => {
    mock.webhook.group = OWN;
    const wrapper = await mountFor('group');
    vi.stubGlobal('fetch', () => Promise.reject(new TypeError('network down')));

    await wrapper.find('[data-testid="feedback-webhook-remove"]').trigger('click');
    wrapper.findComponent(ConfirmModal).vm.$emit('confirm');
    await untilIdle();

    expect(critical(wrapper).attributes('supporting-text')).toBe('Probeer het opnieuw.');
  });
});
