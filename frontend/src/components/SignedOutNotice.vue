<script setup lang="ts">
/**
 * Offers the login after a change that was refused because the session is gone.
 * Mounted once, in the app shell, so no form has to arrange it for itself.
 */
import { ref, watch } from 'vue';

import { acceptedChanges, signedOutRefusals } from '@/api/client';
import { t } from '@/i18n';

/**
 * At most one, keyed by the refusal it is about. A list because the
 * notification moves itself out of this spot: Vue can remove and add an item
 * of a `v-for` then, but not swap the branches of a `v-if`.
 */
const notices = ref<number[]>([]);

function loginHref(): string {
  return `/-/login?returnTo=${encodeURIComponent(window.location.pathname)}`;
}

function dismiss(): void {
  notices.value = [];
}

watch(signedOutRefusals, (refusal) => {
  // After the notification of the change itself: the newest one is in front,
  // and this is the one with the way on.
  setTimeout(() => {
    notices.value = [refusal];
  });
});

watch(acceptedChanges, dismiss);
</script>

<template>
  <nldd-notification
    v-for="refusal in notices"
    :key="refusal"
    variant="warning"
    :text="t('error.expired.title')"
    :supporting-text="t('error.expired.unsaved')"
    :duration="0"
    data-testid="signed-out-notice"
    @dismiss="dismiss"
  >
    <nldd-button
      slot="actions"
      appearance="primary"
      size="sm"
      start-icon="open-new-page"
      :text="t('error.expired.action')"
      :href="loginHref()"
      target="_blank"
      data-testid="sign-in-again"
      @click="dismiss"
    ></nldd-button>
  </nldd-notification>
</template>
