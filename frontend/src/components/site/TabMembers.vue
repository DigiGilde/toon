<script setup lang="ts">
/**
 * Leden tab of the site page: who can reach this site and with which
 * role. The list and the form live in SiteMembersManager, which stays testable
 * on its own; this tab binds the API calls to this one site and keeps the list.
 *
 * The group name comes from the group itself, because the collapsed block
 * names the group people reach this site through.
 */
import { computed, ref } from 'vue';

import * as toon from '@/api/toon';
import type { Me, MemberSuggestion, Role, SiteMember } from '@/api/types';
import { fetchCurrentMember } from '@/composables/currentMember';
import { useLoader } from '@/composables/loader';
import { isSiteAdmin, mayOpenGroup } from '@/composables/roles';
import { useSiteGroup } from '@/composables/siteGroup';
import { t } from '@/i18n';
import ErrorBanner from '@/components/ErrorBanner.vue';
import SiteMembersManager from '@/components/SiteMembersManager.vue';
import SectionHeading from '@/components/SectionHeading.vue';

// See TabOverview.vue for why inheritAttrs is off on every tab.
defineOptions({ inheritAttrs: false });

const props = defineProps<{ group: string; site: string }>();

const members = ref<SiteMember[]>([]);
const canManage = ref(false);
const groupOpens = ref(false);
const siteGroup = useSiteGroup();
const groupName = computed(() => siteGroup.detail.value.group.name);

const { loading, error } = useLoader(
  // The session is not a precondition: with the role unknown the form stays,
  // and the server says why it refuses.
  () =>
    Promise.all([
      toon.siteMembers(props.group, props.site),
      fetchCurrentMember().catch(() => null),
    ]),
  ([rows, loggedIn]) => {
    const me = loggedIn as Me | null;
    members.value = rows;
    canManage.value = me === null || isSiteAdmin(me, props.group, props.site);
    groupOpens.value = mayOpenGroup(me, props.group);
  },
  () => [props.group, props.site],
);

function add(identifier: string, role: Role): Promise<SiteMember> {
  return toon.addSiteMember(props.group, props.site, identifier, role);
}

function remove(memberId: string): Promise<void> {
  return toon.removeSiteMember(props.group, props.site, memberId);
}

function setRole(memberId: string, role: Role): Promise<SiteMember> {
  return toon.setSiteRole(props.group, props.site, memberId, role);
}

function search(query: string): Promise<MemberSuggestion[]> {
  return toon.searchSiteMembers(props.group, props.site, query);
}

/** The server answers with the whole row, so a change lands as a replacement. */
function upsert(member: SiteMember): void {
  const index = members.value.findIndex((row) => row.identifier === member.identifier);
  if (index === -1) {
    members.value = [...members.value, member];
  } else {
    members.value.splice(index, 1, member);
  }
}

function onRemoved(identifier: string): void {
  members.value = members.value.flatMap((row) => {
    if (row.identifier !== identifier) return [row];
    // Losing the site role is not losing the site: a group member keeps
    // reaching it through the group, and moves to the block above.
    return row.groupRole === null ? [] : [{ ...row, siteRole: null, effectiveRole: row.groupRole }];
  });
}
</script>

<template>
  <ErrorBanner v-if="error" :error="error" />

  <!-- The tab's structure is there straight away; the indicator only covers it
       once loading takes longer than a second. -->
  <nldd-activity-indicator
    v-else
    :text="t('site.members.loading')"
    :complete="!loading || undefined"
  >
    <section aria-labelledby="heading-site-members">
      <nldd-container layout="stack" gap="8">
        <SectionHeading id="heading-site-members" :text="t('site.members.heading')" :intro="t('site.members.intro')" />

        <SiteMembersManager
          :members="members"
          :can-manage="canManage"
          :group="group"
          :group-name="groupName"
          :group-opens="groupOpens"
          :add="add"
          :remove="remove"
          :set-role="setRole"
          :search="search"
          @added="upsert"
          @role-changed="upsert"
          @removed="onRemoved"
        />
      </nldd-container>
    </section>
  </nldd-activity-indicator>
</template>
