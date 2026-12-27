<script setup lang="ts">
/**
 * The language of the posts in the Mattermost channel: a choice of its own
 * next to the channel, and a part of the form that sets one.
 */
import type { MemberLanguage } from '@/api/types';
import SectionHeading from '@/components/SectionHeading.vue';
import { t } from '@/i18n';

defineProps<{ language: MemberLanguage; level: 3 | 4 }>();

const emit = defineEmits<{ choose: [MemberLanguage] }>();

const LANGUAGES: readonly MemberLanguage[] = ['nl', 'en'];
</script>

<template>
  <nldd-container layout="stack" gap="8">
    <SectionHeading
      id="heading-feedback-webhook-language"
      :size="6"
      :level="level"
      :text="t('notifications.webhook.language.label')"
    />
    <nldd-list
      type="radiogroup"
      appearance="box-base"
      :accessible-label="t('notifications.webhook.language.label')"
      data-testid="feedback-webhook-language"
    >
      <nldd-list-item
        v-for="code in LANGUAGES"
        :key="code"
        radio
        size="md"
        :checked="code === language || undefined"
        :data-testid="`feedback-webhook-language-${code}`"
        @change="emit('choose', code)"
      >
        <!-- The row is the radio itself. The button only draws the shape
             (decorative), otherwise there is a control inside a control. -->
        <nldd-cell width="fit-content">
          <nldd-radio-button decorative :checked="code === language || undefined"></nldd-radio-button>
        </nldd-cell>
        <nldd-spacer-cell size="12"></nldd-spacer-cell>
        <nldd-title-cell size="display-6" :text="t(`language.${code}`)"></nldd-title-cell>
      </nldd-list-item>
    </nldd-list>
  </nldd-container>
</template>
