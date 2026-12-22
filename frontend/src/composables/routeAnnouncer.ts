import { nextTick, onBeforeUnmount, ref } from 'vue';
import {
  START_LOCATION,
  type RouteLocationNormalized,
  type Router,
} from 'vue-router';

/** The page's own heading: where focus goes after a navigation to another page. */
const PAGE_HEADING = '#main-content h1';
/** The content below a tab bar: where focus goes when a tab change took what had it. */
const TAB_PANEL = '#main-content [data-tab-panel]';
/** The heading of a page inside a tab (`meta.panelHeading`), once it is there. */
const PANEL_HEADING = `${TAB_PANEL} h2`;

/** Set by `stayOnNextMove`, consumed by the next navigation. */
let stayOnce = false;

/**
 * The next navigation is the page moving its own address (a group or site
 * that got a new slug): it stays the same page, so focus and the status stay
 * where the change was made, beside the line that says how it went.
 */
export function stayOnNextMove(): void {
  stayOnce = true;
}

/**
 * A change of tab keeps the page (site or group) and swaps only the child
 * route, so the heading and tab bar stay and only the panel is new.
 */
function isTabChange(to: RouteLocationNormalized, from: RouteLocationNormalized): boolean {
  return (
    to.matched.length > 1 &&
    to.matched[0] === from.matched[0] &&
    to.params.group === from.params.group &&
    to.params.site === from.params.site
  );
}

/**
 * Runs `found` with the element as soon as it is in the page; the page may
 * still be loading, and its heading only appears with the data. Returns what
 * stops the waiting.
 */
function whenPresent(selector: string, found: (element: HTMLElement) => void): () => void {
  const now = document.querySelector<HTMLElement>(selector);
  if (now) {
    found(now);
    return () => undefined;
  }
  const observer = new MutationObserver(() => {
    const element = document.querySelector<HTMLElement>(selector);
    if (!element) return;
    observer.disconnect();
    found(element);
  });
  observer.observe(document.body, { childList: true, subtree: true });
  return () => observer.disconnect();
}

/**
 * Makes a navigation inside the SPA noticeable without sight (WCAG 2.4.3 and
 * 4.1.3). After each navigation but the first load, the title of the page
 * goes into the returned message, which belongs in a `role="status"` region.
 * Focus moves to the new page's heading, and to the heading in the tab panel
 * for a page inside a tab that names something: what was clicked has left the
 * page by then. A change of tab leaves focus alone, see `settleOnTab`.
 */
export function useRouteAnnouncer(router: Router) {
  const message = ref('');
  let stopWaiting: () => void = () => undefined;
  let frame = 0;

  function moveFocus(element: HTMLElement, options?: FocusOptions): void {
    // A heading or panel is no control: it takes focus only from a script.
    element.setAttribute('tabindex', '-1');
    element.focus(options);
    // A heading in an nldd-title that has not drawn its slot yet is not
    // rendered, and takes no focus: once more when it has, a frame later.
    if (document.activeElement !== element) {
      frame = requestAnimationFrame(() => element.focus(options));
    }
  }

  /**
   * The tab that was chosen stays in the page, and so does the button of the
   * menu it may have come from: focus stays there. Only when the change took
   * the focused element with it, a link in the old panel, does focus go to
   * the new panel.
   *
   * Safari gives a clicked link no focus. The body has it then, which says
   * nothing about what was clicked, so focus is left alone there too.
   *
   * focus() scrolls a target that does not fit in the window to its top and
   * takes the menu out of view, hence `preventScroll`. The page only scrolls
   * when the panel starts above the window: the tab bar is out of view as
   * well then, so it was a link further down that led here.
   */
  function settleOnTab(panel: HTMLElement, held: Element): void {
    if (!held.isConnected) moveFocus(panel, { preventScroll: true });
    if (panel.getBoundingClientRect().top < 0) panel.scrollIntoView();
  }

  const removeHook = router.afterEach((to, from, failure) => {
    stopWaiting();
    cancelAnimationFrame(frame);
    const stay = stayOnce;
    stayOnce = false;
    if (failure || from === START_LOCATION || stay) return;
    const toPanel = !to.meta.panelHeading && isTabChange(to, from);
    const selector = to.meta.panelHeading ? PANEL_HEADING : toPanel ? TAB_PANEL : PAGE_HEADING;
    const held = document.activeElement!;
    // The page is only rendered once the route change has been flushed.
    void nextTick(() => {
      stopWaiting = whenPresent(selector, (element) => {
        if (toPanel) settleOnTab(element, held);
        else moveFocus(element);
        message.value = document.title;
      });
    });
  });

  onBeforeUnmount(() => {
    removeHook();
    stopWaiting();
    cancelAnimationFrame(frame);
  });

  return message;
}
