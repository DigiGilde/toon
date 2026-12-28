<script setup lang="ts">
/**
 * The Mattermost channel of a group or a site, for the admins who manage it.
 * With a `site` it is the channel of that site, without one the channel of the
 * group.
 *
 * Without a channel it is a form for the URL and the language of the posts,
 * and "Replace webhook" opens that same form.
 * With one it says so first, then the language, which saves on change, and the
 * buttons to test, replace or remove it. A site that uses the channel of its
 * group says that, and offers one of its own.
 *
 * The URL of a webhook is a secret, so the field is write-only: the API says
 * which host the posts go to, never the URL. Nothing is drawn while the
 * installation allows no webhooks.
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue';

import * as toon from '@/api/toon';
import { errorText } from '@/api/client';
import type { FeedbackWebhook, MemberLanguage } from '@/api/types';
import ConfirmModal from '@/components/ConfirmModal.vue';
import FeedbackWebhookLanguage from '@/components/FeedbackWebhookLanguage.vue';
import SectionHeading from '@/components/SectionHeading.vue';
import Notices from '@/components/site/Notices.vue';
import { useConfirm } from '@/composables/confirm';
import { currentLocale, t } from '@/i18n';

const props = withDefaults(defineProps<{ group: string; site?: string }>(), { site: '' });

const emit = defineEmits<{
  /** The channel as it stands, after loading and after every change. */
  state: [FeedbackWebhook];
}>();

const notices = ref<InstanceType<typeof Notices> | null>(null);
const webhook = ref<FeedbackWebhook | null>(null);
const url = ref('');
/** What was chosen in the form, and is not saved yet. */
const newLanguage = ref<MemberLanguage | null>(null);
const saving = ref(false);
/** Whether the form is open while there is a channel already. */
const editing = ref(false);
const replaceButton = ref<HTMLElement | null>(null);
const urlField = ref<HTMLElement | null>(null);

watch(webhook, (current) => emit('state', current!));

const onSite = computed(() => props.site !== '');

function read(): Promise<FeedbackWebhook> {
  return onSite.value
    ? toon.siteFeedbackWebhook(props.group, props.site)
    : toon.groupFeedbackWebhook(props.group);
}

async function load(): Promise<void> {
  try {
    webhook.value = await read();
  } catch (f) {
    notices.value?.notify(
      'critical',
      t('notifications.webhook.loadFailed'),
      errorText(f, t('notifications.webhook.loadFailed.detail')),
    );
  }
}

onMounted(load);

function languageName(code: MemberLanguage): string {
  return t(`language.${code}`);
}

interface Status {
  text: string;
  detail: string;
  form: string;
}

/** The channel the posts go to now, or null without one. */
const status = computed<Status | null>(() => {
  const current = webhook.value as FeedbackWebhook;
  if (current.configured) {
    return {
      text: t('notifications.webhook.status.own'),
      detail: t('notifications.webhook.status.own.detail', { host: String(current.host) }),
      form: t('notifications.webhook.replace'),
    };
  }
  if (current.groupHost !== null) {
    return {
      text: t('notifications.webhook.status.group'),
      detail: t('notifications.webhook.status.group.detail', { host: current.groupHost }),
      form: t('notifications.webhook.ownChannel'),
    };
  }
  return null;
});

const canSave = computed(() => url.value.trim() !== '');

/** To what is there now: the button of the status, or else the first field of the form. */
async function moveFocus(): Promise<void> {
  await nextTick();
  // A new button takes the focus only once it has drawn itself, a frame later.
  await new Promise(requestAnimationFrame);
  (replaceButton.value ?? urlField.value)?.focus();
}

/** Opening or closing the form takes away the button that did it, so the focus moves along. */
function show(form: boolean): void {
  editing.value = form;
  void moveFocus();
}

function closeForm(): void {
  url.value = '';
  newLanguage.value = null;
  show(false);
}

const formOpen = computed(() => status.value === null || editing.value);

/** A new channel starts in the language of the group's, or else of the interface. */
const language = computed(() => {
  const current = webhook.value as FeedbackWebhook;
  return newLanguage.value ?? current.language ?? current.groupLanguage ?? currentLocale.value;
});

const urlHint = computed(() =>
  t('notifications.webhook.url.hint', {
    hosts: (webhook.value as FeedbackWebhook).allowedHosts.join(', '),
  }),
);

function write(change: toon.WebhookChange): Promise<FeedbackWebhook> {
  return onSite.value
    ? toon.setSiteFeedbackWebhook(props.group, props.site, change)
    : toon.setGroupFeedbackWebhook(props.group, change);
}

function inputValue(event: Event): string {
  return (
    (event as CustomEvent<{ value?: string }>).detail?.value ?? (event.target as HTMLInputElement).value
  );
}

async function save(): Promise<void> {
  if (!canSave.value || saving.value) return;
  saving.value = true;
  try {
    const saved = await write({ url: url.value.trim(), language: language.value });
    webhook.value = saved;
    closeForm();
    notices.value?.notify(
      'success',
      t('notifications.webhook.saved'),
      t('notifications.webhook.saved.detail', { host: String(saved.host) }),
    );
  } catch (f) {
    notices.value?.notify(
      'critical',
      t('notifications.webhook.failed'),
      errorText(f, t('notifications.webhook.failed.detail')),
    );
  } finally {
    saving.value = false;
  }
}

let savingLanguage = false;

/** Usable while it saves, and the last choice wins, as in FeedbackEmailChoice. */
async function saveLanguage(next: MemberLanguage): Promise<void> {
  let updated = webhook.value as FeedbackWebhook;
  if (next === updated.language) return;
  webhook.value = { ...updated, language: next };
  if (savingLanguage) return;
  savingLanguage = true;
  try {
    do {
      updated = await write({ language: webhook.value.language as MemberLanguage });
    } while (updated.language !== webhook.value.language);
    webhook.value = updated;
    notices.value?.notify(
      'success',
      t('notifications.webhook.language.saved'),
      t('notifications.webhook.language.saved.detail', { language: languageName(updated.language as MemberLanguage) }),
    );
  } catch (f) {
    webhook.value = updated;
    notices.value?.notify(
      'critical',
      t('notifications.webhook.language.failed'),
      errorText(f, t('notifications.webhook.language.failed.detail')),
    );
  } finally {
    savingLanguage = false;
  }
}

const testing = ref(false);

async function sendTest(): Promise<void> {
  if (testing.value) return;
  testing.value = true;
  try {
    if (onSite.value) await toon.testSiteFeedbackWebhook(props.group, props.site);
    else await toon.testGroupFeedbackWebhook(props.group);
    notices.value?.notify(
      'success',
      t('notifications.webhook.tested'),
      t('notifications.webhook.tested.detail'),
    );
  } catch (f) {
    notices.value?.notify(
      'critical',
      t('notifications.webhook.testFailed'),
      errorText(f, t('notifications.webhook.testFailed.detail')),
    );
  } finally {
    testing.value = false;
  }
}

let removed = false;

async function remove(): Promise<void> {
  try {
    if (onSite.value) await toon.deleteSiteFeedbackWebhook(props.group, props.site);
    else await toon.deleteGroupFeedbackWebhook(props.group);
    // On a site the group's channel may take over: ask again rather than guess.
    await load();
    removed = true;
    notices.value?.notify('success', t('notifications.webhook.removed'));
  } catch (f) {
    notices.value?.notify(
      'critical',
      t('notifications.webhook.removeFailed'),
      errorText(f, t('notifications.webhook.removeFailed.detail')),
    );
  }
}

const { open: removeOpen, busy: removeBusy, ask: askRemove, cancel: cancelRemove, confirm: confirmRemove } =
  useConfirm<true>(remove);

/** The button that asked is gone after a removal, and nothing takes focus while the dialog is open. */
function removeClosed(): void {
  cancelRemove();
  if (removed) void moveFocus();
  removed = false;
}
</script>

<template>
  <Notices ref="notices" />

  <section
    v-if="webhook?.available"
    aria-labelledby="heading-feedback-webhook"
    data-testid="feedback-webhook"
  >
    <nldd-container layout="stack" gap="8">
      <SectionHeading
        id="heading-feedback-webhook"
        :size="onSite ? 5 : 4"
        :level="onSite ? 3 : 2"
        :text="t(onSite ? 'notifications.webhook.site.heading' : 'notifications.webhook.group.heading')"
        :intro="t(onSite ? 'notifications.webhook.site.intro' : 'notifications.webhook.group.intro')"
      />

      <nldd-list
        v-if="status !== null && !formOpen"
        appearance="box-base"
        :accessible-label="t('notifications.webhook.status.label')"
      >
        <nldd-list-item size="md">
          <nldd-icon-cell icon="check-mark-circle-filled" size="24" color="success"></nldd-icon-cell>
          <nldd-spacer-cell size="12"></nldd-spacer-cell>
          <nldd-title-cell
            size="display-6"
            :text="status.text"
            :supporting-text="status.detail"
            data-testid="feedback-webhook-status"
          ></nldd-title-cell>
        </nldd-list-item>
      </nldd-list>

      <nldd-accordion v-if="formOpen">
        <nldd-accordion-item
          :text="t('notifications.webhook.steps.summary')"
          data-testid="feedback-webhook-steps"
        >
          <nldd-rich-text>
            <ol>
              <li>{{ t('notifications.webhook.steps.open') }}</li>
              <li>{{ t('notifications.webhook.steps.add') }}</li>
              <li>{{ t('notifications.webhook.steps.copy') }}</li>
            </ol>
            <p>{{ t('notifications.webhook.steps.missing') }}</p>
          </nldd-rich-text>
        </nldd-accordion-item>
      </nldd-accordion>

      <FeedbackWebhookLanguage
        v-if="webhook.configured && !formOpen"
        :language="language"
        :level="onSite ? 4 : 3"
        @choose="saveLanguage"
      />

      <nldd-button-group v-if="status !== null && !formOpen" orientation="horizontal">
        <nldd-button
          v-if="webhook.configured"
          appearance="secondary"
          :text="t('notifications.webhook.test')"
          :loading="testing || undefined"
          data-testid="feedback-webhook-test"
          @click="sendTest"
        ></nldd-button>
        <nldd-button
          ref="replaceButton"
          appearance="secondary"
          :text="status.form"
          data-testid="feedback-webhook-replace"
          @click="show(true)"
        ></nldd-button>
        <nldd-button
          v-if="webhook.configured"
          appearance="critical-transparent"
          :text="t('notifications.webhook.remove')"
          data-testid="feedback-webhook-remove"
          @click="askRemove(true)"
        ></nldd-button>
      </nldd-button-group>

      <nldd-form v-if="formOpen" data-testid="feedback-webhook-form" @submit.prevent="save">
        <nldd-form-field :label="t('notifications.webhook.url.label')" :help-text="urlHint">
          <!-- No password field: a password manager offers to fill and to
               save it. After saving the URL is out of the field anyway. -->
          <nldd-text-field
            ref="urlField"
            name="feedback-webhook-url"
            autocomplete="off"
            keyboard="url"
            no-spellcheck
            :value="url"
            :disabled="saving || undefined"
            data-testid="feedback-webhook-url"
            @input="url = inputValue($event)"
          ></nldd-text-field>
        </nldd-form-field>

        <FeedbackWebhookLanguage
          :language="language"
          :level="onSite ? 4 : 3"
          @choose="newLanguage = $event"
        />

        <nldd-form-actions>
          <nldd-button-group orientation="horizontal">
            <nldd-button
              appearance="primary"
              type="submit"
              :text="t('notifications.webhook.save')"
              :disabled="saving || !canSave || undefined"
              data-testid="feedback-webhook-save"
            ></nldd-button>
            <nldd-button
              v-if="editing"
              appearance="secondary"
              :text="t('notifications.webhook.cancel')"
              :disabled="saving || undefined"
              data-testid="feedback-webhook-cancel"
              @click="closeForm"
            ></nldd-button>
          </nldd-button-group>
        </nldd-form-actions>
      </nldd-form>

      <ConfirmModal
        :open="removeOpen"
        :title="t('notifications.webhook.confirm.title')"
        :text="t(webhook.groupHost === null ? 'notifications.webhook.confirm.text' : 'notifications.webhook.confirm.text.group')"
        :keep-label="t('notifications.webhook.confirm.keep')"
        :confirm-label="t('notifications.webhook.confirm.confirm')"
        :busy="removeBusy"
        @confirm="confirmRemove"
        @close="removeClosed"
      />
    </nldd-container>
  </section>
</template>
