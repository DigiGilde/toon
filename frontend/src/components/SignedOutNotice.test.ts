import '@nldd/design-system';

import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { acceptedChanges, signedOutRefusals } from '@/api/client';

import SignedOutNotice from './SignedOutNotice.vue';

let wrapper: ReturnType<typeof mount>;

async function refuse(): Promise<void> {
  signedOutRefusals.value += 1;
  await flushPromises();
  vi.runAllTimers();
  await flushPromises();
}

/** The notification moves itself out of the component, so look in the document. */
function shown(): Array<HTMLElement & Record<string, unknown>> {
  return [...document.querySelectorAll<HTMLElement & Record<string, unknown>>('[data-testid="signed-out-notice"]')];
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
  window.history.replaceState({}, '', '/team-aurora/website/access');
  wrapper = mount(SignedOutNotice, { attachTo: document.body });
});

afterEach(() => {
  wrapper.unmount();
  vi.useRealTimers();
  document.body.innerHTML = '';
});

describe('SignedOutNotice', () => {
  it('says nothing until a change is refused', () => {
    expect(shown()).toHaveLength(0);
  });

  it('says what happened, offers the login in a new tab, and stays until dismissed', async () => {
    await refuse();

    const [notice] = shown();
    expect(notice!.text).toBe('Je bent niet meer ingelogd');
    expect(notice!.supportingText).toContain('Je wijziging is niet opgeslagen.');
    expect(notice!.duration).toBe(0);
    const login = notice!.querySelector<HTMLElement & Record<string, unknown>>('[data-testid="sign-in-again"]')!;
    expect(login.getAttribute('slot')).toBe('actions');
    expect(login.target).toBe('_blank');
    // The current path, so the login ends where you were.
    expect(login.href).toBe('/-/login?returnTo=%2Fteam-aurora%2Fwebsite%2Faccess');

    notice!.dispatchEvent(new CustomEvent('dismiss'));
    await flushPromises();
    expect(shown()).toHaveLength(0);
  });

  it('shows one, however many changes are refused', async () => {
    await refuse();
    await refuse();

    expect(shown()).toHaveLength(1);
  });

  it('goes once a change is accepted, however the member signed in again', async () => {
    await refuse();

    acceptedChanges.value += 1;
    await flushPromises();

    expect(shown()).toHaveLength(0);
  });

  it('goes once the login is opened: coming back, it would no longer be true', async () => {
    await refuse();

    const login = shown()[0]!.querySelector<HTMLElement>('[data-testid="sign-in-again"]')!;
    login.addEventListener('click', (event) => event.preventDefault());
    login.click();
    await flushPromises();

    expect(shown()).toHaveLength(0);
  });
});
