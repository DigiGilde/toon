<script setup lang="ts">
import { computed, ref } from 'vue';

import * as toon from '@/api/toon';
import { accessLabel, accessSummary, formatTimestamp, siteUrl } from '@/format';
import { useSiteGroup } from '@/composables/siteGroup';
import { t } from '@/i18n';
import ErrorBanner from '@/components/ErrorBanner.vue';
import Notices from '@/components/site/Notices.vue';
import ShieldingNotice from '@/components/site/ShieldingNotice.vue';
import UploadZone from '@/components/site/UploadZone.vue';
import SectionHeading from '@/components/SectionHeading.vue';
import CopyNotice from '@/components/CopyNotice.vue';

// The tabs have several roots (notifications beside the content); nothing
// should fall through to the markup.
defineOptions({ inheritAttrs: false });

const props = defineProps<{ group: string; site: string; contentBase: string }>();

const emit = defineEmits<{
  changed: [];
}>();

const siteInfo = useSiteGroup().site;
const notices = ref<InstanceType<typeof Notices> | null>(null);

const uploadBusy = ref(false);
const uploadError = ref<unknown>(null);

const liveUrl = computed(() => siteUrl(props.contentBase, props.group, props.site));

/**
 * "Publieke URL" is a lie the moment anything is restricted, so the label
 * follows the access base; the line below it says who can really see the site.
 */
const addressLabel = computed(() =>
  siteInfo.value.access.base === 'public'
    ? t('site.overview.addressLabel.public')
    : t('site.overview.addressLabel.restricted'),
);

/** Empty until something is copied; sits beside the button, not in a toast. */
const copyNotice = ref('');

async function copyAddress(): Promise<void> {
  try {
    await navigator.clipboard.writeText(liveUrl.value);
    copyNotice.value = t('site.overview.copied');
  } catch {
    // Copying may fail (no permission, no secure context); the address is
    // visible on screen, so say so instead of staying silent.
    copyNotice.value = t('site.overview.copyFailed');
  }
}


// Publishing carries weight and cannot be undone: no optimistic assumption,
// but an explicit action with a confirmation afterwards.
async function publish(file: File): Promise<void> {
  uploadBusy.value = true;
  uploadError.value = null;
  try {
    await toon.upload(props.group, props.site, file, file.name);
    notices.value?.notify(
      'success',
      t('site.overview.published.title'),
      t('site.overview.published.detail'),
    );
    emit('changed');
  } catch (f) {
    uploadError.value = f;
  } finally {
    uploadBusy.value = false;
  }
}

</script>

<template>
  <Notices ref="notices" />

  <nldd-container layout="stack" gap="24">
    <ShieldingNotice :group="group" :site="site" :state="siteInfo.lastPublishedAt" />

    <section aria-labelledby="heading-status">
      <nldd-container layout="stack" gap="8">
        <SectionHeading id="heading-status" :text="t('site.overview.status.heading')" />
        <nldd-container layout="stack" gap="16">
          <template v-if="siteInfo.hasLiveVersion">
            <!-- Both facts about the state of this site, side by side: is it
                 live, and who may look. -->
            <nldd-container layout="wrap" gap="8">
              <nldd-tag color="success" icon="globe" :text="t('site.overview.live')"></nldd-tag>
              <nldd-tag
                color="neutral"
                icon="lock-closed"
                :text="accessLabel(siteInfo.access)"
                data-testid="visibility-tag"
              ></nldd-tag>
            </nldd-container>
            <!-- The site's address is the answer to the whole journey, so it
                 stands here as a block with its own actions, not as a line. -->
            <nldd-box>
              <nldd-container layout="stack" gap="12" padding="16">
                <nldd-container layout="stack" gap="4">
                  <nldd-text size="sm" data-testid="address-label">
                    <p>{{ addressLabel }}</p>
                  </nldd-text>
                  <!-- The size on the text: a link with a size of its own does not wrap,
                       and an address can be longer than the screen is wide. -->
                  <nldd-text size="lg">
                    <p>
                      <nldd-link
                        :href="liveUrl"
                        target="_blank"
                        data-testid="public-url"
                        >{{ liveUrl }}</nldd-link
                      >
                    </p>
                  </nldd-text>
                </nldd-container>

                <nldd-button-group orientation="horizontal">
                  <nldd-button
                    appearance="primary"
                    :text="t('site.overview.copyAddress')"
                    start-icon="copy"
                    type="button"
                    data-testid="copy-address"
                    @click="copyAddress"
                  ></nldd-button>
                  <nldd-button
                    appearance="secondary"
                    :text="t('site.overview.openSite')"
                    start-icon="open-new-page"
                    :href="liveUrl"
                    target="_blank"
                    data-testid="open-site"
                  ></nldd-button>
                </nldd-button-group>

                <CopyNotice :text="copyNotice" data-testid="copy-notice" />

                <nldd-text size="sm" data-testid="visible-to">
                  <p>{{ accessSummary(siteInfo.access) }}</p>
                </nldd-text>
                <nldd-text size="sm">
                  <p>
                    {{
                      t('site.overview.lastDeploy', {
                        timestamp: formatTimestamp(siteInfo.lastPublishedAt),
                      })
                    }}
                  </p>
                </nldd-text>
              </nldd-container>
            </nldd-box>
          </template>
          <template v-else>
            <nldd-container layout="wrap" gap="8">
              <nldd-tag color="neutral" :text="t('site.overview.noLiveVersion')"></nldd-tag>
            </nldd-container>
            <nldd-text>
              <p>{{ t('site.overview.noLiveVersion.hint') }}</p>
            </nldd-text>
          </template>
        </nldd-container>
      </nldd-container>
    </section>

    <section aria-labelledby="heading-upload">
      <nldd-container layout="stack" gap="8">
        <SectionHeading id="heading-upload" :text="t('site.overview.publish.heading')" />
        <nldd-container layout="stack" gap="16">
          <UploadZone :busy="uploadBusy" @file="publish" />
          <ErrorBanner v-if="uploadError" :error="uploadError" />
        </nldd-container>
      </nldd-container>
    </section>
  </nldd-container>
</template>
