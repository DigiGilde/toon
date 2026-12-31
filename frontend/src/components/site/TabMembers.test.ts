import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { makeMockBackend, type MockBackend } from '../../../tests/mock-api';
import { _resetCurrentMemberCache } from '@/composables/currentMember';
import { SEARCH_DEBOUNCE_MS } from '@/composables/memberSearch';
import TabMembers from './TabMembers.vue';
import { provideSiteGroup, serverErrorFetch, untilIdle } from './testHelpers';

let backend: MockBackend;

beforeEach(() => {
  // Module-level session cache: every test starts with a fresh /me.
  _resetCurrentMemberCache();
  backend = makeMockBackend();
  vi.stubGlobal('fetch', backend.fetch);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function makeWrapper() {
  return mount(TabMembers, {
    props: { group: 'team-aurora', site: 'website' },
    global: { stubs: { teleport: true }, provide: provideSiteGroup(backend) },
  });
}

type Wrapper = ReturnType<typeof makeWrapper>;

function inheritedNames(wrapper: Wrapper): (string | undefined)[] {
  return wrapper
    .find('[data-testid="members-via-group-list"]')
    .findAll('nldd-table-row:not([slot="header"])')
    .map((row) => row.find('nldd-text-cell').attributes('text'));
}

function siteRows(wrapper: Wrapper) {
  return wrapper.find('[data-testid="members-list"]').findAll('nldd-table-row:not([slot="header"])');
}

function siteRowTexts(wrapper: Wrapper): (string | undefined)[][] {
  return siteRows(wrapper).map((row) =>
    row.findAll('nldd-text-cell').map((cell) => cell.attributes('text')),
  );
}

/** Scoped to the row: every row carries its own menu in the light DOM. */
async function runAction(wrapper: Wrapper, identifier: string, testid: string): Promise<void> {
  const row = siteRows(wrapper).find((candidate) => candidate.html().includes(identifier));
  expect(row, `row for ${identifier} is missing`).toBeDefined();
  row!.find(`[data-testid="${testid}"]`).element.dispatchEvent(new CustomEvent('select'));
  await untilIdle();
}

async function fillInAndSubmit(wrapper: Wrapper, value: string): Promise<void> {
  const field = wrapper.find('nldd-combo-box[name="identifier"]').element;
  field.dispatchEvent(new CustomEvent('input', { detail: { value } }));
  // Only a pick is an identifier: the combo box reports one as a `change`.
  field.dispatchEvent(new CustomEvent('change', { detail: { value } }));
  await wrapper.find('[data-testid="site-role-form"]').trigger('submit');
  await untilIdle();
}

describe('TabMembers', () => {
  it('fetches everyone who has access to this site and splits them over the two blocks', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    expect(wrapper.find('[data-testid="members-via-group"]').attributes('text')).toBe(
      '2 leden via de groep Team Aurora',
    );
    expect(inheritedNames(wrapper)).toEqual(['Bea Heerder', 'Ada Vermeer']);
    // Zoë is reader in the group and admin on this site: admin counts.
    expect(siteRowTexts(wrapper)).toEqual([
      ['Zoë de Wit', 'Beheerder'],
      ['Wim Weg', 'Redacteur'],
    ]);
  });

  it('gives an existing member a role on only this site', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    await fillInAndSubmit(wrapper, 'oud@voorbeeld.nl');

    expect(siteRowTexts(wrapper)).toContainEqual(['Karel Oud', 'Lezer']);
    expect(backend.data.siteRoles).toContainEqual({
      groupSlug: 'team-aurora',
      siteSlug: 'website',
      identifier: 'oud@voorbeeld.nl',
      role: 'reader',
    });
  });

  it('leaves a group member in the via-group block after removing the site role', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    await runAction(wrapper, 'zoe@voorbeeld.nl', 'site-role-remove-zoe@voorbeeld.nl');
    await wrapper.find('[data-testid="confirm-continue"]').trigger('click');
    await untilIdle();

    expect(siteRowTexts(wrapper)).toEqual([['Wim Weg', 'Redacteur']]);
    expect(inheritedNames(wrapper)).toContain('Zoë de Wit');
    expect(wrapper.find('[data-testid="members-via-group"]').attributes('text')).toBe(
      '3 leden via de groep Team Aurora',
    );
  });

  it('reports that someone must have logged in themselves first', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    await fillInAndSubmit(wrapper, 'nooit-ingelogd@voorbeeld.nl');

    expect(siteRows(wrapper)).toHaveLength(2);
    expect(wrapper.find('nldd-notification').attributes('supporting-text')).toBe(
      'Onbekend lid. Diegene moet eerst zelf inloggen op het beheer.',
    );
  });

  it('changes the role of an existing site member in place', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    await runAction(wrapper, 'weg@voorbeeld.nl', 'site-role-weg@voorbeeld.nl-reader');

    expect(siteRowTexts(wrapper)).toContainEqual(['Wim Weg', 'Lezer']);
    expect(backend.data.siteRoles).toContainEqual({
      groupSlug: 'team-aurora',
      siteSlug: 'website',
      identifier: 'weg@voorbeeld.nl',
      role: 'reader',
    });
  });

  it('drops a site-only member entirely once the site role is removed', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    await runAction(wrapper, 'weg@voorbeeld.nl', 'site-role-remove-weg@voorbeeld.nl');
    await wrapper.find('[data-testid="confirm-continue"]').trigger('click');
    await untilIdle();

    expect(siteRowTexts(wrapper)).toEqual([['Zoë de Wit', 'Beheerder']]);
    expect(inheritedNames(wrapper)).not.toContain('Wim Weg');
  });

  it('reports a server error while loading the members', async () => {
    vi.stubGlobal('fetch', serverErrorFetch());
    const wrapper = makeWrapper();
    await untilIdle();

    expect(wrapper.find('nldd-banner').attributes('text')).toBe('Serverfout');
  });

  it('searches the site itself for suggestions as the group does', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      const wrapper = makeWrapper();
      await untilIdle();

      wrapper
        .find('nldd-combo-box[name="identifier"]')
        .element.dispatchEvent(new CustomEvent('input', { detail: { value: 'Sanne' } }));
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
      await flushPromises();

      expect(
        wrapper
          .find('[data-testid="site-role-suggestions"]')
          .findAll('nldd-menu-item')
          .map((item) => item.attributes('value')),
      ).toContain('sanne@voorbeeld.nl');
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('TabMembers (who may change it)', () => {
  function form(wrapper: Wrapper): boolean {
    return wrapper.find('[data-testid="site-role-form"]').exists();
  }

  it('only shows the list to an editor', async () => {
    backend.data.loggedInMemberId = 'lid-3';
    const wrapper = makeWrapper();
    await untilIdle();

    expect(form(wrapper)).toBe(false);
    expect(wrapper.find('[data-testid="members-read-only"]').exists()).toBe(true);
    expect(siteRows(wrapper)).toHaveLength(2);
  });

  it('offers the form to a reader of the group who is admin of this site', async () => {
    backend.data.loggedInMemberId = 'lid-4';
    const wrapper = makeWrapper();
    await untilIdle();

    expect(form(wrapper)).toBe(true);
  });

  it('only shows the list to a platform admin without a role here', async () => {
    // Mirrors the server, which lets a platform admin manage a group and not a site.
    backend.data.groupMembers = backend.data.groupMembers.filter((l) => l.memberId !== 'lid-1');
    const wrapper = makeWrapper();
    await untilIdle();

    expect(form(wrapper)).toBe(false);
  });

  it('keeps the form while the role is unknown, since the server still decides', async () => {
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) =>
      String(input instanceof Request ? input.url : input).endsWith('/me')
        ? serverErrorFetch()(input, init)
        : backend.fetch(input, init),
    );
    const wrapper = makeWrapper();
    await untilIdle();

    expect(form(wrapper)).toBe(true);
    expect(siteRows(wrapper)).toHaveLength(2);
  });
});

describe('TabMembers (the way to the group)', () => {
  function groupLink(wrapper: Wrapper): boolean {
    return wrapper.find('[data-testid="members-to-group"]').exists();
  }

  it('links a member of the group to its members', async () => {
    backend.data.loggedInMemberId = 'lid-4';
    const wrapper = makeWrapper();
    await untilIdle();

    expect(groupLink(wrapper)).toBe(true);
  });

  it('does not link someone with a role on this site alone to a page that refuses them', async () => {
    backend.data.siteRoles.push({
      groupSlug: 'team-aurora',
      siteSlug: 'website',
      identifier: 'sanne@voorbeeld.nl',
      role: 'admin',
    });
    backend.data.loggedInMemberId = 'lid-6';
    const wrapper = makeWrapper();
    await untilIdle();

    expect(groupLink(wrapper)).toBe(false);
    expect(inheritedNames(wrapper)).toEqual(['Bea Heerder', 'Ada Vermeer']);
  });
});
