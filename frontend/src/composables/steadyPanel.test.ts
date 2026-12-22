import { mount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { defineComponent, h, nextTick, ref, type Component } from 'vue';
import { createMemoryHistory, createRouter, RouterView } from 'vue-router';

import { useLoader } from './loader';
import { useSteadyPanel } from './steadyPanel';

/** The height the panel measures; jsdom does no layout. */
let height = 0;
/** The height of the whole page, in a window of 900. */
let pageHeight = 0;
let frames: Map<number, FrameRequestCallback>;

beforeEach(() => {
  height = 0;
  pageHeight = 0;
  frames = new Map();
  let id = 0;
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(() => height);
  vi.spyOn(document.documentElement, 'scrollHeight', 'get').mockImplementation(() => pageHeight);
  vi.spyOn(document.documentElement, 'clientHeight', 'get').mockReturnValue(900);
  vi.stubGlobal('requestAnimationFrame', (run: FrameRequestCallback) => {
    frames.set(++id, run);
    return id;
  });
  vi.stubGlobal('cancelAnimationFrame', (gone: number) => frames.delete(gone));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Lets everything that waits for an answer run, and then the next frame. */
async function nextFrame(): Promise<void> {
  for (let i = 0; i < 6; i += 1) await nextTick();
  const due = [...frames.values()];
  frames.clear();
  for (const run of due) run(0);
}

function scrollTo(y: number): void {
  vi.stubGlobal('scrollY', y);
  window.dispatchEvent(new Event('scroll'));
}

/** What keeps the page high enough, beside the panel. */
function floor(): HTMLElement | null {
  return document.querySelector<HTMLElement>('body > div[style*="absolute"]');
}

/** A tab whose loads the test settles by hand, in the order they started. */
function loadingTab(inside?: Component) {
  const requests: { resolve: () => void; reject: (reason: unknown) => void }[] = [];
  let reload!: () => Promise<void>;
  const tab = defineComponent({
    setup() {
      const loader = useLoader(
        () => new Promise<void>((resolve, reject) => requests.push({ resolve, reject })),
        () => undefined,
      );
      reload = loader.reload;
      return () => (loader.loading.value || !inside ? h('p') : h(inside));
    },
  });
  return { tab, requests, reload: () => reload() };
}

const Plain = defineComponent({ render: () => h('p') });

async function mountPage(tabs: Record<string, Component>, first: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: Object.entries(tabs).map(([name, component]) => ({ path: `/${name}`, name, component })),
  });
  await router.push(`/${first}`);
  const shown = ref(true);
  const Page = defineComponent({
    setup() {
      const panel = ref<HTMLElement | null>(null);
      useSteadyPanel(panel);
      return () => (shown.value ? h('div', { ref: panel }, [h(RouterView)]) : h('span'));
    },
  });
  const wrapper = mount(Page, { global: { plugins: [router] } });
  const panel = wrapper.element as HTMLElement;
  panel.scrollIntoView = vi.fn();
  /** Opens a tab, up to where the page has been patched. */
  const open = async (name: string) => {
    await router.push(`/${name}`);
    await nextTick();
  };
  return { wrapper, router, open, shown, panel, held: () => panel.style.minHeight };
}

describe('useSteadyPanel', () => {
  it('leaves the panel alone when the page opens', async () => {
    const { tab } = loadingTab();
    height = 600;
    const { held } = await mountPage({ tab }, 'tab');
    await nextFrame();

    expect(held()).toBe('');
  });

  it('keeps the height of the old tab until the new one has loaded', async () => {
    const { tab, requests } = loadingTab();
    const { open, held } = await mountPage({ plain: Plain, tab }, 'plain');
    height = 600;
    await open('tab');
    await nextFrame();
    await nextFrame();
    expect(held()).toBe('600px');

    requests[0]!.resolve();
    await nextFrame();
    expect(held()).toBe('');
  });

  it('lets go within a frame of a tab that loads nothing', async () => {
    const { open, held } = await mountPage({ one: Plain, two: Plain }, 'one');
    height = 600;
    await open('two');
    expect(held()).toBe('600px');

    await nextFrame();
    expect(held()).toBe('');
  });

  it('lets go when the load fails', async () => {
    const { tab, requests } = loadingTab();
    const { open, held } = await mountPage({ plain: Plain, tab }, 'plain');
    height = 600;
    await open('tab');
    await nextFrame();

    requests[0]!.reject(new Error('down'));
    await nextFrame();
    expect(held()).toBe('');
  });

  it('lets go of a tab that was left before its load was done', async () => {
    const slow = loadingTab();
    const { open, held } = await mountPage({ plain: Plain, slow: slow.tab, other: Plain }, 'plain');
    height = 600;
    await open('slow');
    await nextFrame();
    await open('other');
    expect(held()).toBe('600px');

    await nextFrame();
    expect(held()).toBe('');

    // The answer nobody waits for any more changes nothing.
    slow.requests[0]!.resolve();
    await nextFrame();
    expect(held()).toBe('');
  });

  it('waits for the tab on screen, not for one that was passed by', async () => {
    const passed = loadingTab();
    const chosen = loadingTab();
    const { open, held } = await mountPage({ plain: Plain, passed: passed.tab, chosen: chosen.tab }, 'plain');
    height = 600;
    await open('passed');
    await nextFrame();
    await open('chosen');
    await nextFrame();

    passed.requests[0]!.resolve();
    await nextFrame();
    expect(held()).toBe('600px');

    chosen.requests[0]!.resolve();
    await nextFrame();
    expect(held()).toBe('');
  });

  it('waits for a part that starts loading once the tab itself has loaded', async () => {
    const part = loadingTab();
    const { tab, requests } = loadingTab(part.tab);
    const { open, held } = await mountPage({ plain: Plain, tab }, 'plain');
    height = 600;
    await open('tab');
    await nextFrame();
    requests[0]!.resolve();
    await nextFrame();
    expect(held()).toBe('600px');

    part.requests[0]!.resolve();
    await nextFrame();
    expect(held()).toBe('');
  });

  it('does not hold the panel for a later load of the same tab', async () => {
    const { tab, requests, reload } = loadingTab();
    const { held } = await mountPage({ tab }, 'tab');
    requests[0]!.resolve();
    await nextFrame();
    height = 600;
    void reload();
    await nextFrame();

    expect(requests).toHaveLength(2);
    expect(held()).toBe('');
  });

  it('stays as high as the scroll position needs below a short tab, less and less on the way up', async () => {
    const { open, held } = await mountPage({ long: Plain, short: Plain }, 'long');
    height = 1200;
    pageHeight = 1700;
    scrollTo(129.5);
    await open('short');
    await nextFrame();
    // 670 of the page is below the window: that much may go.
    expect(held()).toBe('530px');

    height = 530;
    pageHeight = 1030;
    scrollTo(40);
    expect(held()).toBe('440px');

    height = 440;
    pageHeight = 940;
    scrollTo(0);
    expect(held()).toBe('');
    // At the top it is done: scrolling the tab as it is changes nothing.
    scrollTo(20);
    expect(held()).toBe('');
  });

  it('holds nothing when the page is long enough without the panel', async () => {
    const { open, held } = await mountPage({ one: Plain, two: Plain }, 'one');
    height = 200;
    pageHeight = 1700;
    scrollTo(130);
    await open('two');
    await nextFrame();

    expect(held()).toBe('');
  });

  it('keeps the height of the old tab when the page scrolls during a load', async () => {
    const { tab, requests } = loadingTab();
    const { open, held } = await mountPage({ long: Plain, tab }, 'long');
    height = 1200;
    pageHeight = 1700;
    scrollTo(130);
    await open('tab');
    await nextFrame();
    scrollTo(60);
    expect(held()).toBe('1200px');

    requests[0]!.resolve();
    await nextFrame();
    expect(held()).toBe('460px');
  });

  it('keeps room to scroll down to the bottom of the window, whatever the page itself does', async () => {
    const { tab, requests } = loadingTab();
    const { open } = await mountPage({ long: Plain, tab }, 'long');
    height = 1200;
    pageHeight = 1700;
    scrollTo(129.5);
    expect(floor()).toBeNull();
    await open('tab');
    expect(floor()!.style.height).toBe('1030px');

    await nextFrame();
    scrollTo(60);
    expect(floor()!.style.height).toBe('960px');

    requests[0]!.resolve();
    await nextFrame();
    expect(floor()!.style.height).toBe('960px');
    height = 460;
    pageHeight = 960;
    scrollTo(0);
    expect(floor()).toBeNull();
  });

  it('shows the start of the panel after a link from far down, not after back or forward', async () => {
    const { open, panel, router } = await mountPage({ one: Plain, two: Plain }, 'one');
    const top = vi.spyOn(panel, 'getBoundingClientRect').mockReturnValue({ top: 285 } as DOMRect);
    await open('two');
    await nextFrame();
    expect(panel.scrollIntoView).not.toHaveBeenCalled();

    top.mockReturnValue({ top: -400 } as DOMRect);
    router.back();
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe('one'));
    await nextFrame();
    router.forward();
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe('two'));
    await nextFrame();
    expect(panel.scrollIntoView).not.toHaveBeenCalled();

    await open('one');
    await nextFrame();
    expect(panel.scrollIntoView).toHaveBeenCalledTimes(1);
  });

  it('has nothing to hold while the page shows no panel', async () => {
    const { open, shown, wrapper } = await mountPage({ one: Plain, two: Plain }, 'one');
    shown.value = false;
    await nextFrame();
    await open('two');
    await nextFrame();

    expect(wrapper.html()).toBe('<span></span>');
  });

  it('leaves no frame behind when the page goes away', async () => {
    const { wrapper, open } = await mountPage({ one: Plain, two: Plain }, 'one');
    await open('two');
    expect(frames.size).toBe(1);

    wrapper.unmount();
    expect(frames.size).toBe(0);
  });

  it('stops following the scroll position when the page goes away', async () => {
    const { wrapper, open } = await mountPage({ long: Plain, short: Plain }, 'long');
    height = 1200;
    pageHeight = 1700;
    scrollTo(130);
    await open('short');
    await nextFrame();
    const panel = wrapper.element as HTMLElement;
    wrapper.unmount();

    expect(floor()).toBeNull();
    panel.style.minHeight = '1px';
    scrollTo(0);
    expect(panel.style.minHeight).toBe('1px');
  });
});
