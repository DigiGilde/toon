/**
 * Axe check for the group page. Separate from Group.test.ts because
 * this registers the real @nldd/design-system custom elements (needed for
 * correct ARIA and roles); that changes how Vue applies attribute versus
 * property bindings, and would break the attribute-based assertions in
 * Group.test.ts if it lived in the same file.
 */
import '@nldd/design-system';

import { flushPromises, mount } from '@vue/test-utils';
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { defineComponent, h } from 'vue';
import { createMemoryHistory, createRouter, RouterView } from 'vue-router';

import { makeMockBackend, type MockBackend } from './mock-api';
import TabSettings from '../src/components/group/TabSettings.vue';
import TabMembers from '../src/components/group/TabMembers.vue';
import TabSites from '../src/components/group/TabSites.vue';
import { fireDetailEvent } from '../src/components/site/testHelpers';
import { _resetCurrentMemberCache } from '../src/composables/currentMember';
import Group from '../src/pages/Group.vue';

/**
 * jsdom 25 reflects the ARIA properties of ElementInternals onto a
 * `_internalContentAttributeMap` it never creates itself, so writing throws a
 * TypeError. nldd-file-field sets `internals.ariaLabel` in its willUpdate as
 * soon as it is attached to the document, and that error comes back as an
 * unhandled rejection that fails the run. Plain properties instead of the
 * reflectors, just as in tests/site-axe.test.ts.
 */
{
  const proto = (globalThis as { ElementInternals?: { prototype: object } }).ElementInternals
    ?.prototype;
  for (const name of proto ? Object.getOwnPropertyNames(proto) : []) {
    if (name !== 'role' && !name.startsWith('aria')) continue;
    Object.defineProperty(proto, name, { value: null, writable: true, configurable: true });
  }
}

/**
 * jsdom has no dialog: showModal() and close() are not there, and
 * nldd-modal-dialog calls both. Open and closed is all that is needed for axe
 * to see the dialog or not.
 */
{
  const proto = HTMLDialogElement.prototype;
  proto.showModal ??= function showModal(this: HTMLDialogElement) {
    this.setAttribute('open', '');
  };
  proto.close ??= function close(this: HTMLDialogElement) {
    this.removeAttribute('open');
  };
}

let backend: MockBackend;

const AXE_OPTIONS: axe.RunOptions = {
  rules: {
    // jsdom has no renderer or canvas; contrast is covered by the design
    // system's own tokens, not per page.
    'color-contrast': { enabled: false },
    // A standalone page without the surrounding App shell (skip link, main landmark).
    region: { enabled: false },
    'landmark-one-main': { enabled: false },
  },
};

beforeEach(() => {
  backend = makeMockBackend();
  vi.stubGlobal('fetch', backend.fetch);
  // Module-level session cache: a test that signs in as someone else must not
  // leave that member behind for the next one.
  _resetCurrentMemberCache();
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = '';
});

const Host = defineComponent({ render: () => h(RouterView) });

// Through a RouterView, because the tabs are child routes: without that parent
// the router-view in Group.vue would resolve the page itself all over again.
async function mountGroup(path: string, stubs: Record<string, boolean> = {}) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        path: '/:group',
        component: Group,
        children: [
          { path: '', name: 'group-sites', component: TabSites },
          { path: '-/members', name: 'group-members', component: TabMembers },
          { path: '-/settings', name: 'group-settings', component: TabSettings },
        ],
      },
    ],
  });
  await router.push(path);
  await router.isReady();
  return mount(Host, { global: { plugins: [router], stubs }, attachTo: document.body });
}

describe('axe: group page', () => {
  it.each([
    ['Sites', '/team-aurora'],
    ['Members', '/team-aurora/-/members'],
    ['Settings', '/team-aurora/-/settings'],
  ])('has no violations on the %s tab of a filled group', async (_name, path) => {
    const wrapper = await mountGroup(path);
    await flushPromises();

    const result = await axe.run(wrapper.element, AXE_OPTIONS);
    expect(result.violations).toEqual([]);
    wrapper.unmount();
  });

  it('has no violations on the settings for an editor (the name as text)', async () => {
    // lid-3 (Ada Vermeer) is editor on team-aurora: no form, no danger zone.
    backend.data.loggedInMemberId = 'lid-3';
    const wrapper = await mountGroup('/team-aurora/-/settings');
    await flushPromises();

    expect(wrapper.find('[data-testid="group-name-text"]').exists()).toBe(true);
    const result = await axe.run(wrapper.element, AXE_OPTIONS);
    expect(result.violations).toEqual([]);
    wrapper.unmount();
  });

  it('has no violations on the settings with a refused name at the field', async () => {
    const wrapper = await mountGroup('/team-aurora/-/settings');
    await flushPromises();

    fireDetailEvent(wrapper.find('[data-testid="group-name"]').element, 'input', {
      value: 'a'.repeat(201),
    });
    await wrapper.find('[data-testid="group-name-form"]').trigger('submit');
    await flushPromises();

    expect(wrapper.find('[data-testid="group-name"]').attributes('invalid')).toBeDefined();
    expect(wrapper.find('nldd-validation-item#group-settings-name-server').text()).toBe(
      'Een naam is hoogstens 200 tekens lang',
    );
    const result = await axe.run(wrapper.element, AXE_OPTIONS);
    expect(result.violations).toEqual([]);
    wrapper.unmount();
  });

  it('has no violations on the settings with an old address that still redirects', async () => {
    backend.data.groups[0]!.previousSlugs = [
      { slug: 'team-oud', redirectsUntil: '2099-11-06T23:00:00Z' },
    ];
    const wrapper = await mountGroup('/team-aurora/-/settings');
    await flushPromises();

    expect(wrapper.find('[data-testid="group-address-restore-team-oud"]').exists()).toBe(true);
    const result = await axe.run(wrapper.element, AXE_OPTIONS);
    expect(result.violations).toEqual([]);
    wrapper.unmount();
  });

  it('has no violations on the settings with the confirmation of an address change open', async () => {
    const wrapper = await mountGroup('/team-aurora/-/settings', { teleport: true });
    await flushPromises();

    await wrapper.find('[data-testid="group-address-start"]').trigger('click');
    await flushPromises();
    fireDetailEvent(wrapper.find('[data-testid="group-address"]').element, 'input', {
      value: 'aurora',
    });
    await wrapper.find('[data-testid="group-address-form"]').trigger('submit');
    await flushPromises();

    const dialog = wrapper.find('section[aria-labelledby="heading-group-address"] nldd-modal-dialog');
    expect(dialog.attributes('accessible-label')).toBe(
      'Adres van groep team-aurora wijzigen in aurora?',
    );
    expect(dialog.element.shadowRoot?.querySelector('dialog')?.hasAttribute('open')).toBe(true);
    const result = await axe.run(wrapper.element, AXE_OPTIONS);
    expect(result.violations).toEqual([]);
    wrapper.unmount();
  });

  it('has no violations on the settings with a refused address at the field', async () => {
    const wrapper = await mountGroup('/team-aurora/-/settings', { teleport: true });
    await flushPromises();
    await backend.fetch('/-/api/v1/groups', {
      method: 'POST',
      body: JSON.stringify({ name: 'Aurora', slug: 'aurora' }),
    });

    await wrapper.find('[data-testid="group-address-start"]').trigger('click');
    await flushPromises();
    fireDetailEvent(wrapper.find('[data-testid="group-address"]').element, 'input', {
      value: 'aurora',
    });
    await wrapper.find('[data-testid="group-address-form"]').trigger('submit');
    await flushPromises();
    await wrapper
      .find('section[aria-labelledby="heading-group-address"] [data-testid="confirm-continue"]')
      .trigger('click');
    await flushPromises();
    await wrapper
      .find('section[aria-labelledby="heading-group-address"] nldd-modal-dialog')
      .trigger('close');
    await flushPromises();

    expect(wrapper.find('[data-testid="group-address"]').attributes('invalid')).toBeDefined();
    expect(wrapper.find('nldd-validation-item#group-address-server').text()).toBe(
      'Dit adres is al in gebruik of was kort geleden van een andere groep. Kies een ander adres.',
    );
    const result = await axe.run(wrapper.element, AXE_OPTIONS);
    expect(result.violations).toEqual([]);
    wrapper.unmount();
  });

  it('has no violations on an empty group', async () => {
    backend.data.groups.push({ slug: 'leeg', name: 'Lege groep', defaultAccess: { base: 'public', keys: false, invitees: false }, previousSlugs: [] });
    const wrapper = await mountGroup('/leeg');
    await flushPromises();

    const result = await axe.run(wrapper.element, AXE_OPTIONS);
    expect(result.violations).toEqual([]);
    wrapper.unmount();
  });

  it('has no violations on the error state (unknown group)', async () => {
    const wrapper = await mountGroup('/onbekend');
    await flushPromises();

    const result = await axe.run(wrapper.element, AXE_OPTIONS);
    expect(result.violations).toEqual([]);
    wrapper.unmount();
  });
});
