<script setup lang="ts">
import { computed, provide, ref, watch, watchEffect, type ComputedRef, type Ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import * as toon from '@/api/toon';
import type { GroupDetail, Me, Site } from '@/api/types';
import { fetchCurrentMember } from '@/composables/currentMember';
import { setBreadcrumbs } from '@/composables/breadcrumbs';
import { stayOnNextMove } from '@/composables/routeAnnouncer';
import { useTabBarMenuInApp } from '@/composables/tabBarMenu';
import { useLoader } from '@/composables/loader';
import { groupPath } from '@/composables/slug';
import { useSteadyPanel } from '@/composables/steadyPanel';
import { SITE_GROUP, siteNotFound } from '@/composables/siteGroup';
import { setDocumentTitle } from '@/title';
import { t } from '@/i18n';
import ErrorBanner from '@/components/ErrorBanner.vue';
import SectionHeading from '@/components/SectionHeading.vue';

const route = useRoute();
const router = useRouter();
const onTabBarClick = useTabBarMenuInApp();

const groupSlug = computed(() => String(route.params.group ?? ''));
const siteSlug = computed(() => String(route.params.site ?? ''));

const detail = ref<GroupDetail | null>(null);
/** Content origin from `/me`; the tabs build every shared link on it. */
const contentBase = ref('');
/**
 * Which site the page shows. Its address can change under the page, and the
 * page goes on showing the site while the route follows.
 */
const siteId = ref<string | null>(null);

const site = computed<Site | null>(
  () => detail.value?.sites.find((p) => p.id === siteId.value) ?? null,
);

provide(SITE_GROUP, {
  // Tabs render only once the site is there, so for them neither is null.
  detail: detail as Ref<GroupDetail>,
  site: site as ComputedRef<Site>,
});

/** Fetches group and session; throws when the site cannot be shown. */
async function fetchData(): Promise<{ fetched: GroupDetail; siteId: string; contentBase: string }> {
  const [fetched, loggedIn] = await Promise.all([
    toon.group(groupSlug.value),
    fetchCurrentMember(),
  ]);
  const found = fetched.sites.find((p) => p.slug === siteSlug.value);
  if (!found) {
    throw siteNotFound(groupSlug.value, siteSlug.value);
  }
  // currentMember stores the /me response typed as Member; contentBaseUrl rides along.
  return { fetched, siteId: found.id, contentBase: (loggedIn as Me | null)?.contentBaseUrl ?? '' };
}

const { loading, error, reload } = useLoader(
  fetchData,
  (data) => {
    siteId.value = data.siteId;
    detail.value = data.fetched;
    contentBase.value = data.contentBase;
  },
  null,
  () => Boolean(groupSlug.value && siteSlug.value),
);

watch(error, (failure) => {
  if (failure) detail.value = null;
});

/**
 * Refresh after a change in a tab, deliberately quiet: `loading` would tear
 * down title, tab bar and the whole tab subtree and rebuild them. It would
 * take the tab's notification component with it, in the very tick where the tab
 * puts its confirmation into it ("Versie gepubliceerd", "Toegang
 * opgeslagen"), and make the tab bar flicker on every change. A failure leaves
 * the header on the last known answer rather than pulling the page out from
 * under the user.
 */
function refresh(): Promise<void> {
  return reload({ quiet: true });
}

/** The address this page has just moved the route to itself, which needs no load. */
let movedTo: string | null = null;

watch(
  () => [groupSlug.value, siteSlug.value],
  () => {
    const own = movedTo === `${groupSlug.value}/${siteSlug.value}`;
    movedTo = null;
    if (!own) void reload();
  },
);

/**
 * The address of the site was changed in a tab. The page takes the site over
 * and moves the route to the new address without loading: a load would take the
 * tab down, and with it the line that says what came of the change.
 */
async function onRenamed(updated: Site): Promise<void> {
  const current = detail.value!;
  try {
    // The roles in `/me` name a site by its address.
    await fetchCurrentMember(true);
  } catch {
    // The address has changed all the same, and the tab goes on with the roles
    // it was opened with.
  }
  current.sites = current.sites.map((p) => (p.id === updated.id ? updated : p));
  movedTo = `${updated.groupSlug}/${updated.slug}`;
  stayOnNextMove();
  await router.replace({ params: { site: updated.slug } });
  // The router has put the slug in the title, as it does on every navigation,
  // and nothing the title is made of has changed to make it come back.
  showTitle();
}

watchEffect(() => {
  setBreadcrumbs(route.path, [
    { text: t('nav.overview'), href: '/' },
    { text: detail.value?.group.name ?? groupSlug.value, href: groupPath(groupSlug.value) },
    { text: site.value?.title || siteSlug.value },
  ]);
});

interface TabDefinition {
  name: string;
  label: string;
  /** The name in the browser tab title, where the label carries more than the name (a count). */
  title?: string;
  path: string;
  /** Fixed, never derived from the label: a test id may not change with the language. */
  testid: string;
}

/** "Feedback (3)" while there is open feedback, so the tab bar says where the work is. */
function feedbackLabel(): string {
  const open = site.value?.openFeedbackCount ?? 0;
  return open > 0 ? t('site.tabs.feedback.open', { count: open }) : t('site.tabs.feedback');
}

const TABS = computed<readonly TabDefinition[]>(() => [
  { name: 'site-overview', label: t('site.tabs.overview'), path: '', testid: 'tab-overview' },
  {
    name: 'site-previews',
    label: t('site.tabs.previews'),
    path: 'previews',
    testid: 'tab-previews',
  },
  {
    name: 'site-feedback',
    label: feedbackLabel(),
    title: t('site.tabs.feedback'),
    path: 'feedback',
    testid: 'tab-feedback',
  },
  {
    name: 'site-versions',
    label: t('site.tabs.versions'),
    path: 'versions',
    testid: 'tab-versions',
  },
  { name: 'site-access', label: t('site.tabs.access'), path: 'access', testid: 'tab-access' },
  { name: 'site-members', label: t('site.tabs.members'), path: 'members', testid: 'tab-members' },
  { name: 'site-deploy', label: t('site.tabs.deploy'), path: 'deploy', testid: 'tab-deploy' },
  {
    name: 'site-settings',
    label: t('site.tabs.settings'),
    path: 'settings',
    testid: 'tab-settings',
  },
]);

/** The tab of the route, also for a page that belongs to a tab (`meta.tab`). */
const currentTab = computed(() => TABS.value.find((tab) => tab.name === route.name || tab.name === route.meta.tab));
const panel = ref<HTMLElement | null>(null);
useSteadyPanel(panel);

// The site name is the distinguishing part, so it comes first; the tab is
// dropped on the overview, where it would only repeat the page itself.
function showTitle(): void {
  // A page inside a tab that names something of its own sets the title itself.
  if (route.meta.ownTitle) return;
  const tab = currentTab.value;
  setDocumentTitle(site.value?.title || siteSlug.value, tab?.path ? (tab.title ?? tab.label) : null);
}

watchEffect(showTitle);

function tabPath(tab: TabDefinition): string {
  const base = `/${groupSlug.value}/${siteSlug.value}`;
  return tab.path === '' ? base : `${base}/${tab.path}`;
}

function goToTab(tab: TabDefinition): void {
  void router.push(tabPath(tab));
}

function afterRemoval(): void {
  void router.replace('/');
}
</script>

<template>
  <!-- The deploy tab keeps the reading width itself, so its code can run to
       the work width. -->
  <nldd-simple-section :class="{ 'reading-width': route.name !== 'site-deploy' }">
    <nldd-activity-indicator v-if="loading" :text="t('site.loading')"></nldd-activity-indicator>

    <ErrorBanner v-else-if="error" :error="error" renamed-hint />

    <template v-else-if="site">
      <!--
        Vertical rhythm of the site page and all its tabs, one scale. Taken
        from the design system's form spacing (dist/css/form-section.css): every
        step stands for one relation, so equal relations get equal distance.

          4   a value and the line that explains it
          8   a heading and the content belonging under it
          16  separate blocks within one section
          24  sections among each other

        Title and tab bar together form the page header (16); the content below
        starts at the section distance (24).
      -->
      <SectionHeading :level="1" :size="2" :text="site.title || site.slug" :intro="`${groupSlug}/${siteSlug}`" />

      <nldd-spacer size="16"></nldd-spacer>

      <nldd-tab-bar
        navigation
        :accessible-label="t('site.tabs.label')"
        data-testid="site-tabs"
        @click="onTabBarClick"
      >
        <nldd-tab-bar-item
          v-for="tab in TABS"
          :key="tab.name"
          :text="tab.label"
          :href="tabPath(tab)"
          :current="currentTab === tab || undefined"
          :data-testid="tab.testid"
          @click.prevent="goToTab(tab)"
        ></nldd-tab-bar-item>
      </nldd-tab-bar>

      <nldd-spacer size="24"></nldd-spacer>

      <!-- Where focus goes when only the tab changes (routeAnnouncer.ts). -->
      <div ref="panel" data-tab-panel>
        <router-view v-slot="{ Component }">
          <component
            :is="Component"
            :group="groupSlug"
            :site="siteSlug"
            :content-base="contentBase"
            :previous-slugs="site.previousSlugs"
            :group-previous-slugs="detail!.group.previousSlugs"
            @removed="afterRemoval"
            @changed="refresh"
            @renamed="onRenamed"
          />
        </router-view>
      </div>
    </template>
  </nldd-simple-section>
</template>
