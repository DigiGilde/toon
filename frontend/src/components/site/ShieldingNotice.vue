<script setup lang="ts">
/**
 * Says that the live version loads files the shielding from other sites
 * refuses. Without it a page stays blank and only the browser console says
 * why. It names both ways out and leaves the choice on the Access tab, where
 * the price of turning the shielding off is explained.
 */
import { computed, ref } from 'vue';

import * as toon from '@/api/toon';
import { useLoader } from '@/composables/loader';
import { t } from '@/i18n';

const props = defineProps<{
  group: string;
  site: string;
  /** Anything that changes when the answer may have: a new deploy, a saved setting. */
  state?: string | number | null;
  /** Leaves out the button to the Access tab, for use on that tab itself. */
  onAccessTab?: boolean;
}>();

const refused = ref<toon.ShieldingRefused[]>([]);

// The error is not shown: without an answer there is nothing to warn about.
useLoader(
  () => toon.siteShielding(props.group, props.site),
  (answer) => {
    refused.value = answer.refused;
  },
  () => [props.group, props.site, props.state],
);

const detail = computed<string | null>(() => {
  const modules = refused.value.includes('modules');
  const fonts = refused.value.includes('fonts');
  if (modules) return fonts ? t('site.shielding.both') : t('site.shielding.modules');
  return fonts ? t('site.shielding.fonts') : null;
});
</script>

<template>
  <nldd-banner
    v-if="detail"
    variant="warning"
    :text="t('site.shielding.title')"
    :supporting-text="`${detail} ${t('site.shielding.choice')}`"
    data-testid="shielding-notice"
  >
    <nldd-button
      v-if="!onAccessTab"
      slot="actions"
      appearance="secondary"
      :text="t('site.shielding.action')"
      :href="`/${group}/${site}/access`"
      data-testid="shielding-notice-to-access"
    ></nldd-button>
  </nldd-banner>
</template>
