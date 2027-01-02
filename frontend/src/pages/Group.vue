<script setup lang="ts">
/**
 * Group page: the header with "Zet een site online" and below it
 * three tabs, each with its own route: sites, group members and settings.
 * Route: /:group (base '/', so in-app path `/{group}`);
 * the follow-up paths sit under `-/`, see router.ts.
 *
 * The page loads the group once and keeps it up to date: the tabs get their
 * part as a prop and report a change back. That way switching tabs refetches
 * nothing and the header stays put.
 *
 * "Zet een site online" sits in the header rather than on a tab: the action
 * belongs to the group, not to one part of it, and stays reachable everywhere.
 * It only shows for someone who may actually create a site here (group role
 * editor/admin, via `mayCreateSiteIn`); without it the button would only
 * lead to a 403 after the form is filled in.
 *
 * The breadcrumb trail travels to the app shell's footer via the shared
 * breadcrumb state. This page watches the publish request from the toolbar
 * itself. Without being a watcher, composables/addActions would send the
 * user to the overview, a detour past a page they have just left.
 */
import { computed, onMounted, ref, watch, watchEffect } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import * as api from '@/api/toon';
import type { Group, GroupDetail, GroupMember, Me, Member, Site } from '@/api/types';
import ErrorBanner from '@/components/ErrorBanner.vue';
import PublishSheet from '@/components/PublishSheet.vue';
import { fetchCurrentMember } from '@/composables/currentMember';
import { usePageDrop } from '@/composables/fileDrop';
import { fetchInstallationConfig } from '@/composables/installationConfig';
import { goToDone } from '@/composables/publishedMark';
import { isGroupAdmin, mayCreateSiteIn, mayManageGroupMembers } from '@/composables/roles';
import { stayOnNextMove } from '@/composables/routeAnnouncer';
import { useSteadyPanel } from '@/composables/steadyPanel';
import { useTabBarMenuInApp } from '@/composables/tabBarMenu';
import { crumbOverview, setBreadcrumbs } from '@/composables/breadcrumbs';
import { t, type MessageKey } from '@/i18n';
import { setDocumentTitle } from '@/title';
import { useAddActions } from '@/composables/addActions';
import PageHeader from '@/components/PageHeader.vue';

const route = useRoute();
const router = useRouter();
const onTabBarClick = useTabBarMenuInApp();
/* v8 ignore start -- the '?? ''' fallback is unreachable while this page
   only mounts under the ':group' route, which always supplies the param. */
const groupSlug = computed(() => String(route.params.group ?? ''));
/* v8 ignore stop */

const loading = ref(true);
const error = ref<unknown>(null);
const detail = ref<GroupDetail | null>(null);
const sheetOpen = ref(false);
/** Content origin from `/config`; the sheet uses it to show the site's address. */
const contentBase = ref('');
/** From `/me`; gates the publish button and feeds the sheet's own filtering. */
const me = ref<Me | null>(null);
/**
 * The address the roles in `me` name the group by. That is the address on
 * screen, except while an address change moves the route, and when the roles
 * could not be fetched again after it.
 */
const shownSlug = ref(groupSlug.value);
// A failed session fetch must not topple the page: with the role unknown, the
// button stays rather than stranding a flow that may well be allowed.
const canPublish = computed(() => me.value == null || mayCreateSiteIn(me.value, shownSlug.value));
// Same for the members: the server still says why it refuses.
const canManageMembers = computed(
  () => me.value == null || mayManageGroupMembers(me.value, shownSlug.value),
);
// Unlike canPublish, an unknown role hides it: deleting is not a flow to strand.
const canDeleteGroup = computed(() => isGroupAdmin(me.value, shownSlug.value));
// Same for the Mattermost channel.
const canAdminGroup = computed(() => isGroupAdmin(me.value, shownSlug.value));
// Same for renaming: with the role unknown the name is shown, not offered.
const canRenameGroup = computed(() => isGroupAdmin(me.value, shownSlug.value));
// Same for the address.
const canChangeAddress = computed(() => isGroupAdmin(me.value, shownSlug.value));
/** From `/config`: how many days an old address keeps redirecting. */
const redirectDays = ref(0);

async function loadGroup(): Promise<void> {
  loading.value = true;
  error.value = null;
  try {
    // The session is not a precondition here. The settings are: the addresses
    // on the page and the day an old one stops redirecting are made of them.
    const [fetched, loggedIn, config] = await Promise.all([
      api.group(groupSlug.value),
      fetchCurrentMember().catch(() => null),
      fetchInstallationConfig(),
    ]);
    me.value = loggedIn as Me | null;
    contentBase.value = config.contentBaseUrl;
    redirectDays.value = config.slugRedirectDays;
    detail.value = fetched;
    shownSlug.value = fetched.group.slug;
  } catch (e) {
    error.value = e;
    // Not the group the page showed before: this address is not that group.
    detail.value = null;
  } finally {
    loading.value = false;
  }
}

/** The address this page has just moved the route to itself, which needs no load. */
let movedTo: string | null = null;

onMounted(loadGroup);
watch(groupSlug, (slug) => {
  const own = movedTo === slug;
  movedTo = null;
  if (!own) void loadGroup();
});

watchEffect(() => {
  setBreadcrumbs(route.path, [
    crumbOverview(),
    { text: detail.value?.group.name ?? groupSlug.value },
  ]);
});

// -- Tabs -----------------------------------------------------------------

interface TabDefinition {
  name: string;
  /** The catalogue key, not the word: the tab bar renders in the current language. */
  labelKey: MessageKey;
  path: string;
}

const TABS: readonly TabDefinition[] = [
  { name: 'group-sites', labelKey: 'group.page.tab.sites', path: '' },
  { name: 'group-members', labelKey: 'group.page.tab.members', path: '-/members' },
  { name: 'group-settings', labelKey: 'group.page.tab.settings', path: '-/settings' },
];

const currentTab = computed(() => TABS.find((tab) => tab.name === route.name));
const panel = ref<HTMLElement | null>(null);
useSteadyPanel(panel);

function showTitle(): void {
  setDocumentTitle(detail.value?.group.name ?? groupSlug.value, currentTab.value?.path ? t(currentTab.value.labelKey) : null);
}

watchEffect(showTitle);

function tabPath(tab: TabDefinition): string {
  const base = `/${groupSlug.value}`;
  return tab.path === '' ? base : `${base}/${tab.path}`;
}

function goToTab(tab: TabDefinition): void {
  void router.push(tabPath(tab));
}

function tabTestId(tab: TabDefinition): string {
  return `tab-${tab.name.replace('group-', '')}`;
}

// -- Putting a site online ------------------------------------------------

function publish(group: string, site: string, file: File): Promise<void> {
  return api.upload(group, site, file, file.name).then(() => undefined);
}

function onSiteCreated(site: Site): void {
  detail.value?.sites.push(site);
}

function onPublished(site: Site): void {
  void goToDone(router, site.groupSlug, site.slug);
}

const { newSite } = useAddActions();

watch(newSite, () => {
  if (canPublish.value) sheetOpen.value = true;
});

// -- Dropping a file straight onto the page --------------------------------
// The group is already fixed here (the sheet gets only this one group), so a
// drop needs no group picker: it only has to fill the file and open the
// sheet, gated by the same `canPublish` as the header button.

const {
  dropTargetActive,
  droppedRead,
  onPageDragEnter,
  onPageDragOver,
  onPageDragLeave,
  onPageDrop,
} = usePageDrop(canPublish, sheetOpen);

// -- Changes coming out of the tabs ---------------------------------------

function afterRemoval(): void {
  void router.replace('/');
}

/**
 * The address of the group was changed in its settings tab. The page takes the
 * group over and moves the route to the new address without loading: a load
 * would take the tab down, and with it the line that says what came of the
 * change.
 */
async function onGroupRenamed(updated: Group): Promise<void> {
  const current = detail.value!;
  let member: Member | null | undefined;
  try {
    // The roles in `/me` name a group by its address.
    member = await fetchCurrentMember(true);
  } catch {
    // The address has changed all the same. The roles go on naming the group
    // by the address they were fetched with, and `shownSlug` with them.
  }
  current.group = updated;
  for (const site of current.sites) site.groupSlug = updated.slug;
  if (member !== undefined) {
    me.value = member as Me | null;
    shownSlug.value = updated.slug;
  }
  movedTo = updated.slug;
  stayOnNextMove();
  await router.replace({ params: { group: updated.slug } });
  // The router has put the slug in the title, as it does on every navigation,
  // and nothing the title is made of has changed to make it come back.
  showTitle();
}

function onMemberAdded(member: GroupMember): void {
  detail.value?.members.push(member);
}

/* v8 ignore start -- these three handlers only fire from tab children that
   render behind 'v-else-if="detail"', so detail is always set by the time
   any of them runs; the guards are defensive against a type of null,
   not a reachable state. */
function onMemberRemoved(identifier: string): void {
  if (!detail.value) return;
  detail.value.members = detail.value.members.filter((l) => l.identifier !== identifier);
}

function onMemberRoleChanged(member: GroupMember): void {
  if (!detail.value) return;
  const index = detail.value.members.findIndex((l) => l.identifier === member.identifier);
  // The backend always answers about the same member it was called for.
  if (index !== -1) detail.value.members.splice(index, 1, member);
}

function onGroupChanged(group: Group): void {
  if (detail.value) detail.value.group = group;
}
/* v8 ignore stop */
</script>

<template>
  <!-- The sites tab holds the wide site table; the other tabs read at the
       reading width. -->
  <nldd-simple-section
    :class="{ 'reading-width': route.name !== 'group-sites' }"
    @dragenter="onPageDragEnter"
    @dragover="onPageDragOver"
    @dragleave="onPageDragLeave"
    @drop="onPageDrop"
  >
    <nldd-banner
      v-if="dropTargetActive && canPublish"
      variant="accent"
      :text="t('group.drop.release')"
      data-testid="group-drag-active"
    ></nldd-banner>


    <nldd-inline-dialog
      v-if="loading"
      variant="loading"
      :text="t('group.page.loading')"
    ></nldd-inline-dialog>

    <ErrorBanner v-else-if="error" :error="error" renamed-hint />

    <template v-else-if="detail">
      <!-- Title and tab bar together form the page header (16), the content
           below it starts at the section distance (24): the same scale as the
           site page, see the comment there. -->
      <!-- See Overview.vue: the end slot of nldd-title does not let the button
           drop and squashes the title flat on a narrow screen. -->
      <PageHeader :text="detail.group.name" :size="3">
        <nldd-button
          v-if="canPublish"
          appearance="primary"
          :text="t('group.action.publishSite')"
          start-icon="plus"
          data-testid="group-publish"
          @click="sheetOpen = true"
        ></nldd-button>
      </PageHeader>

      <nldd-spacer size="16"></nldd-spacer>

      <nldd-tab-bar
        navigation
        :accessible-label="t('group.page.tabs.label')"
        data-testid="group-tabs"
        @click="onTabBarClick"
      >
        <nldd-tab-bar-item
          v-for="tab in TABS"
          :key="tab.name"
          :text="t(tab.labelKey)"
          :href="tabPath(tab)"
          :current="route.name === tab.name || undefined"
          :data-testid="tabTestId(tab)"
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
            :group-name="detail.group.name"
            :sites="detail.sites"
            :members="detail.members"
            :access="detail.group.defaultAccess"
            :previous-slugs="detail.group.previousSlugs"
            :content-base="contentBase"
            :redirect-days="redirectDays"
            :can-publish="canPublish"
            :can-admin="canAdminGroup"
            :can-manage-members="canManageMembers"
            :can-delete="canDeleteGroup"
            :can-rename="canRenameGroup"
            :can-change-address="canChangeAddress"
            @member-added="onMemberAdded"
            @member-removed="onMemberRemoved"
            @member-role-changed="onMemberRoleChanged"
            @group-changed="onGroupChanged"
            @renamed="onGroupRenamed"
            @removed="afterRemoval"
            @publish="sheetOpen = true"
          />
        </router-view>
      </div>

      <PublishSheet
        v-model:open="sheetOpen"
        :groups="[detail.group]"
        :me="me"
        :content-base="contentBase"
        :create-group="api.createGroup"
        :create-site="api.createSite"
        :set-access="api.setAccess"
        :publish="publish"
        :initial-drop="droppedRead"
        @created="onSiteCreated"
        @published="onPublished"
      />
    </template>
  </nldd-simple-section>
</template>
