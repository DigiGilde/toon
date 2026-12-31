<script setup lang="ts">
/**
 * Group heading above one group's site list: the group name links
 * to the group page, for whoever that page opens for.
 *
 * The heading carries no action itself: the create action for this one group
 * sits below its table, where the result appears too, and carries text there
 * instead of a plus sign floating to the right of the table.
 */
import type { Group } from '../api/types';

defineProps<{
  group: Group;
  /** Whether the group page opens for this member. */
  opens: boolean;
}>();
</script>

<template>
  <nldd-title size="display-5">
    <h2>
      <nldd-link v-if="opens" :href="`/${group.slug}`">{{ group.name }}</nldd-link>
      <template v-else>{{ group.name }}</template>
    </h2>
  </nldd-title>
</template>
