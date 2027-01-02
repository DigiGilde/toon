<script setup lang="ts">
import { computed, ref, watch } from 'vue';

import * as toon from '@/api/toon';
import { ApiError, errorText } from '@/api/client';
import type { InstallationConfig, Me, PreviousSlug, RepositoryProvider, SiteRepository } from '@/api/types';
import ConfirmModal from '@/components/ConfirmModal.vue';
import ErrorBanner from '@/components/ErrorBanner.vue';
import Notices from '@/components/site/Notices.vue';
import { fetchCurrentMember } from '@/composables/currentMember';
import { fetchInstallationConfig } from '@/composables/installationConfig';
import { useLoader } from '@/composables/loader';
import { isSiteAdmin as isEffectiveSiteAdmin } from '@/composables/roles';
import { type MessageKey, t } from '@/i18n';
import SectionHeading from '@/components/SectionHeading.vue';
import { useConfirm } from '@/composables/confirm';

/**
 * A sentence cut apart at the placeholders that stand for an element rather
 * than a word, so the inline code and links keep their own tags while the
 * wording stays one catalogue entry. The fragments come back in the order the
 * message names them: one more than there are marks.
 */
function segments(
  key: MessageKey,
  marks: string[],
  values: Record<string, string> = {},
): string[] {
  const filled = t(key, {
    ...values,
    ...Object.fromEntries(marks.map((name, index) => [name, `\u0000${index}\u0000`])),
  });
  return filled.split(/\u0000\d+\u0000/);
}

// See TabOverview.vue for why inheritAttrs is off on every tab.
defineOptions({ inheritAttrs: false });

const props = withDefaults(
  defineProps<{
    group: string;
    site: string;
    contentBase: string;
    /** The old addresses of the site that still redirect, from the page. */
    previousSlugs?: PreviousSlug[];
    /** The same for its group, which every site in the group moves with. */
    groupPreviousSlugs?: PreviousSlug[];
  }>(),
  { previousSlugs: () => [], groupPreviousSlugs: () => [] },
);

const notices = ref<InstanceType<typeof Notices> | null>(null);

const me = ref<Me | null>(null);
const config = ref<InstallationConfig | null>(null);
const repository = ref<SiteRepository | null>(null);

/**
 * Only a site admin may link or unlink a repository (PUT/DELETE on
 * `/repository` is 403 for anyone else); a reader or editor gets a read-only
 * view. Platform admins bypass site roles entirely, same as the backend.
 */
const isSiteAdmin = computed<boolean>(() => {
  if (!me.value) return false;
  if (me.value.platformRole === 'admin') return true;
  const siteRole = me.value.siteRoles.find(
    (r) => r.groupSlug === props.group && r.siteSlug === props.site,
  );
  if (siteRole) return siteRole.effectiveRole === 'admin';
  return me.value.groupRoles.some((r) => r.groupSlug === props.group && r.role === 'admin');
});

// Not the check above: the API gives a platform admin no say in this one.
const mayRequireSiteId = computed<boolean>(() =>
  isEffectiveSiteAdmin(me.value, props.group, props.site),
);

const editing = ref(false);
const formProvider = ref<RepositoryProvider>('github');
const formHost = ref('');
const formOwnerRepo = ref('');
const formLiveBranch = ref('');
const formTouched = ref(false);
const formError = ref<string | null>(null);
const formBusy = ref(false);
// The id fields appear once Toon could not look the repository up itself,
// which is what a private repository looks like from here.
const idsVisible = ref(false);
const formRepositoryId = ref('');
const formOwnerId = ref('');
const idsError = ref<string | null>(null);
// The repository the fields were revealed for, while the input is mid-edit.
const idsPath = ref('');
// Ids copied from the existing link belong to that repository only.
const idsPrefilled = ref(false);


const siteIdNotice = ref('');

const { loading, error } = useLoader(
  () =>
    Promise.all([
      fetchCurrentMember(),
      fetchInstallationConfig(),
      toon.siteRepository(props.group, props.site),
    ]),
  ([loggedIn, settings, repo]) => {
    me.value = loggedIn as Me | null;
    config.value = settings;
    repository.value = repo;
  },
  () => [props.group, props.site],
);

watch(
  () => [props.group, props.site],
  () => {
    closeForm();
    cancelRequire();
    siteIdNotice.value = '';
  },
);

function inputValue(event: Event): string {
  const detail = (event as CustomEvent<{ value?: string }>).detail;
  return detail?.value ?? (event.target as HTMLInputElement | null)?.value ?? '';
}

const forgejoHosts = computed(() => config.value?.ciForgejoHosts ?? []);

/** The hostname a configured Forgejo origin (e.g. "https://code.overheid.nl") resolves to. */
function hostnameOf(origin: string): string {
  try {
    return new URL(origin).hostname;
  } catch {
    return origin;
  }
}

type RepositoryReference =
  | { kind: 'empty' }
  | { kind: 'invalid'; message: string }
  | {
      kind: 'valid';
      owner: string;
      repo: string;
      /** Set only when the input was a URL or git@ address that named its own host. */
      resolved?: { provider: RepositoryProvider; host?: string; label: string };
    };

/**
 * Accepts "owner/repo", and also a pasted repository URL
 * (https, git@ SSH, with or without ".git", a trailing slash or a
 * "/tree/<branch>" suffix). A URL's host must be github.com or one of
 * `ciForgejoHosts` from `/config`; anything else is reported, not silently ignored.
 */
function parseRepositoryReference(raw: string, hosts: string[]): RepositoryReference {
  const input = raw.trim();
  if (!input) return { kind: 'empty' };

  const allowedHostsText = ['github.com', ...hosts.map(hostnameOf)].join(', ');

  function resolveHost(hostname: string): { provider: RepositoryProvider; host?: string; label: string } | null {
    if (hostname === 'github.com') return { provider: 'github', label: 'GitHub' };
    const match = hosts.find((origin) => hostnameOf(origin) === hostname);
    return match
      ? {
          provider: 'forgejo',
          host: match,
          label: t('publish.deploy.form.forgejoLabel', { host: hostname }),
        }
      : null;
  }

  function fromPath(hostname: string, pathname: string): RepositoryReference {
    const segments = pathname.split('/').filter(Boolean);
    if (segments.length < 2) {
      return { kind: 'invalid', message: t('publish.deploy.form.urlNoOwner') };
    }
    const resolved = resolveHost(hostname);
    if (!resolved) {
      return {
        kind: 'invalid',
        message: t('publish.deploy.form.unknownHost', {
          host: hostname,
          allowed: allowedHostsText,
        }),
      };
    }
    return {
      kind: 'valid',
      owner: segments[0]!,
      repo: segments[1]!.replace(/\.git$/, ''),
      resolved,
    };
  }

  const sshMatch = /^git@([^:]+):(.+)$/.exec(input);
  if (sshMatch) return fromPath(sshMatch[1]!, `/${sshMatch[2]}`);

  if (/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(input)) {
    let url: URL;
    try {
      url = new URL(input);
    } catch {
      return { kind: 'invalid', message: t('publish.deploy.form.invalidUrl') };
    }
    return fromPath(url.hostname, url.pathname);
  }

  if (/^[^\s/]+\/[^\s/]+$/.test(input)) {
    const [owner, repo] = input.split('/') as [string, string];
    return { kind: 'valid', owner, repo };
  }

  return { kind: 'invalid', message: t('publish.deploy.form.invalidReference') };
}

const repositoryReference = computed(() => parseRepositoryReference(formOwnerRepo.value, forgejoHosts.value));

const ownerRepoInvalid = computed(
  () => formTouched.value && repositoryReference.value.kind !== 'valid',
);

const repositoryReferenceError = computed(() => {
  const parsed = repositoryReference.value;
  return parsed.kind === 'invalid' ? parsed.message : null;
});

const recognizedRepository = computed(() => {
  const parsed = repositoryReference.value;
  return parsed.kind === 'valid' && parsed.resolved
    ? t('publish.deploy.form.recognized', {
        label: parsed.resolved.label,
        repo: `${parsed.owner}/${parsed.repo}`,
      })
    : null;
});

// A pasted URL names its own provider/host; follow it so the dropdowns below
// show what was understood, while staying editable as a fallback.
watch(repositoryReference, (parsed) => {
  if (parsed.kind === 'valid' && parsed.resolved) {
    formProvider.value = parsed.resolved.provider;
    if (parsed.resolved.host) formHost.value = parsed.resolved.host;
  }
});

function resetIds(): void {
  idsVisible.value = false;
  formRepositoryId.value = '';
  formOwnerId.value = '';
  idsError.value = null;
  idsPath.value = '';
  idsPrefilled.value = false;
}

function openLinkForm(): void {
  formProvider.value = 'github';
  formHost.value = forgejoHosts.value[0] ?? '';
  formOwnerRepo.value = '';
  formLiveBranch.value = '';
  formTouched.value = false;
  formError.value = null;
  resetIds();
  editing.value = true;
}

function openChangeForm(): void {
  /* v8 ignore start -- the only caller is a button that itself renders only when `repository` is already truthy (see template), and nothing changes `repository` between that render and this synchronous click handler */
  if (!repository.value) return;
  /* v8 ignore stop */
  formProvider.value = repository.value.provider;
  formHost.value = repository.value.provider === 'forgejo' ? repository.value.host : (forgejoHosts.value[0] ?? '');
  formOwnerRepo.value = `${repository.value.owner}/${repository.value.repo}`;
  formLiveBranch.value = repository.value.liveBranch ?? '';
  formTouched.value = false;
  formError.value = null;
  resetIds();
  editing.value = true;
}

function closeForm(): void {
  editing.value = false;
  formError.value = null;
}

watch(formProvider, (provider) => {
  if (provider === 'forgejo' && !formHost.value) {
    formHost.value = forgejoHosts.value[0] ?? '';
  }
});

/**
 * The entered ids, `{}` while both fields are empty (Toon then looks the
 * repository up as usual), or null when they cannot be sent as they are.
 */
function enteredIds(): { repositoryId?: number; ownerId?: number } | null {
  const repositoryId = formRepositoryId.value.trim();
  const ownerId = formOwnerId.value.trim();
  if (!idsVisible.value || (repositoryId === '' && ownerId === '')) return {};
  if (!/^\d+$/.test(repositoryId) || !/^\d+$/.test(ownerId)) return null;
  return { repositoryId: Number(repositoryId), ownerId: Number(ownerId) };
}

/** Whether the existing link names the repository the form now names. */
function sameAsLinked(owner: string, repo: string): boolean {
  const linked = repository.value;
  return (
    linked !== null &&
    linked.provider === formProvider.value &&
    (linked.provider === 'github' || linked.host === formHost.value) &&
    `${linked.owner}/${linked.repo}`.toLowerCase() === `${owner}/${repo}`.toLowerCase()
  );
}

watch([repositoryReference, formProvider, formHost], ([parsed]) => {
  if (!idsPrefilled.value) return;
  if (parsed.kind === 'valid' && sameAsLinked(parsed.owner, parsed.repo)) return;
  formRepositoryId.value = '';
  formOwnerId.value = '';
  idsPrefilled.value = false;
});

const idsCommand = computed(() => {
  const parsed = repositoryReference.value;
  const path = parsed.kind === 'valid' ? `${parsed.owner}/${parsed.repo}` : idsPath.value;
  return formProvider.value === 'forgejo'
    ? `curl -s -H "Authorization: token <token>" ${formHost.value}/api/v1/repos/${path} | jq '.id, .owner.id'`
    : `gh api repos/${path} --jq '.id, .owner.id'`;
});

// The same link from the terminal. The repository is named whenever the form
// holds one, so the command does not depend on which checkout it runs in; a
// Forgejo repository needs its URL, as a bare owner/repo means GitHub to the CLI.
// Without --live-branch every branch may go live, as in the form.
const cliLinkCommand = computed(() => {
  const parsed = repositoryReference.value;
  const branch = formLiveBranch.value.trim();
  let command = `toon site link ${props.group}/${props.site}`;
  if (parsed.kind === 'valid') {
    const path = `${parsed.owner}/${parsed.repo}`;
    command += formProvider.value === 'forgejo' ? ` ${formHost.value}/${path}` : ` ${path}`;
  }
  return branch ? `${command} --live-branch ${branch}` : command;
});


async function submitRepository(): Promise<void> {
  formError.value = null;
  idsError.value = null;
  formTouched.value = true;
  const parsed = repositoryReference.value;
  if (parsed.kind !== 'valid') return;
  const ids = enteredIds();
  if (ids === null) {
    idsError.value = t('publish.deploy.form.idsInvalid');
    return;
  }
  formBusy.value = true;
  try {
    const result = await toon.setSiteRepository(props.group, props.site, {
      provider: formProvider.value,
      host: formProvider.value === 'forgejo' ? formHost.value : undefined,
      owner: parsed.owner,
      repo: parsed.repo,
      liveBranch: formLiveBranch.value.trim() === '' ? null : formLiveBranch.value.trim(),
      ...ids,
    });
    repository.value = result;
    editing.value = false;
    notices.value?.notify(
      'success',
      t('publish.deploy.repo.linked'),
      t('publish.deploy.repo.linkedDetail', { repo: `${result.owner}/${result.repo}` }),
    );
  } catch (f) {
    const code = f instanceof ApiError ? f.problem.code : undefined;
    if (code?.startsWith('REPOSITORY_IDS_')) {
      idsError.value = errorText(f, t('publish.deploy.repo.linkFailed'));
      return;
    }
    formError.value = errorText(f, t('publish.deploy.repo.linkFailed'));
    if (code === 'REPOSITORY_NOT_FOUND' && !idsVisible.value) {
      idsVisible.value = true;
      idsPath.value = `${parsed.owner}/${parsed.repo}`;
      if (sameAsLinked(parsed.owner, parsed.repo)) {
        formRepositoryId.value = String(repository.value!.repositoryId);
        formOwnerId.value = String(repository.value!.ownerId);
        idsPrefilled.value = true;
      }
    }
  } finally {
    formBusy.value = false;
  }
}

async function unlinkRepository(): Promise<void> {
  try {
    await toon.deleteSiteRepository(props.group, props.site);
    repository.value = null;
  } catch (f) {
    notices.value?.notify(
      'critical',
      t('publish.deploy.repo.unlinkFailed'),
      errorText(f, t('publish.deploy.repo.unlinkFailedDetail')),
    );
  }
}

const {
  open: unlinkOpen,
  busy: unlinkBusy,
  ask: askUnlink,
  cancel: cancelUnlink,
  confirm: confirmUnlink,
} = useConfirm<true>(unlinkRepository);

async function copySiteId(siteId: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(siteId);
    siteIdNotice.value = t('publish.deploy.siteId.copied');
  } catch {
    // No permission, or no secure context.
    siteIdNotice.value = t('publish.deploy.siteId.copyFailed');
  }
}

async function requireSiteId(): Promise<void> {
  try {
    repository.value = await toon.requireSiteId(props.group, props.site);
  } catch (f) {
    notices.value?.notify(
      'critical',
      t('publish.deploy.siteId.requireFailed'),
      errorText(f, t('publish.deploy.siteId.requireFailedDetail')),
    );
  }
}

const {
  open: requireOpen,
  busy: requireBusy,
  ask: askRequire,
  cancel: cancelRequire,
  confirm: confirmRequire,
} = useConfirm<true>(requireSiteId);

const providerLabel = (provider: RepositoryProvider): string =>
  provider === 'github' ? 'GitHub' : 'Forgejo';

// The snippets upload to the admin API, so `host` is deliberately the CI
// audience from /config, not the content host where the site itself lives.
const host = computed(() => config.value?.ciAudience ?? window.location.origin);
const siteRef = computed(() => `${props.group}/${props.site}`);
// The tab learns the id from the link, so it is known only once one exists.
const siteId = computed(() => repository.value?.siteId);
const liveBranchOrMain = computed(() => repository.value?.liveBranch ?? 'main');

// Matches docs/publishing.md: always pin the action to a commit SHA, never
// to a tag or branch.
const githubSnippet = computed(
  () => `name: Publish

on:
  push:
    branches: [${liveBranchOrMain.value}]
  pull_request:
    types: [opened, synchronize, reopened, closed]

permissions:
  contents: read
  id-token: write

jobs:
  publish:
    if: github.event.action != 'closed'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@<commit-sha>

      - name: Build site
        run: |
          npm ci
          npm run build

      - name: Publish live
        if: github.event_name == 'push'
        uses: DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: ${host.value}
          site: ${siteRef.value}
          site-id: ${siteId.value}
          dist-path: ./dist

      - name: Publish preview
        if: github.event_name == 'pull_request'
        uses: DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: ${host.value}
          site: ${siteRef.value}
          site-id: ${siteId.value}
          dist-path: ./dist
          preview-ref: pr-\${{ github.event.pull_request.number }}

  teardown:
    if: github.event_name == 'pull_request' && github.event.action == 'closed'
    runs-on: ubuntu-latest
    steps:
      - name: Remove preview
        uses: DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: ${host.value}
          site: ${siteRef.value}
          site-id: ${siteId.value}
          preview-ref: pr-\${{ github.event.pull_request.number }}
          teardown: "true"
`,
);

const forgejoSnippet = computed(
  () => `name: Publish

on:
  push:
    branches: [${liveBranchOrMain.value}]
  pull_request:
    types: [opened, synchronize, reopened, closed]

permissions:
  contents: read
  id-token: write

jobs:
  publish:
    if: github.event.action != 'closed'
    runs-on: docker # the runner label of this Forgejo instance
    enable-openid-connect: true
    steps:
      - uses: actions/checkout@<commit-sha>

      - name: Build site
        run: |
          npm ci
          npm run build

      - name: Publish live
        if: github.event_name == 'push'
        uses: https://github.com/DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: ${host.value}
          site: ${siteRef.value}
          site-id: ${siteId.value}
          dist-path: ./dist

      - name: Publish preview
        if: github.event_name == 'pull_request'
        uses: https://github.com/DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: ${host.value}
          site: ${siteRef.value}
          site-id: ${siteId.value}
          dist-path: ./dist
          preview-ref: pr-\${{ github.event.pull_request.number }}

  teardown:
    if: github.event_name == 'pull_request' && github.event.action == 'closed'
    runs-on: docker # the runner label of this Forgejo instance
    enable-openid-connect: true
    steps:
      - name: Remove preview
        uses: https://github.com/DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: ${host.value}
          site: ${siteRef.value}
          site-id: ${siteId.value}
          preview-ref: pr-\${{ github.event.pull_request.number }}
          teardown: "true"
`,
);

const workflowSnippet = computed(() =>
  repository.value?.provider === 'forgejo' ? forgejoSnippet.value : githubSnippet.value,
);

const workflowHint = computed(() =>
  segments('publish.deploy.workflow.hint', ['code'], {
    /* v8 ignore start -- workflowHint is only ever read from `v-if="repository"` in the template, so `repository.value` is always set here and the '?? "github"' fallback cannot run */
    provider: providerLabel(repository.value?.provider ?? 'github'),
    /* v8 ignore stop */
  }),
);

// Matches the workflow files docs/publishing.md shows for each provider.
const workflowPath = computed(() =>
  repository.value?.provider === 'forgejo'
    ? '.forgejo/workflows/publish.yml'
    : '.github/workflows/publish.yml',
);

const workflowPathHint = computed(() => segments('publish.deploy.workflow.path', ['path', 'link']));

const movedSentence = computed(() => segments('publish.deploy.moved.text', ['old', 'new']));

/**
 * What `site:` held in a workflow that has not been told about the new address:
 * every pairing of a group address with a site address but the current one. The
 * redirect dates cannot tell which pairs really existed, a slug that was changed
 * back having been current twice, so a pair that never did may be named too.
 */
const oldSiteValues = computed(() => {
  const groups = [props.group, ...props.groupPreviousSlugs.map((p) => p.slug)];
  const sites = [props.site, ...props.previousSlugs.map((p) => p.slug)];
  return groups.flatMap((group) => sites.map((site) => `${group}/${site}`)).slice(1);
});

const siteIdOptional = computed(() => segments('publish.deploy.siteId.optional', ['code']));

const cliInstall = computed(() => segments('publish.deploy.cli.install', ['repo', 'folder']));

const cliInstallCommands = `uv tool install "git+https://github.com/DigiGilde/toon@beta#subdirectory=cli"
uv tool upgrade toon`;

const cliRun = computed(() => segments('publish.deploy.cli.run', ['run']));

const cliLogin = computed(() =>
  segments('publish.deploy.cli.login', ['login', 'link', 'publish']),
);

const cliSiteId = computed(() => (siteId.value ? ` --site-id ${siteId.value}` : ''));

const cliSnippet = computed(
  () => `toon login --host ${host.value}

# Live: replaces what visitors see right away
toon publish ./dist --host ${host.value} --site ${siteRef.value}${cliSiteId.value}

# Preview: its own path, leaves the live site untouched
toon publish ./dist --host ${host.value} --site ${siteRef.value}${cliSiteId.value} --preview pr-42

toon logout
`,
);
</script>

<template>
  <Notices ref="notices" />

  <nldd-activity-indicator
    v-if="loading"
    :text="t('publish.deploy.loading')"
  ></nldd-activity-indicator>

  <ErrorBanner v-else-if="error" :error="error" />

  <nldd-container v-else layout="stack" gap="24" class="deploy">
    <!-- In a container of its own, which the reading width below applies to. -->
    <nldd-container v-if="oldSiteValues.length > 0" layout="stack">
      <nldd-banner
        variant="warning"
        :text="t('publish.deploy.moved.title')"
        data-testid="deploy-moved"
      >
        <nldd-rich-text>
          <p>
            {{ movedSentence[0]
            }}<template v-for="(address, index) in oldSiteValues" :key="address"
              >{{ index > 0 ? t('publish.deploy.moved.or') : ''
              }}<code translate="no">site: {{ address }}</code></template
            >{{ movedSentence[1] }}<code translate="no">site: {{ group }}/{{ site }}</code>{{
              movedSentence[2]
            }}
          </p>
        </nldd-rich-text>
      </nldd-banner>
    </nldd-container>

    <section aria-labelledby="heading-repository">
      <nldd-container layout="stack" gap="8">
        <SectionHeading id="heading-repository" :text="t('publish.deploy.heading')" :intro="t('publish.deploy.intro')" />

        <nldd-accordion>
          <nldd-accordion-item :text="t('publish.deploy.safety.summary')" data-testid="deploy-safety">
            <nldd-rich-text>
              <ul>
                <li>{{ t('publish.deploy.safety.noSecret') }}</li>
                <li>{{ t('publish.deploy.safety.scoped') }}</li>
                <li>{{ t('publish.deploy.safety.liveRestricted') }}</li>
                <li>{{ t('publish.deploy.safety.previews') }}</li>
                <li>{{ t('publish.deploy.safety.audited') }}</li>
                <li>{{ t('publish.deploy.safety.unlink') }}</li>
              </ul>
            </nldd-rich-text>
          </nldd-accordion-item>
        </nldd-accordion>

        <nldd-container layout="stack" gap="16">
          <template v-if="!editing">
            <template v-if="repository">
              <nldd-box>
                <nldd-container layout="stack" gap="8" padding="16">
                  <nldd-text data-testid="repository-name">
                    <p>
                      {{ providerLabel(repository.provider) }} -
                      {{ repository.owner }}/{{ repository.repo }}
                    </p>
                  </nldd-text>
                  <nldd-text size="sm">
                    <p>{{ repository.host }}</p>
                  </nldd-text>
                  <nldd-text size="sm" data-testid="repository-live-branch">
                    <p>
                      {{
                        t('publish.deploy.repo.liveBranch', {
                          branch: repository.liveBranch ?? t('publish.deploy.repo.anyBranch'),
                        })
                      }}
                    </p>
                  </nldd-text>
                  <nldd-text size="sm">
                    <p>
                      {{
                        t('publish.deploy.repo.linkedBy', {
                          who: repository.createdBy || t('publish.deploy.repo.unknownWho'),
                        })
                      }}
                    </p>
                  </nldd-text>
                  <nldd-banner
                    v-if="!repository.idsConfirmed"
                    size="sm"
                    :text="t('publish.deploy.repo.unconfirmed')"
                    :supporting-text="t('publish.deploy.repo.unconfirmedDetail')"
                    data-testid="repository-unconfirmed"
                  ></nldd-banner>
                </nldd-container>
              </nldd-box>
              <nldd-button-group v-if="isSiteAdmin" orientation="horizontal">
                <nldd-button
                  appearance="secondary"
                  :text="t('publish.deploy.repo.change')"
                  data-testid="repository-change"
                  @click="openChangeForm"
                ></nldd-button>
                <nldd-button
                  appearance="critical-transparent"
                  :text="t('publish.deploy.repo.unlink')"
                  data-testid="repository-unlink"
                  @click="askUnlink(true)"
                ></nldd-button>
              </nldd-button-group>
            </template>
            <template v-else-if="isSiteAdmin">
              <nldd-inline-dialog
                icon="link"
                :text="t('publish.deploy.repo.empty')"
                :supporting-text="t('publish.deploy.repo.emptyAdmin')"
                data-testid="repository-empty"
              ></nldd-inline-dialog>
              <nldd-button
                appearance="primary"
                :text="t('publish.deploy.repo.link')"
                width="fit-content"
                data-testid="repository-link"
                @click="openLinkForm"
              ></nldd-button>
            </template>
            <template v-else>
              <nldd-inline-dialog
                icon="link"
                :text="t('publish.deploy.repo.empty')"
                :supporting-text="t('publish.deploy.repo.emptyReader')"
                data-testid="repository-empty"
              ></nldd-inline-dialog>
            </template>
          </template>

          <nldd-form v-else data-testid="repository-form" @submit.prevent="submitRepository">
            <nldd-form-field :label="t('publish.deploy.form.provider')">
              <nldd-dropdown width="180px">
                <select
                  :value="formProvider"
                  :aria-label="t('publish.deploy.form.provider')"
                  data-testid="repository-provider"
                  @change="formProvider = ($event.target as HTMLSelectElement).value as RepositoryProvider"
                >
                  <option value="github">GitHub</option>
                  <option value="forgejo">Forgejo</option>
                </select>
              </nldd-dropdown>
            </nldd-form-field>

            <nldd-form-field
              v-if="formProvider === 'forgejo'"
              :label="t('publish.deploy.form.host')"
            >
              <nldd-dropdown width="20rem">
                <select
                  :value="formHost"
                  :aria-label="t('publish.deploy.form.host')"
                  data-testid="repository-host"
                  @change="formHost = ($event.target as HTMLSelectElement).value"
                >
                  <option v-for="candidate in forgejoHosts" :key="candidate" :value="candidate">
                    {{ candidate }}
                  </option>
                </select>
              </nldd-dropdown>
            </nldd-form-field>

            <nldd-form-field
              :label="t('publish.deploy.form.repo')"
              :help-text="t('publish.deploy.form.repoHelp')"
            >
              <nldd-text-field
                name="repository-owner-repo"
                width="20rem"
                :placeholder="t('publish.deploy.form.repoPlaceholder')"
                required
                :value="formOwnerRepo"
                :invalid="ownerRepoInvalid || formError !== null || undefined"
                :unmet="
                  repositoryReferenceError !== null
                    ? 'repository-reference-invalid'
                    : formError !== null
                      ? 'repository-server'
                      : undefined
                "
                data-testid="repository-owner-repo"
                @input="formOwnerRepo = inputValue($event)"
              ></nldd-text-field>
              <nldd-text v-if="recognizedRepository" size="sm" data-testid="repository-recognized">
                <p>{{ recognizedRepository }}</p>
              </nldd-text>
              <nldd-validation-list>
                <nldd-validation-item id="repository-owner-repo-required" required>
                  {{ t('publish.deploy.form.repoRequired') }}
                </nldd-validation-item>
                <nldd-validation-item id="repository-reference-invalid">
                  {{ repositoryReferenceError }}
                </nldd-validation-item>
                <nldd-validation-item id="repository-server">
                  {{ formError }}
                </nldd-validation-item>
              </nldd-validation-list>
            </nldd-form-field>

            <template v-if="idsVisible">
              <nldd-rich-text data-testid="repository-ids-explanation">
                <template v-if="formProvider === 'github'">
                  <p>{{ t('publish.deploy.form.idsIntroGithub') }}</p>
                  <nldd-code-viewer language="bash" data-testid="repository-ids-cli">{{
                    cliLinkCommand
                  }}</nldd-code-viewer>
                  <p>{{ t('publish.deploy.form.idsManual') }}</p>
                </template>
                <p v-else>{{ t('publish.deploy.form.idsIntro') }}</p>
                <nldd-code-viewer language="bash" data-testid="repository-ids-command">{{
                  idsCommand
                }}</nldd-code-viewer>
                <p>{{ t('publish.deploy.form.idsWrong') }}</p>
              </nldd-rich-text>
              <nldd-form-field :label="t('publish.deploy.form.repositoryId')">
                <nldd-text-field
                  name="repository-id"
                  width="12rem"
                  keyboard="numeric"
                  no-spellcheck
                  :value="formRepositoryId"
                  :invalid="idsError !== null || undefined"
                  :unmet="idsError !== null ? 'repository-ids-error' : undefined"
                  data-testid="repository-id"
                  @input="formRepositoryId = inputValue($event)"
                ></nldd-text-field>
              </nldd-form-field>
              <nldd-form-field :label="t('publish.deploy.form.ownerId')">
                <nldd-text-field
                  name="repository-owner-id"
                  width="12rem"
                  keyboard="numeric"
                  no-spellcheck
                  :value="formOwnerId"
                  :invalid="idsError !== null || undefined"
                  :unmet="idsError !== null ? 'repository-ids-error' : undefined"
                  data-testid="repository-owner-id"
                  @input="formOwnerId = inputValue($event)"
                ></nldd-text-field>
                <nldd-validation-list>
                  <nldd-validation-item id="repository-ids-error">
                    {{ idsError }}
                  </nldd-validation-item>
                </nldd-validation-list>
              </nldd-form-field>
            </template>

            <nldd-form-field
              :label="t('publish.deploy.form.branch')"
              optional
              :help-text="t('publish.deploy.form.branchHelp')"
            >
              <nldd-text-field
                name="repository-live-branch"
                width="20rem"
                :placeholder="t('publish.deploy.form.branchPlaceholder')"
                :value="formLiveBranch"
                data-testid="repository-live-branch-input"
                @input="formLiveBranch = inputValue($event)"
              ></nldd-text-field>
            </nldd-form-field>

            <!-- The GitHub id explanation above names the same command already. -->
            <nldd-rich-text v-if="!(idsVisible && formProvider === 'github')" data-testid="repository-cli-hint">
              <p>{{ t('publish.deploy.form.cliHint') }}</p>
              <nldd-code-viewer language="bash" data-testid="repository-cli-command">{{
                cliLinkCommand
              }}</nldd-code-viewer>
            </nldd-rich-text>

            <nldd-form-actions>
              <nldd-button-group>
                <nldd-button
                  appearance="secondary"
                  :text="t('publish.deploy.form.cancel')"
                  type="button"
                  data-testid="repository-cancel"
                  @click="closeForm"
                ></nldd-button>
                <nldd-button
                  appearance="primary"
                  type="submit"
                  :text="t('publish.deploy.form.submit')"
                  :loading="formBusy || undefined"
                  data-testid="repository-save"
                ></nldd-button>
              </nldd-button-group>
            </nldd-form-actions>
          </nldd-form>

          <nldd-box v-if="repository" data-testid="site-id-block">
            <nldd-container layout="stack" gap="12" padding="16">
              <nldd-container layout="stack" gap="4">
                <nldd-text size="sm"><p>{{ t('publish.deploy.siteId.label') }}</p></nldd-text>
                <nldd-rich-text>
                  <p><code translate="no" data-testid="site-id">{{ repository.siteId }}</code></p>
                </nldd-rich-text>
              </nldd-container>

              <nldd-button-group orientation="horizontal">
                <nldd-button
                  appearance="secondary"
                  :text="t('publish.deploy.siteId.copy')"
                  start-icon="copy"
                  type="button"
                  data-testid="site-id-copy"
                  @click="copySiteId(repository.siteId)"
                ></nldd-button>
              </nldd-button-group>

              <!-- A status line, not a toast: it belongs to this button and
                   has to be announced when it appears after the copy too. -->
              <nldd-text size="sm" role="status" data-testid="site-id-copy-notice"><p>{{
                siteIdNotice
              }}</p></nldd-text>

              <!-- Also a status line: the sentence changes once the site id is
                   required, and that change has to be announced. -->
              <nldd-rich-text role="status" data-testid="site-id-requirement">
                <p v-if="repository.siteIdRequired">{{ t('publish.deploy.siteId.required') }}</p>
                <p v-else-if="mayRequireSiteId">
                  {{ siteIdOptional[0] }}<code>site-id</code>{{ siteIdOptional[1] }}
                </p>
                <p v-else>{{ t('publish.deploy.siteId.optionalReader') }}</p>
              </nldd-rich-text>

              <nldd-button-group
                v-if="mayRequireSiteId && !repository.siteIdRequired"
                orientation="horizontal"
              >
                <nldd-button
                  appearance="secondary"
                  :text="t('publish.deploy.siteId.require')"
                  type="button"
                  data-testid="site-id-require"
                  @click="askRequire(true)"
                ></nldd-button>
              </nldd-button-group>
            </nldd-container>
          </nldd-box>

          <nldd-rich-text v-if="repository">
            <p>{{ workflowHint[0] }}<code>&lt;commit-sha&gt;</code>{{ workflowHint[1] }}</p>
            <p>
              {{ workflowPathHint[0] }}<code>{{ workflowPath }}</code
              >{{ workflowPathHint[1]
              }}<nldd-link
                :href="`/${group}/${site}/versions`"
                data-testid="deploy-to-versions"
              >{{ t('site.tabs.versions') }}</nldd-link
              >{{ workflowPathHint[2] }}
            </p>
            <nldd-code-viewer language="yaml" data-testid="workflow-snippet">{{
              workflowSnippet
            }}</nldd-code-viewer>
          </nldd-rich-text>
        </nldd-container>
      </nldd-container>
    </section>

    <section aria-labelledby="heading-cli">
      <nldd-container layout="stack" gap="8">
        <SectionHeading id="heading-cli" :text="t('publish.deploy.cli.heading')" />
        <nldd-rich-text>
          <p>
            {{ cliInstall[0]
            }}<nldd-link href="https://github.com/DigiGilde/toon" data-testid="toon-cli-repo-link"
              >github.com/DigiGilde/toon</nldd-link
            >{{ cliInstall[1] }}<code>cli/</code>{{ cliInstall[2] }}
          </p>
          <nldd-code-viewer language="bash" data-testid="cli-install">{{ cliInstallCommands }}</nldd-code-viewer>
          <p>{{ cliRun[0] }}<code>uv run --project cli toon ...</code>{{ cliRun[1] }}</p>
          <p>
            {{ cliLogin[0] }}<code>toon login</code>{{ cliLogin[1]
            }}<nldd-link href="/cli-link" data-testid="cli-link-link">/cli-link</nldd-link
            >{{ cliLogin[2] }}<code>toon publish</code>{{ cliLogin[3] }}
          </p>
          <nldd-code-viewer language="bash" data-testid="cli-snippet">{{ cliSnippet }}</nldd-code-viewer>
        </nldd-rich-text>
      </nldd-container>
    </section>
  </nldd-container>

  <ConfirmModal
    :open="unlinkOpen"
    :title="t('publish.deploy.unlink.title')"
    :text="t('publish.deploy.unlink.text')"
    :keep-label="t('publish.deploy.unlink.keep')"
    :confirm-label="t('publish.deploy.unlink.confirm')"
    :busy="unlinkBusy"
    @confirm="confirmUnlink"
    @close="cancelUnlink"
  />

  <ConfirmModal
    :open="requireOpen"
    :title="t('publish.deploy.requireSiteId.title')"
    :text="t('publish.deploy.requireSiteId.text')"
    :keep-label="t('publish.deploy.requireSiteId.keep')"
    :confirm-label="t('publish.deploy.requireSiteId.confirm')"
    :busy="requireBusy"
    @confirm="confirmRequire"
    @close="cancelRequire"
  />
</template>

<style scoped>
/* The reading width for everything but the code: nldd-rich-text keeps its own
   text at 720 px and lets a code viewer run to the full work width. */
.deploy nldd-container > :not(nldd-container, nldd-rich-text) {
  max-width: var(--toon-reading-width);
}
</style>
