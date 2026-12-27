<script setup lang="ts">
/**
 * The feedback settings of a site: a line on the Feedback tab that says where
 * they stand, with one button to a sheet that holds them all.
 *
 * A site admin finds there who may give feedback, the Mattermost channel of
 * the site and their own email about new feedback. Everyone else has only that
 * last one, and no button where the installation sends no email. The parts are
 * mounted from the start, because they know what the line says.
 */
import { computed, ref } from 'vue';

import type { FeedbackEmailSetting, FeedbackWebhook as WebhookState, Site } from '@/api/types';
import FeedbackEmailChoice from '@/components/FeedbackEmailChoice.vue';
import FeedbackWebhook from '@/components/FeedbackWebhook.vue';
import { noButton, settingsOf, settingsSummary } from '@/components/site/feedbackText';
import FeedbackSettings from '@/components/site/FeedbackSettings.vue';
import { useSheetOpen } from '@/composables/sheetOpen';
import { useSiteGroup } from '@/composables/siteGroup';
import { t } from '@/i18n';

const props = defineProps<{
  group: string;
  site: string;
  canAdmin: boolean;
  /** Whether a preview of the site is open to anyone through an access of its own. */
  publicPreview: boolean;
}>();

const emit = defineEmits<{ saved: [Site] }>();

const siteGroup = useSiteGroup();
const sheet = ref<HTMLElement & { show: () => void; hide: () => void }>();
const button = ref<HTMLElement>();
const open = ref(false);
const settings = ref(settingsOf(siteGroup.site.value));
const email = ref<FeedbackEmailSetting | null>(null);
const webhook = ref<WebhookState | null>(null);

useSheetOpen(() => open.value, sheet);

function emailState(state: FeedbackEmailSetting) {
  if (state.address === null) return 'notifications.state.email.noAddress';
  return state.effective ? 'notifications.state.email.on' : 'notifications.state.email.off';
}

function channel(state: WebhookState) {
  if (state.configured) return 'notifications.state.webhook.own';
  return state.groupHost === null ? 'notifications.state.webhook.none' : 'notifications.state.webhook.group';
}

/** Why no page carries the button although feedback is on, or null when one does. */
const nowhere = computed(() => noButton(settings.value, siteGroup.site.value));

/** Off, the channel and the email have nothing to tell about, so the line leaves them out. */
const summary = computed(() => {
  const parts = [settingsSummary(settings.value)];
  if (!settings.value.enabled) {
    if (!props.canAdmin) parts.push(t('feedback.settings.summary.off.others'));
    return parts.join(' ');
  }
  if (nowhere.value !== null) parts.push(t(`feedback.nowhere.${nowhere.value}`));
  if (webhook.value?.available) parts.push(t(channel(webhook.value)));
  if (email.value?.available) parts.push(t(emailState(email.value)));
  return parts.join(' ');
});

/** Without email there is nothing in the sheet for anyone but an admin. */
const hasSettings = computed(() => props.canAdmin || email.value?.available === true);

function saved(site: Site): void {
  settings.value = settingsOf(site);
  emit('saved', site);
}

function closed(): void {
  open.value = false;
  button.value?.focus();
}
</script>

<template>
  <nldd-container layout="stack" gap="12">
    <nldd-rich-text data-testid="feedback-summary">
      <p>{{ summary }}</p>
    </nldd-rich-text>
    <nldd-button
      v-if="hasSettings"
      ref="button"
      appearance="secondary"
      width="fit-content"
      start-icon="settings"
      :text="t('feedback.settings.open')"
      data-testid="feedback-settings-open"
      @click="open = true"
    ></nldd-button>
  </nldd-container>

  <!-- Overlays belong on the document root (NLDD), see PublishSheet. -->
  <Teleport to="body">
    <nldd-sheet
      ref="sheet"
      placement="right"
      width="640px"
      :accessible-label="t('feedback.settings.open')"
      data-testid="feedback-settings-sheet"
      @close="closed"
    >
      <!-- The page, its bar and the title as in PublishSheet. -->
      <nldd-page sticky-header>
        <nldd-top-title-bar
          slot="header"
          :text="t('feedback.settings.open')"
          :dismiss-text="t('feedback.sheet.close')"
          :heading-level="2"
          collapse-anchor="feedback-settings-title"
        ></nldd-top-title-bar>
        <nldd-container padding="24" gap="24">
          <nldd-title id="feedback-settings-title" size="display-4">
            <h2>{{ t('feedback.settings.open') }}</h2>
          </nldd-title>
          <FeedbackSettings
            v-if="canAdmin"
            :group="group"
            :site="site"
            :public-preview="publicPreview"
            @saved="saved"
          />
          <FeedbackWebhook v-if="canAdmin" :group="group" :site="site" @state="webhook = $event" />
          <FeedbackEmailChoice level="site" :group="group" :site="site" @state="email = $event" />
        </nldd-container>
      </nldd-page>
    </nldd-sheet>
  </Teleport>
</template>
