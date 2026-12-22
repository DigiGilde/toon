import {
  inject,
  onBeforeUnmount,
  provide,
  shallowReactive,
  watch,
  type InjectionKey,
  type Ref,
} from 'vue';
import { useRoute, useRouter } from 'vue-router';

/** The first loads under way in the tab on screen. */
const FIRST_LOADS: InjectionKey<Set<symbol>> = Symbol('first loads of the tab');

/**
 * Keeps the scroll position when the panel below a tab bar gets another tab.
 * A browser takes it back to what the page is high enough for, and between
 * two tabs the page is short: a tab shows little until it has loaded, and
 * even one that loads nothing is half filled for a moment, which counts as
 * soon as a component measures itself while it is being put in.
 *
 * So the panel keeps the height of the old tab until the new one has loaded.
 * From then on it is at least as high as the scroll position needs, which is
 * less and less on the way up: below a short tab the footer sits at the
 * bottom of the window, as on any short page.
 *
 * Only when the panel starts above the window does the page scroll, to that
 * start. The tab bar is out of view then, so it was a link further down that
 * led here. The back and forward buttons sit outside the page, and leave it
 * where it is.
 */
export function useSteadyPanel(panel: Ref<HTMLElement | null>): void {
  const route = useRoute();
  const router = useRouter();
  const loads = shallowReactive(new Set<symbol>());
  provide(FIRST_LOADS, loads);
  let frame = 0;
  /** The tab has changed, and its first frame is still to come. */
  let changed = false;

  let popped = false;
  let byHistory = false;
  const stopListening = router.options.history.listen(() => {
    popped = true;
  });

  // Reaches down to the bottom of the window. The panel alone does not do:
  // the breadcrumbs in the footer are away for a moment as well, and Safari
  // goes to the top of a page that is only just high enough.
  const floor = document.createElement('div');
  Object.assign(floor.style, { position: 'absolute', top: '0', width: '1px', visibility: 'hidden' });

  function follow(): void {
    const y = Math.ceil(window.scrollY);
    const root = document.documentElement;
    floor.style.height = `${y + root.clientHeight}px`;
    if (changed || loads.size > 0 || !panel.value) return;
    // What sticks out below the window is not needed to stay here.
    const needed = panel.value.offsetHeight - (root.scrollHeight - root.clientHeight - y);
    if (y > 0 && needed > 0) panel.value.style.minHeight = `${needed}px`;
    else letGo();
  }

  function letGo(): void {
    window.removeEventListener('scroll', follow);
    floor.remove();
    if (panel.value) panel.value.style.minHeight = '';
  }

  // Before anything in the page is patched: Safari may lose the position over
  // the first change already.
  const removeHook = router.afterEach((to, from, failure) => {
    byHistory = popped;
    popped = false;
    if (failure || to.name === from.name || !panel.value) return;
    changed = true;
    follow();
    document.body.append(floor);
    panel.value.style.minHeight = `${panel.value.offsetHeight}px`;
    window.addEventListener('scroll', follow, { passive: true });
  });

  // A frame later the components of the new tab have drawn themselves. A load
  // that started in the meantime comes back here when it is done.
  watch(
    [() => route.name, () => loads.size],
    () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (changed && !byHistory && panel.value && panel.value.getBoundingClientRect().top < 0) {
          panel.value.scrollIntoView();
        }
        changed = false;
        if (floor.isConnected) follow();
      });
    },
    { flush: 'post' },
  );

  onBeforeUnmount(() => {
    stopListening();
    removeHook();
    cancelAnimationFrame(frame);
    letGo();
  });
}

/**
 * For what loads inside a tab: the returned function keeps the panel steady
 * for as long as the load takes, failed or not, or until the tab goes away.
 * Outside a tab it does nothing.
 */
export function usePanelLoad(): (load: Promise<void>) => Promise<void> {
  const loads = inject(FIRST_LOADS, null);
  const key = Symbol('load');
  onBeforeUnmount(() => loads?.delete(key));

  return async (load) => {
    loads?.add(key);
    try {
      await load;
    } finally {
      loads?.delete(key);
    }
  };
}
