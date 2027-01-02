/**
 * Typed functions over the session API (`/-/api/v1`) for the admin SPA.
 * `POST /sites/{group}/{site}/deploys` and
 * `DELETE /sites/{group}/{site}/previews/{ref}` are the deploy API's own
 * paths, shared with CI; the rest follow the same slug addressing and NL API
 * Design Rules conventions.
 */
import { ApiError, request, sendJson } from './client';
import type {
  AuditPurgeHold,
  CliSession,
  DeviceAuthorization,
  FeedbackDetail,
  FeedbackEmailSetting,
  FeedbackPage,
  FeedbackReply,
  FeedbackSettings,
  FeedbackStatus,
  FeedbackStatusFilter,
  FeedbackTargetFilter,
  FeedbackWebhook,
  Group,
  GroupDetail,
  GroupMember,
  InstallationConfig,
  Invitee,
  Key,
  KeyCreated,
  Me,
  Member,
  MemberLanguage,
  MemberSuggestion,
  Operator,
  Overview,
  PlatformRole,
  Preview,
  Role,
  Site,
  SiteDetail,
  SiteMember,
  SiteRepository,
  SiteRepositoryInput,
  SiteStorage,
  Version,
  Volume,
  Access,
} from './types';

const BASE = '/-/api/v1';

/** `base` untouched, every further segment percent-encoded. */
function join(base: string, ...segments: string[]): string {
  return [base, ...segments.map(encodeURIComponent)].join('/');
}

// -- Session --------------------------------------------------------------

/**
 * The logged-in member, with their roles. Raises an ApiError with status 401
 * when there is no (valid) session; the router guard and the landing page use
 * this to tell logged in from logged out.
 */
export function me(): Promise<Me> {
  return request<Me>(`${BASE}/me`);
}

/** The settings of this installation. Needs a session, like `me`. */
export function installationConfig(): Promise<InstallationConfig> {
  return request<InstallationConfig>(`${BASE}/config`);
}

/** Who runs this installation, for the privacy and accessibility pages. Needs no session. */
export function operator(): Promise<Operator> {
  return request<Operator>(`${BASE}/operator`);
}

/**
 * Record the interface language on the account. `null` hands the choice back
 * to the browser. Stored server-side rather than in this browser, so it
 * travels with the member instead of with the device.
 */
export function setMyLanguage(language: MemberLanguage | null): Promise<void> {
  return sendJson<void>('PUT', `${BASE}/me/language`, { language });
}

function sitePath(group: string, site: string): string {
  return join(BASE, 'sites', group, site);
}

function groupPath(group: string): string {
  return join(BASE, 'groups', group);
}

// -- Overview and groups ----------------------------------------------------

export function overview(): Promise<Overview> {
  return request<Overview>(`${BASE}/overview`);
}

export function group(slug: string): Promise<GroupDetail> {
  return request<GroupDetail>(groupPath(slug));
}

export function createGroup(name: string, slug: string): Promise<Group> {
  return sendJson<Group>('POST', `${BASE}/groups`, { name, slug });
}

export function deleteGroup(slug: string): Promise<void> {
  return request<void>(groupPath(slug), { method: 'DELETE' });
}

export function setGroupName(groupSlug: string, name: string): Promise<Group> {
  return request<Group>(`${groupPath(groupSlug)}/name`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ name }),
  });
}

/**
 * Changes the address of a group. The old one keeps redirecting for a while,
 * but the API itself knows only the new one: the next call names it.
 */
export function setGroupSlug(groupSlug: string, slug: string): Promise<Group> {
  return request<Group>(`${groupPath(groupSlug)}/slug`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ slug }),
  });
}

export function setGroupDefaultAccess(slug: string, access: Access): Promise<Group> {
  return sendJson<Group>('PUT', `${groupPath(slug)}/default-access`, access);
}

// -- Sites ----------------------------------------------------------------

export function createSite(groupSlug: string, title: string, slug: string): Promise<Site> {
  return sendJson<Site>('POST', `${groupPath(groupSlug)}/sites`, { title, slug });
}

/** Open to whoever has a role on the site; `group()` needs one in the group. */
export function site(groupSlug: string, siteSlug: string): Promise<SiteDetail> {
  return request<SiteDetail>(sitePath(groupSlug, siteSlug));
}

export function deleteSite(groupSlug: string, siteSlug: string): Promise<void> {
  return request<void>(sitePath(groupSlug, siteSlug), { method: 'DELETE' });
}

export function setSiteTitle(
  groupSlug: string,
  siteSlug: string,
  title: string,
): Promise<Site> {
  return request<Site>(`${sitePath(groupSlug, siteSlug)}/title`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ title }),
  });
}

/**
 * The same for a site; needs a role in its group as well as site admin.
 * `release` takes a slug another site in the group recently gave up, which
 * only a group admin may.
 */
export function setSiteSlug(
  groupSlug: string,
  siteSlug: string,
  slug: string,
  release = false,
): Promise<Site> {
  return request<Site>(`${sitePath(groupSlug, siteSlug)}/slug`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(release ? { slug, release: true } : { slug }),
  });
}

export function setAccess(
  groupSlug: string,
  siteSlug: string,
  access: Access,
): Promise<Site> {
  return sendJson<Site>('PUT', `${sitePath(groupSlug, siteSlug)}/access`, access);
}

export function setExternalSources(
  groupSlug: string,
  siteSlug: string,
  externalSources: boolean,
): Promise<Site> {
  return sendJson<Site>('PUT', `${sitePath(groupSlug, siteSlug)}/external-sources`, { externalSources });
}

export function setSandbox(
  groupSlug: string,
  siteSlug: string,
  sandbox: boolean,
): Promise<Site> {
  return sendJson<Site>('PUT', `${sitePath(groupSlug, siteSlug)}/sandbox`, { sandbox });
}

export function setLiveVersionsKept(
  groupSlug: string,
  siteSlug: string,
  liveVersionsKept: number | null,
): Promise<Site> {
  return sendJson<Site>('PUT', `${sitePath(groupSlug, siteSlug)}/live-versions-kept`, { liveVersionsKept });
}

// -- Invitees -----------------------------------------------------------------

export function invitees(groupSlug: string, siteSlug: string): Promise<Invitee[]> {
  return request<Invitee[]>(`${sitePath(groupSlug, siteSlug)}/invitees`);
}

export function addInvitee(
  groupSlug: string,
  siteSlug: string,
  identifier: string,
): Promise<Invitee> {
  return sendJson<Invitee>('POST', `${sitePath(groupSlug, siteSlug)}/invitees`, { identifier });
}

export function removeInvitee(
  groupSlug: string,
  siteSlug: string,
  inviteeId: string,
): Promise<void> {
  return request<void>(
    join(sitePath(groupSlug, siteSlug), 'invitees', inviteeId),
    { method: 'DELETE' },
  );
}

// -- Secret-link keys ---------------------------------------------------------

export function keys(groupSlug: string, siteSlug: string): Promise<Key[]> {
  return request<Key[]>(`${sitePath(groupSlug, siteSlug)}/keys`);
}

export function createKey(
  groupSlug: string,
  siteSlug: string,
  label: string | null,
  expiresAt: string | null,
): Promise<KeyCreated> {
  return sendJson<KeyCreated>('POST', `${sitePath(groupSlug, siteSlug)}/keys`, { label, expiresAt });
}

export function revokeKey(
  groupSlug: string,
  siteSlug: string,
  selector: string,
): Promise<void> {
  return request<void>(
    join(sitePath(groupSlug, siteSlug), 'keys', selector),
    { method: 'DELETE' },
  );
}

// -- Site repository (trusted CI publishing) -----------------------------------

/**
 * The site's trusted CI repository, or null when nothing is linked yet
 * (404 REPOSITORY_NOT_SET, not an error for the UI). Needs site role editor+.
 */
export async function siteRepository(
  groupSlug: string,
  siteSlug: string,
): Promise<SiteRepository | null> {
  try {
    return await request<SiteRepository>(`${sitePath(groupSlug, siteSlug)}/repository`);
  } catch (error) {
    if (error instanceof ApiError && error.problem.code === 'REPOSITORY_NOT_SET') {
      return null;
    }
    throw error;
  }
}

/** Links (or replaces) the site's trusted repository. Needs site role admin. */
export function setSiteRepository(
  groupSlug: string,
  siteSlug: string,
  input: SiteRepositoryInput,
): Promise<SiteRepository> {
  return sendJson<SiteRepository>('PUT', `${sitePath(groupSlug, siteSlug)}/repository`, input);
}

/**
 * Makes the link accept only workflows that name the site id. One way: there
 * is no call to undo it. Needs site role admin.
 */
export function requireSiteId(groupSlug: string, siteSlug: string): Promise<SiteRepository> {
  return request<SiteRepository>(`${sitePath(groupSlug, siteSlug)}/repository/site-id-required`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ siteIdRequired: true }),
  });
}

/** Unlinks the site's trusted repository. Needs site role admin. */
export function deleteSiteRepository(groupSlug: string, siteSlug: string): Promise<void> {
  return request<void>(`${sitePath(groupSlug, siteSlug)}/repository`, { method: 'DELETE' });
}

// -- CLI device approval ---------------------------------------------------

export function lookupDeviceAuthorization(userCode: string): Promise<DeviceAuthorization> {
  return sendJson<DeviceAuthorization>('POST', `${BASE}/cli/device-authorizations/lookup`, { userCode });
}

export function approveDeviceAuthorization(userCode: string): Promise<void> {
  return sendJson<void>('POST', `${BASE}/cli/device-authorizations/approve`, { userCode });
}

export function denyDeviceAuthorization(userCode: string): Promise<void> {
  return sendJson<void>('POST', `${BASE}/cli/device-authorizations/deny`, { userCode });
}

// -- Linked sessions (CLI sessions) -----------------------------------------

export function cliSessions(): Promise<CliSession[]> {
  return request<CliSession[]>(`${BASE}/me/cli-sessions`);
}

export function revokeCliSession(id: string): Promise<void> {
  return request<void>(join(BASE, 'me', 'cli-sessions', id), {
    method: 'DELETE',
  });
}

// -- Group members -------------------------------------------------------------

export function groupMembers(groupSlug: string): Promise<GroupMember[]> {
  return request<GroupMember[]>(`${groupPath(groupSlug)}/members`);
}

export function addGroupMember(
  groupSlug: string,
  identifier: string,
  role: Role = 'reader',
): Promise<GroupMember> {
  return sendJson<GroupMember>('POST', `${groupPath(groupSlug)}/members`, { identifier, role });
}

export function setGroupRole(
  groupSlug: string,
  memberId: string,
  role: Role,
): Promise<GroupMember> {
  return sendJson<GroupMember>('PUT', join(groupPath(groupSlug), 'members', memberId, 'role'), { role });
}

/**
 * People who can be given a role in this group, matched case-insensitively on
 * name or e-mail. Needs at least two characters: below that the backend
 * refuses with 422 SEARCH_TOO_SHORT rather than hand out the whole directory.
 */
export function searchGroupMembers(
  groupSlug: string,
  query: string,
): Promise<MemberSuggestion[]> {
  return request<MemberSuggestion[]>(
    `${groupPath(groupSlug)}/members/search?q=${encodeURIComponent(query)}`,
  );
}

/**
 * Take someone out of the group. `siteRoles` says what happens to the roles
 * they hold on sites in this group: keeping them is the default here as it is
 * at the API, so taking more than was asked stays a deliberate choice.
 */
export function removeGroupMember(
  groupSlug: string,
  memberId: string,
  siteRoles: 'keep' | 'remove' = 'keep',
): Promise<void> {
  return request<void>(
    `${groupPath(groupSlug)}/members/${encodeURIComponent(memberId)}?siteRoles=${siteRoles}`,
    { method: 'DELETE' },
  );
}

// -- Site members --------------------------------------------------------------

/**
 * Everyone who can reach this site: whoever has a role on it of their own and
 * whoever reaches it through the group. Only the site role is editable through
 * the three calls below; a group role is changed on the group.
 */
export function siteMembers(group: string, site: string): Promise<SiteMember[]> {
  return request<SiteMember[]>(`${sitePath(group, site)}/members`);
}

export function addSiteMember(
  group: string,
  site: string,
  identifier: string,
  role: Role = 'reader',
): Promise<SiteMember> {
  return sendJson<SiteMember>('POST', `${sitePath(group, site)}/members`, { identifier, role });
}

export function setSiteRole(
  group: string,
  site: string,
  memberId: string,
  role: Role,
): Promise<SiteMember> {
  return sendJson<SiteMember>('PUT', join(sitePath(group, site), 'members', memberId, 'role'), { role });
}

/** The same search as on the group, against the members of one site. */
export function searchSiteMembers(
  group: string,
  site: string,
  query: string,
): Promise<MemberSuggestion[]> {
  return request<MemberSuggestion[]>(
    `${sitePath(group, site)}/members/search?q=${encodeURIComponent(query)}`,
  );
}

export function removeSiteMember(group: string, site: string, memberId: string): Promise<void> {
  return request<void>(join(sitePath(group, site), 'members', memberId), {
    method: 'DELETE',
  });
}

// -- Platform members (platform admins only) ------------------------------------

export function platformMembers(): Promise<Member[]> {
  return request<Member[]>(`${BASE}/platform/members`);
}

export function activatePlatformMember(memberId: string): Promise<Member> {
  return request<Member>(join(BASE, 'platform', 'members', memberId, '_activate'), {
    method: 'POST',
  });
}

export function deactivatePlatformMember(memberId: string): Promise<Member> {
  return request<Member>(join(BASE, 'platform', 'members', memberId, '_deactivate'), {
    method: 'POST',
  });
}

export function setPlatformRole(memberId: string, platformRole: PlatformRole): Promise<Member> {
  return sendJson<Member>('PUT', join(BASE, 'platform', 'members', memberId, 'platform-role'), { platformRole });
}

// -- Content volume (platform admins only) ---------------------------------------

export function platformStorage(): Promise<Volume> {
  return request<Volume>(`${BASE}/platform/storage`);
}

// -- Audit purge hold (platform admins only) -------------------------------------

export function auditPurgeHold(): Promise<AuditPurgeHold> {
  return request<AuditPurgeHold>(`${BASE}/platform/audit/purge-hold`);
}

export function startAuditPurgeHold(reason: string): Promise<AuditPurgeHold> {
  return sendJson<AuditPurgeHold>('POST', `${BASE}/platform/audit/purge-hold`, { reason });
}

export function endAuditPurgeHold(reason: string): Promise<AuditPurgeHold> {
  return sendJson<AuditPurgeHold>('POST', `${BASE}/platform/audit/purge-hold/end`, { reason });
}

// -- Versions and rollback --------------------------------------------------

export function siteStorage(groupSlug: string, siteSlug: string): Promise<SiteStorage> {
  return request<SiteStorage>(`${sitePath(groupSlug, siteSlug)}/storage`);
}

/** What of the live version does not load on a shielded site that is not public. */
export type ShieldingRefused = 'modules' | 'fonts';

export function siteShielding(
  groupSlug: string,
  siteSlug: string,
): Promise<{ refused: ShieldingRefused[] }> {
  return request<{ refused: ShieldingRefused[] }>(`${sitePath(groupSlug, siteSlug)}/shielding`);
}

export function versions(groupSlug: string, siteSlug: string): Promise<Version[]> {
  return request<Version[]>(`${sitePath(groupSlug, siteSlug)}/versions`);
}

export function setVersionLive(
  groupSlug: string,
  siteSlug: string,
  versionId: string,
): Promise<Site> {
  return request<Site>(
    join(sitePath(groupSlug, siteSlug), 'versions', versionId, '_set-live'),
    { method: 'POST' },
  );
}

// -- Previews ------------------------------------------------------------------

export function previews(groupSlug: string, siteSlug: string): Promise<Preview[]> {
  return request<Preview[]>(`${sitePath(groupSlug, siteSlug)}/previews`);
}

export function setPreviewAccess(
  groupSlug: string,
  siteSlug: string,
  ref: string,
  access: Access | null,
): Promise<Preview> {
  return sendJson<Preview>('PUT', join(sitePath(groupSlug, siteSlug), 'previews', ref, 'access'), { access });
}

/** Idempotent (204), like the deploy-API teardown. */
export function deletePreview(
  groupSlug: string,
  siteSlug: string,
  ref: string,
): Promise<void> {
  return request<void>(
    join(sitePath(groupSlug, siteSlug), 'previews', ref),
    { method: 'DELETE' },
  );
}

// -- Feedback ------------------------------------------------------------------

/** What the list of a site is narrowed to. Left out, the API answers open items of every target. */
export interface FeedbackQuery {
  status?: FeedbackStatusFilter;
  target?: FeedbackTargetFilter;
  /** One preview, only together with `target: 'preview'`. */
  ref?: string;
  limit?: number;
  /** The `nextCursor` of the page before. */
  cursor?: string;
}

function feedbackPath(group: string, site: string, id: string): string {
  return join(sitePath(group, site), 'feedback', id);
}

export function feedbackList(
  group: string,
  site: string,
  query: FeedbackQuery = {},
): Promise<FeedbackPage> {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(query)) {
    if (value !== undefined) params.set(name, String(value));
  }
  const search = params.toString();
  return request<FeedbackPage>(`${sitePath(group, site)}/feedback${search ? `?${search}` : ''}`);
}

export function feedbackDetail(group: string, site: string, id: string): Promise<FeedbackDetail> {
  return request<FeedbackDetail>(feedbackPath(group, site, id));
}

/** The same status again changes nothing and is not an error. Needs site role editor. */
export function setFeedbackStatus(
  group: string,
  site: string,
  id: string,
  status: FeedbackStatus,
): Promise<FeedbackDetail> {
  return sendJson<FeedbackDetail>('PUT', `${feedbackPath(group, site, id)}/status`, { status });
}

/** Needs site role editor. */
export function addFeedbackReply(
  group: string,
  site: string,
  id: string,
  body: string,
): Promise<FeedbackReply> {
  return sendJson<FeedbackReply>('POST', `${feedbackPath(group, site, id)}/replies`, { body });
}

/** The item goes with its replies and its screenshot. Needs site role admin. */
export function deleteFeedback(group: string, site: string, id: string): Promise<void> {
  return request<void>(feedbackPath(group, site, id), { method: 'DELETE' });
}

/** All three settings in one call, so the site is never on a mix of old and new. Needs site role admin. */
export function setFeedbackSettings(
  group: string,
  site: string,
  settings: FeedbackSettings,
): Promise<Site> {
  return sendJson<Site>('PUT', `${sitePath(group, site)}/feedback-settings`, settings);
}

// -- Notifications about new feedback ----------------------------------------

/** The member's own choice at profile level. */
export function myFeedbackEmail(): Promise<FeedbackEmailSetting> {
  return request<FeedbackEmailSetting>(`${BASE}/me/feedback-email`);
}

/** `null` takes the choice back, to what the levels above it say. */
export function setMyFeedbackEmail(enabled: boolean | null): Promise<FeedbackEmailSetting> {
  return sendJson<FeedbackEmailSetting>('PUT', `${BASE}/me/feedback-email`, { enabled });
}

/** The member's own choice at group level. Any group role. */
export function groupFeedbackEmail(group: string): Promise<FeedbackEmailSetting> {
  return request<FeedbackEmailSetting>(`${groupPath(group)}/feedback-email`);
}

export function setGroupFeedbackEmail(
  group: string,
  enabled: boolean | null,
): Promise<FeedbackEmailSetting> {
  return sendJson<FeedbackEmailSetting>('PUT', `${groupPath(group)}/feedback-email`, { enabled });
}

/** The member's own choice at site level. Site role reader or more. */
export function siteFeedbackEmail(group: string, site: string): Promise<FeedbackEmailSetting> {
  return request<FeedbackEmailSetting>(`${sitePath(group, site)}/feedback-email`);
}

export function setSiteFeedbackEmail(
  group: string,
  site: string,
  enabled: boolean | null,
): Promise<FeedbackEmailSetting> {
  return sendJson<FeedbackEmailSetting>('PUT', `${sitePath(group, site)}/feedback-email`, { enabled });
}

/** Without a URL the webhook that is set keeps its own, and only the language changes. */
export interface WebhookChange {
  url?: string;
  language: MemberLanguage;
}

/** The Mattermost webhook of a group. Needs group role admin. */
export function groupFeedbackWebhook(group: string): Promise<FeedbackWebhook> {
  return request<FeedbackWebhook>(`${groupPath(group)}/feedback-webhook`);
}

export function setGroupFeedbackWebhook(
  group: string,
  change: WebhookChange,
): Promise<FeedbackWebhook> {
  return sendJson<FeedbackWebhook>('PUT', `${groupPath(group)}/feedback-webhook`, change);
}

export function deleteGroupFeedbackWebhook(group: string): Promise<void> {
  return request<void>(`${groupPath(group)}/feedback-webhook`, { method: 'DELETE' });
}

/** Posts a test message in the group's channel. Refused with what is wrong when it does not arrive. */
export function testGroupFeedbackWebhook(group: string): Promise<void> {
  return request<void>(`${groupPath(group)}/feedback-webhook/test`, { method: 'POST' });
}

/** The Mattermost webhook of a site. Needs site role admin. */
export function siteFeedbackWebhook(group: string, site: string): Promise<FeedbackWebhook> {
  return request<FeedbackWebhook>(`${sitePath(group, site)}/feedback-webhook`);
}

export function setSiteFeedbackWebhook(
  group: string,
  site: string,
  change: WebhookChange,
): Promise<FeedbackWebhook> {
  return sendJson<FeedbackWebhook>('PUT', `${sitePath(group, site)}/feedback-webhook`, change);
}

export function deleteSiteFeedbackWebhook(group: string, site: string): Promise<void> {
  return request<void>(`${sitePath(group, site)}/feedback-webhook`, { method: 'DELETE' });
}

/** Posts a test message in the site's own channel, like `testGroupFeedbackWebhook`. */
export function testSiteFeedbackWebhook(group: string, site: string): Promise<void> {
  return request<void>(`${sitePath(group, site)}/feedback-webhook/test`, { method: 'POST' });
}

/**
 * Where the screenshot of an item is served: on this origin, behind the
 * session, so an image element can load it under the admin CSP.
 */
export function feedbackScreenshotUrl(group: string, site: string, id: string): string {
  return `${feedbackPath(group, site, id)}/screenshot`;
}

// -- Upload (deploy via session) -----------------------------------------------

export interface UploadResult {
  versionId: string;
}

/**
 * Live or preview deploy over the session: the same endpoint CI publishes to
 * with a bearer token, here with cookie auth. `file` is the
 * archive to unpack or a single html file; `previewRef` fills the `preview`
 * form field.
 */
export function upload(
  groupSlug: string,
  siteSlug: string,
  file: Blob,
  fileName: string,
  previewRef?: string,
): Promise<UploadResult> {
  const form = new FormData();
  form.set('file', file, fileName);
  if (previewRef) {
    form.set('preview', previewRef);
  }
  return request<UploadResult>(`${sitePath(groupSlug, siteSlug)}/deploys`, {
    method: 'POST',
    body: form,
  });
}
