<script setup lang="ts">
/**
 * The member's own account page: who Toon thinks you are, and the one setting
 * that is yours alone, the interface language.
 *
 * Route: /-/profile. The linked sessions keep a page of their own
 * (/-/sessions): the CLI's own documentation points at that address, it is a
 * list with a destructive action per row, and folding it in here would bury
 * the one choice this page exists for. This page links to it instead.
 *
 * The choice is saved on the account, so it holds on every device. The screen
 * switches straight away and rolls back when the call fails, the way the rest
 * of the admin updates optimistically.
 */
import { computed, onMounted, ref } from 'vue';
import { useRoute } from 'vue-router';

import { ApiError } from '@/api/client';
import { setMyLanguage } from '@/api/toon';
import type { MemberLanguage } from '@/api/types';
import FeedbackEmailChoice from '@/components/FeedbackEmailChoice.vue';
import Notices from '@/components/site/Notices.vue';
import { setBreadcrumbs } from '@/composables/breadcrumbs';
import { currentMemberState, fetchCurrentMember } from '@/composables/currentMember';
import {
  browserPreference,
  languageChoice,
  setLocale,
  t,
  type LanguageChoice,
} from '@/i18n';
import { TOON_LOGIN_DOCS_URL } from '@/urls';
import SectionHeading from '@/components/SectionHeading.vue';

const route = useRoute();
const { member } = currentMemberState();

const notices = ref<InstanceType<typeof Notices> | null>(null);
const saving = ref(false);

/** null first: "follow my browser" is where everyone starts. */
const CHOICES: LanguageChoice[] = [null, 'nl', 'en'];

const name = computed(() => member.value?.name?.trim() || t('profile.account.unknown'));
const email = computed(() => member.value?.email ?? '');
const platformRole = computed(() =>
  member.value?.platformRole === 'admin'
    ? t('profile.account.role.admin')
    : t('profile.account.role.member'),
);

function choiceLabel(choice: LanguageChoice): string {
  if (choice === null) return t('profile.language.auto');
  return t(`language.${choice}`);
}

function choiceHint(choice: LanguageChoice): string {
  if (choice === null) {
    return t('profile.language.auto.hint', { language: t(`language.${browserPreference()}`) });
  }
  return t(`profile.language.${choice}.hint`);
}

function savedDetail(choice: LanguageChoice): string {
  if (choice === null) return t('profile.language.saved.detail.auto');
  return choice === 'en'
    ? t('profile.language.saved.detail.en')
    : t('profile.language.saved.detail');
}

function testid(choice: LanguageChoice): string {
  return `language-${choice ?? 'auto'}`;
}

async function choose(choice: LanguageChoice): Promise<void> {
  const previous = languageChoice.value;
  if (choice === previous || saving.value) return;
  saving.value = true;
  // Switch first: the whole point of this control is seeing the language
  // change. The rollback below puts it back if the account refuses.
  setLocale(choice);
  try {
    await setMyLanguage(choice as MemberLanguage | null);
    // The cached session still carries the old value; a later read of it
    // would otherwise resolve the language back to what it was.
    await fetchCurrentMember(true);
    notices.value?.notify('success', t('profile.language.saved'), savedDetail(choice));
  } catch (error) {
    setLocale(previous);
    notices.value?.notify(
      'critical',
      t('profile.language.failed'),
      error instanceof ApiError
        ? (error.problem.detail ?? error.problem.title)
        : t('profile.language.failed.detail'),
    );
  } finally {
    saving.value = false;
  }
}

onMounted(() => {
  setBreadcrumbs(route.path, [{ text: t('nav.overview'), href: '/' }, { text: t('profile.title') }]);
  void fetchCurrentMember().catch(() => null);
});
</script>

<template>
  <nldd-simple-section class="reading-width">
    <Notices ref="notices" />

    <SectionHeading :level="1" :size="1" :text="t('profile.title')" :intro="t('profile.subtitle')" />

    <nldd-spacer size="24"></nldd-spacer>

    <nldd-container layout="stack" gap="24">
      <section aria-labelledby="heading-account">
        <nldd-container layout="stack" gap="8">
          <SectionHeading id="heading-account" :text="t('profile.account.heading')" :intro="t('profile.account.hint')" />
          <nldd-list appearance="box-tinted" :accessible-label="t('profile.account.heading')">
            <!-- The floor of a cell is 160px, and two of those do not fit at 320px. -->
            <nldd-list-item size="md" data-testid="profile-name">
              <nldd-text-cell
                min-width="120px"
                :text="`**${t('profile.account.name')}**`"
              ></nldd-text-cell>
              <nldd-text-cell min-width="120px" :text="name"></nldd-text-cell>
            </nldd-list-item>
            <nldd-list-item size="md" data-testid="profile-email">
              <nldd-text-cell
                min-width="120px"
                :text="`**${t('profile.account.email')}**`"
              ></nldd-text-cell>
              <nldd-text-cell min-width="120px" :text="email"></nldd-text-cell>
            </nldd-list-item>
            <nldd-list-item size="md" data-testid="profile-role">
              <nldd-text-cell
                min-width="120px"
                :text="`**${t('profile.account.role')}**`"
              ></nldd-text-cell>
              <nldd-text-cell min-width="120px" :text="platformRole"></nldd-text-cell>
            </nldd-list-item>
          </nldd-list>
        </nldd-container>
      </section>

      <section aria-labelledby="heading-language">
        <nldd-container layout="stack" gap="8">
          <SectionHeading id="heading-language" :text="t('profile.language.heading')" :intro="t('profile.language.subtitle')" />
          <nldd-list
            type="radiogroup"
            appearance="box-base"
            :accessible-label="t('profile.language.heading')"
            data-testid="language-choice"
          >
            <nldd-list-item
              v-for="choice in CHOICES"
              :key="choice ?? 'auto'"
              radio
              size="md"
              :checked="choice === languageChoice || undefined"
              :data-testid="testid(choice)"
              @change="choose(choice)"
            >
              <!-- The row is the radio itself; the button only draws the shape
                   (decorative), otherwise there is a control inside a control. -->
              <nldd-cell width="fit-content">
                <nldd-radio-button
                  decorative
                  :checked="choice === languageChoice || undefined"
                ></nldd-radio-button>
              </nldd-cell>
              <nldd-spacer-cell size="12"></nldd-spacer-cell>
              <nldd-title-cell
                size="display-6"
                :text="choiceLabel(choice)"
                :supporting-text="choiceHint(choice)"
              ></nldd-title-cell>
            </nldd-list-item>
          </nldd-list>
        </nldd-container>
      </section>

      <FeedbackEmailChoice level="profile" />

      <section aria-labelledby="heading-sessions">
        <nldd-container layout="stack" gap="8">
          <SectionHeading id="heading-sessions" :text="t('profile.sessions.heading')" :intro="t('profile.sessions.body')" />
          <nldd-rich-text>
            <p>
              {{ t('profile.sessions.install.before')
              }}<nldd-link :href="TOON_LOGIN_DOCS_URL" target="_blank" data-testid="profile-cli-install"
                >{{ t('profile.sessions.install.link') }}</nldd-link
              >
            </p>
          </nldd-rich-text>
          <nldd-button
            appearance="secondary"
            start-icon="link"
            :text="t('profile.sessions.link')"
            href="/-/sessions"
            data-testid="profile-sessions"
          ></nldd-button>
        </nldd-container>
      </section>
    </nldd-container>
  </nldd-simple-section>
</template>
