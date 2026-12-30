import { mount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { makeMockBackend, MOCK_CONTENT_BASE, type MockBackend } from '../../../tests/mock-api';
import TabPreviews from './TabPreviews.vue';
import { feedbackRouter, serverErrorFetch, untilIdle } from './testHelpers';

let backend: MockBackend;

beforeEach(() => {
  backend = makeMockBackend();
  vi.stubGlobal('fetch', backend.fetch);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function makeWrapper(router = feedbackRouter('/team-aurora/website/previews')) {
  return mount(TabPreviews, {
    props: { group: 'team-aurora', site: 'website', contentBase: MOCK_CONTENT_BASE },
    global: { plugins: [router] },
  });
}

/** A menu item fires `select`, not `click`. */
async function runAction(wrapper: ReturnType<typeof makeWrapper>, testid: string): Promise<void> {
  const item = wrapper.find(`[data-testid="${testid}"]`);
  expect(item.exists(), `action "${testid}" is missing`).toBe(true);
  item.element.dispatchEvent(new CustomEvent('select'));
  await untilIdle();
}

describe('TabPreviews: states', () => {
  it('shows the ref as the link to the preview, last updated and expiry date (filled)', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    const row = wrapper.find('[data-testid="preview-pr-42"]');
    expect(row.exists()).toBe(true);
    const link = row.find('nldd-title-cell > p > nldd-link');
    expect(link.text()).toBe('pr-42');
    // The API returns a content path; the link belongs absolute on the content host.
    expect(link.attributes('href')).toBe(
      'https://sites.toon.test/team-aurora/website/_preview/pr-42/',
    );
    expect(link.attributes('target')).toBe('_blank');
    expect(row.html()).toContain('Bijgewerkt');
    expect(row.html()).toContain('Vervalt');
  });

  it('renders the rows with controls as a form list, with the preview icon', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    const list = wrapper.find('nldd-list');
    expect(list.attributes('type')).toBe('form');
    expect(
      wrapper.find('[data-testid="preview-pr-42"]').find('nldd-icon-cell').attributes('icon'),
    ).toBe('git-pull-request');
  });

  it('drops the icon and the space after it in a narrow list, not a cell with content', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    // At 320 px the row does not fit with them, and the row menu runs over the
    // edge of the list.
    const cells = [...wrapper.find('[data-testid="preview-pr-42"]').element.children];
    expect(cells.map((cell) => cell.getAttribute('hide-below'))).toEqual([
      '20rem',
      '20rem',
      null,
      null,
      null,
      null,
    ]);
  });

  it('shows the empty state without previews', async () => {
    backend.data.previews = [];

    const wrapper = makeWrapper();
    await untilIdle();

    const empty = wrapper.find('nldd-inline-dialog[data-testid="previews-empty"]');
    expect(empty.exists()).toBe(true);
    expect(empty.attributes('text')).toBe('Geen previews');
    expect(empty.attributes('icon')).toBe('git-pull-request');
    expect(empty.attributes('supporting-text')).toContain('tabblad Deploy');
  });

  it('shows an error message on a server error', async () => {
    vi.stubGlobal('fetch', serverErrorFetch());

    const wrapper = makeWrapper();
    await untilIdle();

    expect(wrapper.html()).toContain('Serverfout');
  });
});

describe('TabPreviews: actions', () => {
  it('sets a base override via the row menu', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    expect(backend.data.previews[0]!.accessOverride).toEqual({
      base: 'nobody',
      keys: false,
      invitees: true,
    });
    // The set value shows as an overline on the row, not just in the menu.
    expect(wrapper.find('nldd-title-cell').attributes('overline')).toBe(
      'Toegang: Alleen genodigden',
    );
    // Exactly one option is checked: it is a radio group over the base.
    const checked = wrapper
      .findAll('nldd-menu-item[type="radio"]')
      .filter((item) => item.attributes('selected') !== undefined);
    expect(checked.map((item) => item.attributes('text'))).toEqual(['Alleen via een link of uitnodiging']);

    await runAction(wrapper, 'override-pr-42-public');

    // Choosing a base sets the whole override, so the exceptions turn off:
    // a half override would be a base from the preview with exceptions
    // from the site, and that does not exist.
    expect(backend.data.previews[0]!.accessOverride).toEqual({
      base: 'public',
      keys: false,
      invitees: false,
    });
    expect(wrapper.find('nldd-title-cell').attributes('overline')).toBe('Toegang: Publiek');
  });

  it('turns on an exception to the override without touching the base', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    await runAction(wrapper, 'override-pr-42-keys');

    expect(backend.data.previews[0]!.accessOverride).toEqual({
      base: 'nobody',
      keys: true,
      invitees: true,
    });
    expect(wrapper.find('nldd-title-cell').attributes('overline')).toBe(
      'Toegang: Alleen geheime links en genodigden',
    );
  });

  it('toggles the invitees exception both ways', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    // Seeded with invitees already on: the first toggle turns it off.
    await runAction(wrapper, 'override-pr-42-invitees');
    expect(backend.data.previews[0]!.accessOverride).toMatchObject({ invitees: false });

    await runAction(wrapper, 'override-pr-42-invitees');
    expect(backend.data.previews[0]!.accessOverride).toMatchObject({ invitees: true });
  });

  it('does not offer the exceptions while the preview follows the site', async () => {
    backend.data.previews[0]!.accessOverride = null;
    const wrapper = makeWrapper();
    await untilIdle();

    // Without its own access there is nothing to widen, and turning it on
    // would silently pick a base that no one chose.
    expect(wrapper.find('[data-testid="override-pr-42-keys"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="override-pr-42-invitees"]').exists()).toBe(false);
  });

  it('removes the override with the "Zelfde als site" option', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    await runAction(wrapper, 'override-pr-42-site');

    expect(backend.data.previews[0]!.accessOverride).toBeNull();
    expect(wrapper.find('nldd-title-cell').attributes('overline')).toBe(
      'Toegang: Zelfde als site',
    );
  });

  it('leaves other previews untouched when one override is set', async () => {
    backend.data.previews.push({
      ...backend.data.previews[0]!,
      ref: 'pr-43',
      accessOverride: { base: 'sso', keys: false, invitees: false },
    });
    const wrapper = makeWrapper();
    await untilIdle();

    await runAction(wrapper, 'override-pr-42-public');

    expect(backend.data.previews[0]!.accessOverride).toEqual({
      base: 'public',
      keys: false,
      invitees: false,
    });
    expect(backend.data.previews[1]!.accessOverride).toEqual({
      base: 'sso',
      keys: false,
      invitees: false,
    });
  });

  it('removes a preview including its version', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    wrapper
      .find('[data-testid="delete-pr-42"]')
      .element.dispatchEvent(new CustomEvent('select'));
    await wrapper.vm.$nextTick();

    // Optimistic: the row is gone before the server has answered.
    expect(wrapper.find('[data-testid="preview-pr-42"]').exists()).toBe(false);

    await untilIdle();
    expect(backend.data.previews).toHaveLength(0);
    expect(backend.data.versions.some((v) => v.id === 'versie-preview-42')).toBe(false);
  });

  it('reverts a failed removal and reports it', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    vi.stubGlobal('fetch', serverErrorFetch());
    await runAction(wrapper, 'delete-pr-42');

    expect(wrapper.find('[data-testid="preview-pr-42"]').exists()).toBe(true);
    const notice = wrapper.find('nldd-notification[variant="critical"]');
    expect(notice.attributes('text')).toBe('Preview pr-42 niet verwijderd');
  });

  it('reverts a failed access change and reports it', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    vi.stubGlobal('fetch', serverErrorFetch());
    await runAction(wrapper, 'override-pr-42-public');

    expect(wrapper.find('nldd-title-cell').attributes('overline')).toBe(
      'Toegang: Alleen genodigden',
    );
    expect(wrapper.find('nldd-notification[variant="critical"]').exists()).toBe(true);
  });

  it('reports a generic failure when the access change throws something other than an ApiError', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    vi.stubGlobal('fetch', () => Promise.reject(new TypeError('network down')));
    await runAction(wrapper, 'override-pr-42-public');

    expect(wrapper.find('nldd-notification[variant="critical"]').attributes('supporting-text')).toBe(
      'Opslaan is niet gelukt.',
    );
  });
});

describe('TabPreviews: open feedback', () => {
  /** Open items on pr-42 beyond the one the mock has, and a resolved one, which does not count. */
  function addFeedback(open: number): void {
    const model = backend.data.feedback.find((item) => item.id === 'fb-1')!;
    for (let n = 0; n < open; n += 1) backend.data.feedback.push({ ...model, id: `open-${n}`, status: 'seen' });
  }

  function link(wrapper: ReturnType<typeof makeWrapper>) {
    return wrapper.find('[data-testid="preview-feedback-pr-42"]');
  }

  it('links a preview with one open item to the list of that preview', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    expect(link(wrapper).text()).toBe('1 open feedbackitem');
    expect(link(wrapper).attributes('href')).toBe('/team-aurora/website/feedback?target=preview&ref=pr-42');
    // In this tab: the list is a page of the admin interface, not of the site.
    expect(link(wrapper).attributes('target')).toBeUndefined();
  });

  it('counts more than one', async () => {
    addFeedback(2);
    const wrapper = makeWrapper();
    await untilIdle();

    expect(link(wrapper).text()).toBe('3 open feedbackitems');
  });

  it('says nothing about feedback on a preview without open items', async () => {
    backend.data.feedback = backend.data.feedback.filter((item) => item.status === 'resolved');
    const wrapper = makeWrapper();
    await untilIdle();

    expect(wrapper.find('[data-testid="preview-pr-42"]').exists()).toBe(true);
    expect(link(wrapper).exists()).toBe(false);
  });

  it('goes to the list inside the app on a plain click, onto the history', async () => {
    const router = feedbackRouter('/team-aurora/website/previews');
    const wrapper = makeWrapper(router);
    await untilIdle();

    const click = new MouseEvent('click', { button: 0, cancelable: true });
    link(wrapper).element.dispatchEvent(click);
    await untilIdle();

    expect(click.defaultPrevented).toBe(true);
    expect(router.currentRoute.value.fullPath).toBe('/team-aurora/website/feedback?target=preview&ref=pr-42');
    router.back();
    await untilIdle();
    expect(router.currentRoute.value.fullPath).toBe('/team-aurora/website/previews');
  });

  it('leaves a click that asks for a new tab to the browser', async () => {
    const router = feedbackRouter('/team-aurora/website/previews');
    const wrapper = makeWrapper(router);
    await untilIdle();

    const click = new MouseEvent('click', { button: 0, metaKey: true, cancelable: true });
    link(wrapper).element.dispatchEvent(click);
    await untilIdle();

    expect(click.defaultPrevented).toBe(false);
    expect(router.currentRoute.value.fullPath).toBe('/team-aurora/website/previews');
  });

  it('keeps the count of a preview whose access changed', async () => {
    const wrapper = makeWrapper();
    await untilIdle();

    wrapper.find('[data-testid="override-pr-42-site"]').element.dispatchEvent(new CustomEvent('select'));
    await untilIdle();

    expect(link(wrapper).text()).toBe('1 open feedbackitem');
  });
});
