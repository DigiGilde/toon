<script setup lang="ts">
/**
 * Groups page (/-/groups): the groups this member belongs to, without the
 * sites under them. The overview shows groups AND all their sites, and
 * that is too much as soon as you are only looking for a group.
 *
 * Leans on the existing overview endpoint: it already carries the sites per
 * group, so the counts per row cost no extra request. It also carries a group
 * the member reaches only through a site: that is a site in the overview, not a
 * group of theirs, and its page would refuse them.
 */
import { onMounted, ref } from 'vue';
import { useRoute } from 'vue-router';

import { createGroup, overview } from '@/api/toon';
import type { Group, Me, OverviewGroup } from '@/api/types';
import ErrorBanner from '@/components/ErrorBanner.vue';
import NewGroupSheet from '@/components/NewGroupSheet.vue';
import { crumbsGroups, setBreadcrumbs } from '@/composables/breadcrumbs';
import { fetchCurrentMember } from '@/composables/currentMember';
import { mayOpenGroup } from '@/composables/roles';
import { t } from '@/i18n';
import PageHeader from '@/components/PageHeader.vue';

const route = useRoute();

const rows = ref<OverviewGroup[]>([]);
const loading = ref(true);
const error = ref<unknown>(null);
const sheetOpen = ref(false);

async function loadGroups(): Promise<void> {
  loading.value = true;
  error.value = null;
  try {
    // The session is not a precondition: with the roles unknown every group stays.
    const [{ groups }, me] = await Promise.all([overview(), fetchCurrentMember().catch(() => null)]);
    rows.value = groups.filter((row) => mayOpenGroup(me as Me | null, row.group.slug));
  } catch (e) {
    error.value = e;
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  setBreadcrumbs(route.path, crumbsGroups());
  void loadGroups();
});

function sitesLabel(row: OverviewGroup): string {
  const count = row.sites.length;
  if (count === 0) return t('group.groups.sites.none');
  return count === 1 ? t('group.groups.sites.one') : t('group.groups.sites.many', { count });
}

function onlineLabel(row: OverviewGroup): string {
  const count = row.sites.filter((site) => site.hasLiveVersion).length;
  if (count === 0) return t('group.groups.online.none');
  return count === 1 ? t('group.groups.online.one') : t('group.groups.online.many', { count });
}

function onGroupCreated(group: Group): void {
  rows.value.push({ group, sites: [] });
}
</script>

<template>
  <nldd-simple-section>
    <!-- Same shape as the overview: the action beside the h1 rather than below
         the list, so a long list does not put it out of reach. The wrap
         container lets the button drop a line when it no longer fits. -->
    <PageHeader :text="t('group.groups.heading')">
      <nldd-button
        v-if="!loading && !error"
        appearance="primary"
        :text="t('group.action.newGroup')"
        start-icon="plus"
        data-testid="groups-create"
        @click="sheetOpen = true"
      ></nldd-button>
    </PageHeader>

    <nldd-spacer size="24"></nldd-spacer>

    <nldd-activity-indicator
      v-if="loading"
      show-text
      :text="t('group.groups.loading')"
    ></nldd-activity-indicator>

    <ErrorBanner v-else-if="error" :error="error" />

    <nldd-container v-else layout="stack" gap="16">
      <nldd-list appearance="box-tinted" :accessible-label="t('group.groups.list.label')">
        <nldd-inline-dialog
          slot="empty"
          icon="folder-on-folder"
          :text="t('group.groups.empty')"
          :supporting-text="t('group.groups.empty.supportingText')"
        ></nldd-inline-dialog>
        <nldd-list-item
          v-for="row in rows"
          :key="row.group.slug"
          size="md"
          :href="`/${row.group.slug}`"
        >
          <nldd-title-cell
            :text="row.group.name"
            :supporting-text="row.group.slug"
          ></nldd-title-cell>
          <nldd-text-cell
            width="fit-content"
            size="sm"
            horizontal-alignment="right"
            :text="sitesLabel(row)"
          ></nldd-text-cell>
          <!-- hide-below is measured against the width of the list, not that
               of the screen; without it the last cell keeps its full width and
               nothing is left for the name. -->
          <nldd-spacer-cell size="16" hide-below="md"></nldd-spacer-cell>
          <nldd-text-cell
            width="fit-content"
            size="sm"
            horizontal-alignment="right"
            hide-below="md"
            :text="onlineLabel(row)"
          ></nldd-text-cell>
        </nldd-list-item>
      </nldd-list>
    </nldd-container>

    <NewGroupSheet
      v-model:open="sheetOpen"
      :create="createGroup"
      @created="onGroupCreated"
    />
  </nldd-simple-section>
</template>
