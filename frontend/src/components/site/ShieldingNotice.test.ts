import { mount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { makeMockBackend, type MockBackend } from '../../../tests/mock-api';
import ShieldingNotice from './ShieldingNotice.vue';
import { serverErrorFetch, untilIdle } from './testHelpers';

let backend: MockBackend;

beforeEach(() => {
  backend = makeMockBackend();
  backend.data.sites[0]!.access = { base: 'site_team', keys: false, invitees: false };
  vi.stubGlobal('fetch', backend.fetch);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function notice(props: Record<string, unknown> = {}) {
  const wrapper = mount(ShieldingNotice, {
    props: { group: 'team-aurora', site: 'website', ...props },
  });
  await untilIdle();
  return wrapper;
}

describe('ShieldingNotice', () => {
  it.each([
    [['modules'], 'eigen modulescripts van de site, waardoor een pagina leeg kan blijven'],
    [['fonts'], 'eigen lettertypen van de site, waardoor tekst er anders uitziet'],
    [['modules', 'fonts'], 'eigen modulescripts en lettertypen van de site'],
  ])('says what does not load for %j, and both ways out', async (refused, words) => {
    backend.data.shieldingRefuses = refused;
    const wrapper = await notice();

    const banner = wrapper.find('[data-testid="shielding-notice"]');
    expect(banner.attributes('variant')).toBe('warning');
    const text = banner.attributes('supporting-text');
    expect(text).toContain(words);
    expect(text).toContain('de afscherming uitzetten, als je de inhoud vertrouwt');
    expect(text).toContain('openbaar maken, als iedereen de site mag zien');
    expect(wrapper.find('[data-testid="shielding-notice-to-access"]').attributes('href')).toBe(
      '/team-aurora/website/access',
    );
  });

  it('leaves out the button on the Access tab itself', async () => {
    backend.data.shieldingRefuses = ['modules'];
    const wrapper = await notice({ onAccessTab: true });

    expect(wrapper.find('[data-testid="shielding-notice"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="shielding-notice-to-access"]').exists()).toBe(false);
  });

  it('shows nothing when nothing is refused, or when the question fails', async () => {
    expect((await notice()).find('nldd-banner').exists()).toBe(false);

    vi.stubGlobal('fetch', serverErrorFetch());
    expect((await notice()).find('nldd-banner').exists()).toBe(false);
  });

  it('asks again when the state changes', async () => {
    const wrapper = await notice({ state: 1 });
    backend.data.shieldingRefuses = ['modules'];
    await wrapper.setProps({ state: 2 });
    await untilIdle();

    expect(wrapper.find('[data-testid="shielding-notice"]').exists()).toBe(true);
  });
});
