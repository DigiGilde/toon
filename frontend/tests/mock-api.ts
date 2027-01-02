/**
 * In-memory fake of the session API (`/-/api/v1`) for the vitest suite.
 * Every call goes through `fetch` itself (no serialisation boundary), so
 * multipart bodies stay real `FormData` instances.
 *
 * `makeMockBackend()` returns an isolated instance with its own state, so
 * tests cannot affect each other; a test hands its `fetch` to
 * `vi.stubGlobal('fetch', ...)`.
 */
import type {
  AuditPurgeHold,
  CliSession,
  DeviceAuthorization,
  FeedbackCurrentVersion,
  FeedbackDetail,
  FeedbackIdentity,
  FeedbackItem,
  FeedbackPage,
  FeedbackReply,
  FeedbackStatus,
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
  MyGroupRole,
  Operator,
  MySiteRole,
  Overview,
  PlatformRole,
  Preview,
  PreviousSlug,
  RepositoryProvider,
  Role,
  Site,
  SiteDetail,
  SiteMember,
  SiteRepository,
  SiteStorage,
  Version,
  Volume,
  Access,
  AccessBase,
} from '../src/api/types';

/** CI settings in the mock's `/config`, matching a real CI setup for local dev. */
const MOCK_CI_FORGEJO_HOSTS = ['https://code.overheid.nl'];
const MOCK_CI_AUDIENCE = 'https://toon.test';

/** Id of the demo site that `defaultData()` seeds. */
const MOCK_SITE_ID = '3f2b8a1e-5d4c-4e9a-9b6f-7c1d2e3a4b5c';

// Mirrors constants.py, so the mock rejects exactly what the real
// backend rejects.
const SLUG_RE = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/;
const RESERVED_SLUGS = new Set(['admin', 'robots.txt', 'favicon.ico', '.well-known', 'cli-link']);
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

// Mirrors backend/src/toon/expiry.py, so the mock rejects and defaults
// exactly what the real backend does.
const DEFAULT_VALIDITY_DAYS = 90;
const MAX_VALIDITY_DAYS = 365;

type ExpiryResolution = { ok: true; expiresAt: string } | { ok: false; response: Response };

function resolveExpiry(requested: string | null): ExpiryResolution {
  const now = Date.now();
  if (requested === null) {
    return { ok: true, expiresAt: new Date(now + DEFAULT_VALIDITY_DAYS * 24 * 60 * 60 * 1000).toISOString() };
  }
  const requestedMs = new Date(requested).getTime();
  if (requestedMs <= now) {
    return {
      ok: false,
      response: problem(422, 'Onverwerkbare invoer', 'De vervaldatum ligt in het verleden.', 'EXPIRY_IN_PAST'),
    };
  }
  if (requestedMs > now + MAX_VALIDITY_DAYS * 24 * 60 * 60 * 1000) {
    return {
      ok: false,
      response: problem(
        422,
        'Onverwerkbare invoer',
        `De vervaldatum mag hoogstens ${MAX_VALIDITY_DAYS} dagen vooruit liggen.`,
        'EXPIRY_TOO_FAR',
      ),
    };
  }
  return { ok: true, expiresAt: requested };
}

// Mirrors _validate_text in api/admin/common.py plus the cap of the name and title
// routes, in its order: strip, not empty, at most 200 characters (code points,
// as Python counts them), no control or format characters.
const TEXT_MAX_LENGTH = 200;
const FORBIDDEN_CHARACTERS = /[\p{Cc}\p{Cf}]/u;

type TextResolution = { ok: true; text: string } | { ok: false; response: Response };

function resolveText(requested: string, field: string): TextResolution {
  const text = requested.trim();
  if (text === '') {
    return {
      ok: false,
      response: problem(422, 'Onverwerkbare invoer', `Veld '${field}' mag niet leeg zijn.`, 'FIELD_EMPTY'),
    };
  }
  if ([...text].length > TEXT_MAX_LENGTH) {
    return {
      ok: false,
      response: problem(
        422,
        'Onverwerkbare invoer',
        `Veld '${field}' mag hoogstens ${TEXT_MAX_LENGTH} tekens lang zijn.`,
        'FIELD_TOO_LONG',
      ),
    };
  }
  if (FORBIDDEN_CHARACTERS.test(text)) {
    return {
      ok: false,
      response: problem(
        422,
        'Onverwerkbare invoer',
        `Veld '${field}' mag geen stuur- of opmaaktekens bevatten.`,
        'FIELD_CONTROL_CHARACTERS',
      ),
    };
  }
  return { ok: true, text };
}

// Mirrors constants.py: how long an old address keeps redirecting, and how
// many of them may redirect at once.
const SLUG_REDIRECT_DAYS = 30;
const MAX_PREVIOUS_SLUGS = 5;
const AMSTERDAM = 'Europe/Amsterdam';
const HOUR_MS = 60 * 60 * 1000;

/** What the clock on the wall in Amsterdam says at `instant`, read as if it were UTC. */
function amsterdamWallClock(instant: number): number {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat('en-US', {
      timeZone: AMSTERDAM,
      hourCycle: 'h23',
      year: 'numeric',
      month: 'numeric',
      day: 'numeric',
      hour: 'numeric',
      minute: 'numeric',
      second: 'numeric',
    })
      .formatToParts(instant)
      .map((part) => [part.type, Number(part.value)]),
  ) as Record<'year' | 'month' | 'day' | 'hour' | 'minute' | 'second', number>;
  return Date.UTC(
    parts.year,
    parts.month - 1,
    parts.day,
    parts.hour,
    parts.minute,
    parts.second,
  );
}

/**
 * When an address that changes now stops redirecting, like slug_window.py: at
 * midnight in Amsterdam after the 30th day, so day 31 starts without it.
 */
function redirectEnd(): string {
  const today = new Date(amsterdamWallClock(Date.now()));
  const midnight = Date.UTC(
    today.getUTCFullYear(),
    today.getUTCMonth(),
    today.getUTCDate() + SLUG_REDIRECT_DAYS + 1,
  );
  // Read the offset shortly before that midnight: on the day the clocks change
  // it is still the old one, and the old one is the one that midnight is in.
  const before = midnight - 2 * HOUR_MS;
  return new Date(midnight - (amsterdamWallClock(before) - before)).toISOString();
}

/** The old addresses that still redirect, newest first. */
function redirecting(previous: PreviousSlug[]): PreviousSlug[] {
  return previous.filter((p) => new Date(p.redirectsUntil).getTime() > Date.now());
}

interface Addressed {
  slug: string;
  previousSlugs: PreviousSlug[];
}

/**
 * The refusals of an address change that come after the validation, in the
 * backend's order: the limit of old addresses first, then a slug that is taken.
 * A slug is taken by another's current address, and for a while after by its
 * old one. `others` are the groups, or the other sites in the group.
 */
function addressRefusal(
  entity: Addressed,
  slug: string,
  others: Addressed[],
  taken: { current: string; recent: string },
): Response | null {
  const kept = redirecting(entity.previousSlugs);
  if (kept.length >= MAX_PREVIOUS_SLUGS && !kept.some((p) => p.slug === slug)) {
    return problem(
      409,
      'Te veel oude adressen',
      `Dit heeft al ${MAX_PREVIOUS_SLUGS} oude adressen die nog doorsturen. Zet een oud adres terug, of wacht tot er een is verlopen.`,
      'TOO_MANY_PREVIOUS_SLUGS',
    );
  }
  if (others.some((other) => other.slug === slug)) {
    return problem(409, 'Adres bestaat al', taken.current, 'SLUG_EXISTS');
  }
  if (others.some((other) => redirecting(other.previousSlugs).some((p) => p.slug === slug))) {
    return problem(409, 'Adres bestaat al', taken.recent, 'SLUG_EXISTS');
  }
  return null;
}

/** The old address becomes a previous one; an address of its own that is taken back leaves the list. */
function applyAddress(entity: Addressed, slug: string): void {
  const kept = redirecting(entity.previousSlugs).filter((p) => p.slug !== slug);
  entity.previousSlugs = [{ slug: entity.slug, redirectsUntil: redirectEnd() }, ...kept];
  entity.slug = slug;
}

function slugInvalid(slug: string): Response {
  return problem(
    422,
    'Ongeldig adres',
    `"${slug}" is geen geldig of toegestaan adres.`,
    'SLUG_INVALID',
  );
}

/**
 * Content origin the mock hands out in `/config`. Deliberately a different host
 * from the tests' admin origin (https://toon.test), so that a link built on
 * `window.location.origin` by accident stands out in the tests.
 */
export const MOCK_CONTENT_BASE = 'https://sites.toon.test';

/**
 * A group member as `group_members` holds it: the site roles on the wire row
 * are derived from `siteRoles` below, exactly as the backend joins them in.
 */
type MockGroupMember = Omit<GroupMember, 'siteRoles'>;

/** A role on one site, as `site_members` holds it in the backend. */
interface MockSiteRole {
  groupSlug: string;
  siteSlug: string;
  identifier: string;
  role: Role;
}

/**
 * A feedback item as the mock keeps it: the wire shape without what the
 * backend derives on every answer from the site's current address and the
 * replies (`page.url`, `highlightUrl`, `replyCount`).
 */
interface MockFeedback extends Omit<FeedbackDetail, 'page' | 'highlightUrl' | 'replyCount' | 'currentVersion'> {
  groupSlug: string;
  siteSlug: string;
  page: { path: string; title: string | null; fragment: string | null };
}

interface MockData {
  /** id of the logged-in member in `members`, or null for an anonymous visitor. */
  loggedInMemberId: string | null;
  members: Member[];
  groups: Group[];
  groupMembers: MockGroupMember[];
  /** Roles that hold on one site; the members list of a site is derived from these plus the group roles. */
  siteRoles: MockSiteRole[];
  sites: Site[];
  versions: Version[];
  /** What the shielding refuses of every live version, while a site is shielded and not public. */
  shieldingRefuses: string[];
  /** What every site's storage endpoint reports about usage and quota. */
  storage: Pick<SiteStorage, 'usedBytes' | 'maxBytes'>;
  /** The platform default of previous live versions kept; 0 keeps all. */
  defaultLiveVersionsKept: number;
  previews: Preview[];
  invitees: Invitee[];
  keys: Key[];
  repositories: SiteRepository[];
  /** In no particular order: the list endpoint sorts. */
  feedback: MockFeedback[];
  deviceAuthorizations: MockDeviceAuthorization[];
  cliSessions: CliSession[];
  /** The interface language on the logged-in account; null is "follow my browser". */
  myLanguage: MemberLanguage | null;
  /** What `GET /operator` answers: who runs this installation. */
  operator: Operator;
  /** The open pause of the nightly audit purge; null while the purge runs. */
  auditPurgeHold: AuditPurgeHold['hold'];
}

/** A device-flow authorization pending approval, as the CLI creates it. */
interface MockDeviceAuthorization extends DeviceAuthorization {
  status: 'pending' | 'approved' | 'denied';
}

function now(): string {
  return new Date().toISOString();
}

const DUTCH_MONTHS = [
  'januari',
  'februari',
  'maart',
  'april',
  'mei',
  'juni',
  'juli',
  'augustus',
  'september',
  'oktober',
  'november',
  'december',
];

/** Mirrors the server's fallback for a key created without a label (access/keys.py). */
function defaultKeyLabel(): string {
  const moment = new Date();
  return `Link van ${moment.getDate()} ${DUTCH_MONTHS[moment.getMonth()]}`;
}

function defaultData(): MockData {
  const firstDeploy = '2026-07-10T09:00:00.000Z';
  const lastPublishedAt = '2026-07-17T14:32:00.000Z';
  return {
    loggedInMemberId: 'lid-1',
    members: [
      {
        id: 'lid-1',
        ssoSubject: 'dev-beheerder',
        email: 'beheerder@voorbeeld.nl',
        name: 'Bea Heerder',
        platformRole: 'admin',
        status: 'active',
        isBootstrap: true,
        createdAt: '2026-01-08T09:12:00Z',
        lastLoginAt: lastPublishedAt,
        lastActiveAt: lastPublishedAt,
      },
      {
        id: 'lid-2',
        ssoSubject: 'weg-lid',
        email: 'weg@voorbeeld.nl',
        name: 'Wim Weg',
        platformRole: 'member',
        status: 'deactivated',
        createdAt: '2026-09-15T14:40:00Z',
        lastLoginAt: null,
        lastActiveAt: null,
      },
      // Three more so the three sort orders on the platform page actually
      // differ from each other in dev: alphabetically, by creation and by last
      // activity these five come out in three different sequences.
      {
        id: 'lid-3',
        ssoSubject: 'ada-redacteur',
        email: 'ada@voorbeeld.nl',
        name: 'Ada Vermeer',
        platformRole: 'member',
        status: 'active',
        createdAt: '2026-03-02T11:05:00Z',
        lastLoginAt: '2026-09-16T08:30:00Z',
        lastActiveAt: '2026-09-16T08:30:00Z',
      },
      {
        id: 'lid-4',
        ssoSubject: 'zoe-lezer',
        email: 'zoe@voorbeeld.nl',
        name: 'Zoë de Wit',
        platformRole: 'member',
        status: 'active',
        createdAt: '2026-02-19T16:20:00Z',
        lastLoginAt: '2026-06-01T12:00:00Z',
        lastActiveAt: '2026-06-01T12:00:00Z',
      },
      {
        id: 'lid-5',
        ssoSubject: 'oud-lid',
        email: 'oud@voorbeeld.nl',
        name: 'Karel Oud',
        platformRole: 'member',
        status: 'deactivated',
        createdAt: '2026-01-05T08:00:00Z',
        lastLoginAt: '2026-04-11T09:45:00Z',
        lastActiveAt: '2026-04-11T09:45:00Z',
      },
      // Four accounts without a role anywhere, so typing a few letters in the
      // add field actually turns up someone to pick. Three of them answer to
      // "ver", next to the Ada Vermeer above who is already a group member:
      // that is what the already-member marking is there for.
      {
        id: 'lid-6',
        ssoSubject: 'sanne-vermeulen',
        email: 'sanne@voorbeeld.nl',
        name: 'Sanne Vermeulen',
        platformRole: 'member',
        status: 'active',
        createdAt: '2026-04-02T10:15:00Z',
        lastLoginAt: '2026-09-10T11:20:00Z',
        lastActiveAt: '2026-09-10T11:20:00Z',
      },
      {
        id: 'lid-7',
        ssoSubject: 'jamal-verhoeven',
        email: 'jamal@voorbeeld.nl',
        name: 'Jamal Verhoeven',
        platformRole: 'member',
        status: 'active',
        createdAt: '2026-05-14T13:40:00Z',
        lastLoginAt: '2026-08-28T15:05:00Z',
        lastActiveAt: '2026-08-28T15:05:00Z',
      },
      {
        id: 'lid-8',
        ssoSubject: 'iris-bakker',
        email: 'iris@voorbeeld.nl',
        name: 'Iris Bakker',
        platformRole: 'member',
        status: 'active',
        createdAt: '2026-06-21T09:30:00Z',
        lastLoginAt: '2026-09-01T07:55:00Z',
        lastActiveAt: '2026-09-01T07:55:00Z',
      },
      {
        id: 'lid-9',
        ssoSubject: 'tom-de-jong',
        email: 'tom@voorbeeld.nl',
        name: 'Tom de Jong',
        platformRole: 'member',
        status: 'active',
        createdAt: '2026-07-08T16:00:00Z',
        lastLoginAt: '2026-07-30T10:10:00Z',
        lastActiveAt: '2026-07-30T10:10:00Z',
      },
    ],
    groups: [
      {
        slug: 'team-aurora',
        name: 'Team Aurora',
        defaultAccess: { base: 'public', keys: false, invitees: false },
        previousSlugs: [],
      },
    ],
    groupMembers: [
      {
        groupSlug: 'team-aurora',
        memberId: 'lid-1',
        identifier: 'dev-beheerder',
        name: 'Bea Heerder',
        email: 'beheerder@voorbeeld.nl',
        role: 'admin',
      },
      // The three roles side by side, so a members list in dev shows what the
      // column is for.
      {
        groupSlug: 'team-aurora',
        memberId: 'lid-3',
        identifier: 'ada@voorbeeld.nl',
        name: 'Ada Vermeer',
        email: 'ada@voorbeeld.nl',
        role: 'editor',
      },
      {
        groupSlug: 'team-aurora',
        memberId: 'lid-4',
        identifier: 'zoe@voorbeeld.nl',
        name: 'Zoë de Wit',
        email: 'zoe@voorbeeld.nl',
        role: 'reader',
      },
    ],
    siteRoles: [
      // The two cases the site members list exists for: someone who reaches
      // this one site without being in the group, and a group member whose
      // site role widens what the group gives them.
      {
        groupSlug: 'team-aurora',
        siteSlug: 'website',
        identifier: 'weg@voorbeeld.nl',
        role: 'editor',
      },
      {
        groupSlug: 'team-aurora',
        siteSlug: 'website',
        identifier: 'zoe@voorbeeld.nl',
        role: 'admin',
      },
    ],
    sites: [
      {
        id: MOCK_SITE_ID,
        groupSlug: 'team-aurora',
        slug: 'website',
        title: 'Team Aurora website',
        access: { base: 'public', keys: false, invitees: false },
        externalSources: true,
        sandbox: true,
        liveVersionsKept: null,
        liveVersionId: 'versie-1',
        createdBy: 'dev-beheerder',
        hasLiveVersion: true,
        lastPublishedAt: lastPublishedAt,
        previewCount: 1,
        previousSlugs: [],
        feedbackEnabled: true,
        feedbackIdentity: 'name',
        feedbackLive: false,
        openFeedbackCount: 2,
      },
    ],
    versions: [
      {
        id: 'versie-1',
        siteSlug: 'website',
        groupSlug: 'team-aurora',
        target: 'live',
        storageRef: 'team-aurora/website/versie-1',
        origin: 'action',
        createdByMember: null,
        createdByName: null,
        createdByRepository: 'github.com/team-aurora/website',
        createdAt: lastPublishedAt,
        isLive: true,
      },
      {
        id: 'versie-0',
        siteSlug: 'website',
        groupSlug: 'team-aurora',
        target: 'live',
        storageRef: 'team-aurora/website/versie-0',
        origin: 'upload',
        createdByMember: 'dev-beheerder',
        createdByName: 'Bea Heerder',
        createdByRepository: null,
        createdAt: firstDeploy,
        isLive: false,
      },
      {
        id: 'versie-preview-42',
        siteSlug: 'website',
        groupSlug: 'team-aurora',
        target: 'preview',
        storageRef: 'team-aurora/website/_preview/pr-42',
        origin: 'action',
        createdByMember: null,
        createdByName: null,
        createdByRepository: 'github.com/team-aurora/website',
        createdAt: lastPublishedAt,
        isLive: false,
      },
    ],
    previews: [
      {
        siteSlug: 'website',
        groupSlug: 'team-aurora',
        ref: 'pr-42',
        versionId: 'versie-preview-42',
        accessOverride: { base: 'nobody', keys: false, invitees: true },
        lastUpdatedAt: lastPublishedAt,
        expiresAt: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString(),
        url: '/team-aurora/website/_preview/pr-42/',
        // Counted from the feedback on every answer (previewDerived).
        openFeedbackCount: 0,
      },
    ],
    invitees: [
      {
        id: 'genodigde-1',
        siteSlug: 'website',
        groupSlug: 'team-aurora',
        identifier: 'reviewer@voorbeeld.nl',
        addedBy: 'dev-beheerder',
        addedAt: firstDeploy,
      },
    ],
    keys: [
      {
        siteSlug: 'website',
        groupSlug: 'team-aurora',
        label: 'Demo voor stakeholders',
        selector: 'sel-abc123',
        status: 'active',
        createdAt: firstDeploy,
        expiresAt: null,
      },
    ],
    repositories: [
      {
        groupSlug: 'team-aurora',
        siteSlug: 'website',
        siteId: MOCK_SITE_ID,
        // A link from before the site id existed: it still accepts a workflow without it.
        siteIdRequired: false,
        provider: 'github',
        host: 'https://github.com',
        owner: 'team-aurora',
        repo: 'website',
        repositoryId: 123456,
        ownerId: 654321,
        liveBranch: 'main',
        idsConfirmed: true,
        createdBy: 'Bea Heerder',
        createdAt: firstDeploy,
      },
    ],
    // One of every status, author kind and target, so a list in dev and the
    // axe runs meet each of them.
    feedback: [
      {
        id: 'fb-3',
        groupSlug: 'team-aurora',
        siteSlug: 'website',
        kind: 'page',
        status: 'resolved',
        comment: 'Het telefoonnummer ontbreekt op deze pagina.',
        quote: null,
        page: { path: 'contact/', title: 'Contact', fragment: null },
        target: 'preview',
        previewRef: 'pr-42',
        versionId: null,
        author: { kind: 'anonymous', name: null, email: null },
        hasScreenshot: false,
        createdAt: '2026-07-16T11:40:00.000Z',
        statusChangedAt: '2026-07-17T08:00:00.000Z',
        statusChangedBy: 'Bea Heerder',
        anchor: null,
        viewport: { width: 390, height: 844, dpr: 3 },
        replies: [
          {
            id: 'reactie-1',
            author: { kind: 'member', name: 'Bea Heerder' },
            body: 'Toegevoegd, dank je.',
            createdAt: '2026-07-17T08:00:00.000Z',
          },
        ],
      },
      {
        id: 'fb-2',
        groupSlug: 'team-aurora',
        siteSlug: 'website',
        kind: 'point',
        status: 'seen',
        comment: 'De knop onderaan valt over de tekst heen op mijn telefoon.',
        quote: null,
        page: { path: '', title: 'Team Aurora', fragment: null },
        target: 'live',
        previewRef: null,
        versionId: 'versie-1',
        author: { kind: 'account', name: 'Ada Vermeer', email: 'ada@voorbeeld.nl' },
        hasScreenshot: false,
        createdAt: '2026-07-17T15:02:00.000Z',
        statusChangedAt: '2026-07-18T07:30:00.000Z',
        statusChangedBy: 'Bea Heerder',
        anchor: {
          selectors: [{ type: 'CssSelector', value: 'main > footer > a' }],
          point: { x: 0.5, y: 0.5, pageX: 180, pageY: 1400 },
          area: null,
        },
        viewport: { width: 390, height: 844, dpr: 3 },
        replies: [
          {
            id: 'reactie-2',
            author: { kind: 'member', name: 'Bea Heerder' },
            body: 'Welk toestel gebruik je?',
            createdAt: '2026-07-18T07:30:00.000Z',
          },
          {
            id: 'reactie-3',
            author: { kind: 'giver', name: null },
            body: 'Een iPhone 13 mini.',
            createdAt: '2026-07-18T08:10:00.000Z',
          },
        ],
      },
      {
        id: 'fb-1',
        groupSlug: 'team-aurora',
        siteSlug: 'website',
        kind: 'text',
        status: 'new',
        comment: 'Klopt dit bedrag?\nIn de begroting staat 2,6 miljoen.',
        quote: '2,4 miljoen',
        page: { path: 'docs/', title: 'Documentatie', fragment: null },
        target: 'preview',
        previewRef: 'pr-42',
        versionId: 'versie-preview-42',
        author: { kind: 'name', name: 'Jan', email: null },
        hasScreenshot: true,
        createdAt: '2026-07-18T09:15:00.000Z',
        statusChangedAt: null,
        statusChangedBy: null,
        anchor: {
          selectors: [
            { type: 'TextQuoteSelector', exact: '2,4 miljoen', prefix: 'begroting van ', suffix: ' euro voor' },
          ],
          point: null,
          area: null,
        },
        viewport: { width: 1280, height: 800, dpr: 2 },
        replies: [],
      },
    ],
    deviceAuthorizations: [
      {
        userCode: 'ABCD-EFGH',
        clientName: 'toon-cli',
        ipTruncated: '203.0.113.0/24',
        sameNetwork: true,
        createdAt: lastPublishedAt,
        expiresAt: new Date(Date.now() + 5 * 60 * 1000).toISOString(),
        status: 'pending',
      },
    ],
    cliSessions: [
      {
        id: 'cli-sessie-1',
        clientName: 'toon-cli',
        createdAt: firstDeploy,
        lastUsedAt: lastPublishedAt,
        expiresAt: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString(),
      },
    ],
    shieldingRefuses: [],
    storage: { usedBytes: 77594624, maxBytes: 524288000 },
    defaultLiveVersionsKept: 5,
    myLanguage: null,
    operator: { name: 'Digi Gilde', email: 'digigilde@rijksoverheid.nl' },
    auditPurgeHold: null,
  };
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function empty(status: number): Response {
  return new Response(null, { status });
}

function problem(status: number, title: string, detail?: string, code?: string): Response {
  return new Response(
    JSON.stringify({ type: 'about:blank', title, status, detail, code }),
    { status, headers: { 'content-type': 'application/problem+json' } },
  );
}

function siteDerived(data: MockData, site: Site): Site {
  const previewCount = data.previews.filter(
    (p) => p.groupSlug === site.groupSlug && p.siteSlug === site.slug,
  ).length;
  const openFeedbackCount = data.feedback.filter(
    (f) => f.groupSlug === site.groupSlug && f.siteSlug === site.slug && f.status !== 'resolved',
  ).length;
  return { ...site, previewCount, openFeedbackCount };
}

/** A preview with the open feedback given on it, as the backend counts it on every answer. */
function previewDerived(data: MockData, preview: Preview): Preview {
  const openFeedbackCount = data.feedback.filter(
    (f) =>
      f.groupSlug === preview.groupSlug &&
      f.siteSlug === preview.siteSlug &&
      f.target === 'preview' &&
      f.previewRef === preview.ref &&
      f.status !== 'resolved',
  ).length;
  return { ...preview, openFeedbackCount };
}

/**
 * The version the live site or the preview of an item shows now, as the
 * backend joins it: none for a preview past its expiry.
 */
function currentVersionOf(data: MockData, row: MockFeedback): FeedbackCurrentVersion | null {
  const id =
    row.target === 'live'
      ? data.sites.find((s) => s.groupSlug === row.groupSlug && s.slug === row.siteSlug)?.liveVersionId
      : data.previews.find(
          (p) =>
            p.groupSlug === row.groupSlug &&
            p.siteSlug === row.siteSlug &&
            p.ref === row.previewRef &&
            (!p.expiresAt || Date.parse(p.expiresAt) > Date.now()),
        )?.versionId;
  const version = data.versions.find((v) => v.id === id);
  return version ? { id: version.id, createdAt: version.createdAt } : null;
}

/** The wire shape of one item, with what the backend derives from the site's address. */
function feedbackDetailOf(data: MockData, row: MockFeedback, withEmail: boolean): FeedbackDetail {
  const item = feedbackItemOf(data, row, withEmail);
  return {
    ...item,
    anchor: row.anchor,
    viewport: row.viewport,
    highlightUrl: row.kind === 'page' ? null : `${item.page.url}#toon-feedback=${row.id}`,
    replies: row.replies.map((reply) => ({ ...reply, author: { ...reply.author } })),
  };
}

/** The same item as a row of the list carries it. */
function feedbackItemOf(data: MockData, row: MockFeedback, withEmail: boolean): FeedbackItem {
  const root =
    row.target === 'live'
      ? `/${row.groupSlug}/${row.siteSlug}/`
      : `/${row.groupSlug}/${row.siteSlug}/_preview/${row.previewRef}/`;
  return {
    id: row.id,
    kind: row.kind,
    status: row.status,
    comment: row.comment,
    quote: row.quote,
    page: { ...row.page, url: `${MOCK_CONTENT_BASE}${root}${row.page.path}` },
    target: row.target,
    previewRef: row.previewRef,
    versionId: row.versionId,
    currentVersion: currentVersionOf(data, row),
    // Like the backend: a reader of the site sees who, never their address.
    author: withEmail ? { ...row.author } : { ...row.author, email: null },
    hasScreenshot: row.hasScreenshot,
    replyCount: row.replies.length,
    createdAt: row.createdAt,
    statusChangedAt: row.statusChangedAt,
    statusChangedBy: row.statusChangedBy,
  };
}

/** Which statuses each value of the list's `status` filter takes in. */
const FEEDBACK_STATUS_FILTERS: Record<string, FeedbackStatus[]> = {
  open: ['new', 'seen'],
  new: ['new'],
  seen: ['seen'],
  resolved: ['resolved'],
  all: ['new', 'seen', 'resolved'],
};

/** Narrowest first, as in the backend's Role enum. */
const ROLE_ORDER: Role[] = ['reader', 'editor', 'admin'];

function widestRole(first: Role | null, second: Role | null): Role {
  return ROLE_ORDER.indexOf(first ?? 'reader') >= ROLE_ORDER.indexOf(second ?? 'reader')
    ? (first ?? second)!
    : /* v8 ignore start -- this side only runs when first's index is strictly
      below second's, so second can never be nullish here: the `?? first`
      fallback is unreachable. */
      (second ?? first)!;
  /* v8 ignore stop */
}

/**
 * One group member as the wire shows them, with the roles they hold of their
 * own on sites in THIS group. Roles in another group stay out, as they do in
 * the backend query.
 */
function withSiteRoles(data: MockData, row: MockGroupMember): GroupMember {
  return {
    ...row,
    siteRoles: data.siteRoles
      .filter((r) => r.groupSlug === row.groupSlug && r.identifier === row.identifier)
      .map((r) => ({
        siteSlug: r.siteSlug,
        siteTitle:
          data.sites.find((p) => p.groupSlug === r.groupSlug && p.slug === r.siteSlug)?.title ??
          r.siteSlug,
        role: r.role,
      }))
      .sort((a, b) => a.siteSlug.localeCompare(b.siteSlug)),
  };
}

/** What `GET /groups/{group}` answers for a group that exists. */
export function groupDetailOf(data: MockData, groupRow: Group): GroupDetail {
  return {
    group: groupRow,
    sites: data.sites
      .filter((p) => p.groupSlug === groupRow.slug)
      .map((p) => siteDerived(data, p)),
    members: groupMemberRows(data, groupRow.slug),
  };
}

/** What `GET /sites/{group}/{site}` answers for a site that exists. */
export function siteDetailOf(data: MockData, siteRow: Site): SiteDetail {
  const { slug, name, previousSlugs } = data.groups.find((g) => g.slug === siteRow.groupSlug)!;
  return { group: { slug, name, previousSlugs }, site: siteDerived(data, siteRow) };
}

function groupMemberRows(data: MockData, groupSlug: string): GroupMember[] {
  return data.groupMembers
    .filter((l) => l.groupSlug === groupSlug)
    .map((row) => withSiteRoles(data, row));
}

/**
 * Everyone who can reach one site, like the backend builds it: the group
 * members plus whoever has a role on this site, widest effective role first
 * and alphabetically by e-mail within a role.
 */
function siteMemberRows(data: MockData, groupSlug: string, siteSlug: string): SiteMember[] {
  const groupRows = data.groupMembers.filter((l) => l.groupSlug === groupSlug);
  const siteRows = data.siteRoles.filter(
    (r) => r.groupSlug === groupSlug && r.siteSlug === siteSlug,
  );
  const identifiers = [
    ...new Set([...groupRows.map((l) => l.identifier), ...siteRows.map((r) => r.identifier)]),
  ];
  return identifiers
    .map((identifier) => {
      const groupRow = groupRows.find((l) => l.identifier === identifier);
      const siteRow = siteRows.find((r) => r.identifier === identifier);
      const account = data.members.find(
        (l) => l.email === identifier || l.ssoSubject === identifier,
      );
      const groupRole = groupRow?.role ?? null;
      const siteRole = siteRow?.role ?? null;
      return {
        groupSlug,
        siteSlug,
        memberId: groupRow?.memberId ?? account?.id ?? '',
        identifier,
        name: groupRow?.name ?? account?.name ?? identifier,
        email: groupRow?.email ?? account?.email ?? identifier,
        groupRole,
        siteRole,
        effectiveRole: widestRole(groupRole, siteRole),
      };
    })
    .sort(
      (a, b) =>
        ROLE_ORDER.indexOf(b.effectiveRole) - ROLE_ORDER.indexOf(a.effectiveRole) ||
        a.email.localeCompare(b.email),
    );
}

/**
 * Roles the given member holds, in the same shape as the backend's `/me`
 * (only sites with a site role of their own go into `siteRoles`; elsewhere
 * the group role in `groupRoles` stands on its own).
 */
function myRoles(data: MockData, member: Member): { groupRoles: MyGroupRole[]; siteRoles: MySiteRole[] } {
  const groupRows = data.groupMembers.filter(
    (l) => l.identifier === member.email || l.identifier === member.ssoSubject,
  );
  const groupRoles = groupRows.map((row) => ({ groupSlug: row.groupSlug, role: row.role }));
  const siteRows = data.siteRoles.filter(
    (r) => r.identifier === member.email || r.identifier === member.ssoSubject,
  );
  const siteRoles = siteRows.map((row) => {
    const groupRole = groupRows.find((g) => g.groupSlug === row.groupSlug)?.role ?? null;
    return {
      groupSlug: row.groupSlug,
      siteSlug: row.siteSlug,
      role: row.role,
      effectiveRole: widestRole(groupRole, row.role),
    };
  });
  return { groupRoles, siteRoles };
}

/** Fewest characters the search accepts; below it the backend refuses. */
const SEARCH_MIN_LENGTH = 2;
/** A shortlist, not an export of the whole directory. */
const SEARCH_LIMIT = 10;

/**
 * The member search behind both add fields: active accounts whose name or
 * e-mail contains the query, by name and then e-mail, capped. `taken` holds
 * the identifiers and addresses that already have a role of their own here,
 * which marks them in the list instead of leaving them out. `viaGroup` is what
 * the site search adds: the role someone already reaches the site with through
 * the group, per identifier and per address.
 */
function memberSuggestions(
  data: MockData,
  query: string,
  taken: Set<string>,
  viaGroup: Map<string, Role> = new Map(),
): MemberSuggestion[] {
  const needle = query.toLowerCase();
  return data.members
    .filter((l) => l.status === 'active')
    .filter(
      (l) => l.name.toLowerCase().includes(needle) || l.email.toLowerCase().includes(needle),
    )
    .sort((a, b) => a.name.localeCompare(b.name) || a.email.localeCompare(b.email))
    .slice(0, SEARCH_LIMIT)
    .map((l) => ({
      identifier: l.email,
      name: l.name,
      email: l.email,
      alreadyMember: taken.has(l.email) || taken.has(l.ssoSubject),
      groupRole: viaGroup.get(l.email) ?? viaGroup.get(l.ssoSubject) ?? null,
    }));
}

function searchTooShort(): Response {
  return problem(
    422,
    'Zoekterm te kort',
    'Typ minstens twee tekens om op te zoeken.',
    'SEARCH_TOO_SHORT',
  );
}

let sequenceNumber = 0;
function nextSequenceNumber(): number {
  sequenceNumber += 1;
  return sequenceNumber;
}
function nextId(prefix: string): string {
  return `${prefix}-${nextSequenceNumber()}`;
}

let siteSequenceNumber = 0;
/** A UUID in the shape of a version 4 one that counts up, so ids are unique and the same in every run. */
function nextSiteId(): string {
  siteSequenceNumber += 1;
  return `00000000-0000-4000-8000-${String(siteSequenceNumber).padStart(12, '0')}`;
}

export interface MockBackend {
  fetch: typeof fetch;
  data: MockData;
}

/**
 * Builds an isolated mock backend. `seed` optionally supplies a starting
 * point of your own; it defaults to `defaultData()` (representative demo
 * content).
 */
export function makeMockBackend(seed: MockData = defaultData()): MockBackend {
  const data = seed;

  async function mockFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
    const url = new URL(
      typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url,
      'https://toon.test',
    );
    const method = (init.method ?? 'GET').toUpperCase();
    const path = url.pathname;
    const segments = path.split('/').filter(Boolean).map(decodeURIComponent);
    // ['-', 'api', 'v1', ...rest]
    const rest = segments.slice(3);

    // An installation that sends no email and allows no webhooks: the
    // notification controls draw nothing. Tests of those controls put
    // `makeNotificationsMock` in front of this backend.
    if (/\/feedback-email$/.test(path)) {
      return json(200, { available: false, enabled: null, effective: false, source: 'default' });
    }
    if (/\/feedback-webhook$/.test(path)) {
      return json(200, {
        available: false,
        configured: false,
        host: null,
        language: null,
        setAt: null,
        groupHost: null,
        groupLanguage: null,
      });
    }

    const readJson = (): Record<string, unknown> =>
      init.body ? (JSON.parse(init.body as string) as Record<string, unknown>) : {};

    /** Base plus extras, with the backend's defaults for a field left out. */
    const readAccess = (): Access => {
      const body = readJson();
      return {
        base: (body.base ?? 'public') as AccessBase,
        keys: Boolean(body.keys),
        invitees: Boolean(body.invitees),
      };
    };

    const findSite = (groupSlug: string, siteSlug: string): Site | undefined =>
      data.sites.find((p) => p.groupSlug === groupSlug && p.slug === siteSlug);

    const findGroup = (slug: string): Group | undefined =>
      data.groups.find((g) => g.slug === slug);

    // Only the name and title routes check who is asking. Like the backend
    // they answer in this order: no session (401), no such group or site
    // (404), a site nobody gave you a role on (404, the same as for a site
    // that is not there; a platform admin is spared that), too narrow a role
    // (403, a platform admin has no way round it).
    const loggedInMember = (): Member | undefined =>
      data.members.find((l) => l.id === data.loggedInMemberId);

    const notLoggedIn = (): Response =>
      problem(401, 'Niet ingelogd', 'Er is geen actieve sessie.', 'NO_SESSION');

    const insufficientRole = (): Response =>
      problem(403, 'Geen toegang', 'Hiervoor heb je minimaal de rol beheerder nodig.', 'INSUFFICIENT_ROLE');

    // GET /operator
    if (method === 'GET' && rest.length === 1 && rest[0] === 'operator') {
      return json(200, data.operator);
    }

    // GET /me
    if (method === 'GET' && rest.length === 1 && rest[0] === 'me') {
      const loggedIn = data.members.find((l) => l.id === data.loggedInMemberId);
      if (!loggedIn) {
        return problem(401, 'Niet ingelogd', 'Er is geen actieve sessie.');
      }
      const response: Me = {
        ...loggedIn,
        ...myRoles(data, loggedIn),
        language: data.myLanguage,
      };
      return json(200, response);
    }

    // GET /config
    if (method === 'GET' && rest.length === 1 && rest[0] === 'config') {
      if (!loggedInMember()) return notLoggedIn();
      const response: InstallationConfig = {
        contentBaseUrl: MOCK_CONTENT_BASE,
        ciForgejoHosts: MOCK_CI_FORGEJO_HOSTS,
        ciAudience: MOCK_CI_AUDIENCE,
        slugRedirectDays: SLUG_REDIRECT_DAYS,
      };
      return json(200, response);
    }

    // GET /overview
    if (method === 'GET' && rest.length === 1 && rest[0] === 'overview') {
      const overview: Overview = {
        groups: data.groups.map((g) => ({
          group: g,
          sites: data.sites
            .filter((p) => p.groupSlug === g.slug)
            .map((p) => siteDerived(data, p)),
        })),
      };
      return json(200, overview);
    }

    // POST /groups
    if (method === 'POST' && rest.length === 1 && rest[0] === 'groups') {
      const body = readJson();
      const slug = String(body.slug ?? '');
      const name = String(body.name ?? '');
      if (!SLUG_RE.test(slug) || RESERVED_SLUGS.has(slug)) {
        return problem(422, 'Ongeldige slug', `"${slug}" is geen geldige of toegestane slug.`);
      }
      if (findGroup(slug)) {
        return problem(409, 'Groep bestaat al', `Er bestaat al een groep met slug "${slug}".`);
      }
      const created: Group = {
        slug,
        name,
        defaultAccess: { base: 'site_team', keys: false, invitees: false },
        previousSlugs: [],
      };
      data.groups.push(created);
      // Like the backend: the creator immediately becomes a group member.
      const creator = data.members.find((l) => l.id === data.loggedInMemberId);
      if (creator) {
        data.groupMembers.push({
          groupSlug: slug,
          memberId: creator.id,
          identifier: creator.email,
          name: creator.name,
          email: creator.email,
          // Like the backend: whoever makes the group is its admin.
          role: 'admin',
        });
      }
      return json(201, created);
    }

    // /groups/{group}...
    if (rest[0] === 'groups' && rest.length >= 2) {
      const groupSlug = rest[1]!;
      const groupRow = findGroup(groupSlug);

      // GET /groups/{group}
      if (method === 'GET' && rest.length === 2) {
        if (!groupRow) return problem(404, 'Onbekende groep', `Geen groep met slug "${groupSlug}".`);
        return json(200, groupDetailOf(data, groupRow));
      }

      // DELETE /groups/{group}
      if (method === 'DELETE' && rest.length === 2) {
        if (!groupRow) return problem(404, 'Onbekende groep', `Geen groep met slug "${groupSlug}".`);
        data.groups = data.groups.filter((g) => g.slug !== groupSlug);
        data.groupMembers = data.groupMembers.filter((l) => l.groupSlug !== groupSlug);
        data.sites = data.sites.filter((p) => p.groupSlug !== groupSlug);
        data.versions = data.versions.filter((v) => v.groupSlug !== groupSlug);
        data.previews = data.previews.filter((p) => p.groupSlug !== groupSlug);
        data.invitees = data.invitees.filter((g) => g.groupSlug !== groupSlug);
        data.keys = data.keys.filter((k) => k.groupSlug !== groupSlug);
        data.siteRoles = data.siteRoles.filter((r) => r.groupSlug !== groupSlug);
        data.feedback = data.feedback.filter((f) => f.groupSlug !== groupSlug);
        return empty(204);
      }

      // PUT /groups/{group}/name
      if (method === 'PUT' && rest.length === 3 && rest[2] === 'name') {
        const caller = loggedInMember();
        if (!caller) return notLoggedIn();
        if (!groupRow) {
          return problem(404, 'Onbekende groep', `Geen groep met slug "${groupSlug}".`, 'UNKNOWN_GROUP');
        }
        const groupAdmin = myRoles(data, caller).groupRoles.some(
          (r) => r.groupSlug === groupSlug && r.role === 'admin',
        );
        if (!groupAdmin) return insufficientRole();
        const resolved = resolveText(String(readJson().name ?? ''), 'name');
        if (!resolved.ok) return resolved.response;
        groupRow.name = resolved.text;
        return json(200, groupRow);
      }

      // PUT /groups/{group}/slug
      if (method === 'PUT' && rest.length === 3 && rest[2] === 'slug') {
        const caller = loggedInMember();
        if (!caller) return notLoggedIn();
        if (!groupRow) {
          return problem(404, 'Onbekende groep', `Geen groep met slug "${groupSlug}".`, 'UNKNOWN_GROUP');
        }
        const groupAdmin = myRoles(data, caller).groupRoles.some(
          (r) => r.groupSlug === groupSlug && r.role === 'admin',
        );
        if (!groupAdmin) return insufficientRole();
        const slug = String(readJson().slug ?? '');
        if (!SLUG_RE.test(slug) || RESERVED_SLUGS.has(slug)) return slugInvalid(slug);
        if (slug === groupRow.slug) return json(200, groupRow);
        const refusal = addressRefusal(
          groupRow,
          slug,
          data.groups.filter((g) => g !== groupRow),
          {
            current: `Er bestaat al een groep met slug "${slug}".`,
            recent: `De slug "${slug}" was kort geleden het adres van een andere groep. Kies een andere slug.`,
          },
        );
        if (refusal) return refusal;
        applyAddress(groupRow, slug);
        // The rows that name the group by its slug follow it, as they do in the database.
        for (const row of [
          ...data.sites,
          ...data.groupMembers,
          ...data.siteRoles,
          ...data.versions,
          ...data.previews,
          ...data.invitees,
          ...data.keys,
          ...data.repositories,
          ...data.feedback,
        ]) {
          if (row.groupSlug === groupSlug) row.groupSlug = slug;
        }
        for (const preview of data.previews) {
          if (preview.groupSlug === slug) preview.url = `/${slug}/${preview.url.slice(groupSlug.length + 2)}`;
        }
        return json(200, groupRow);
      }

      // PUT /groups/{group}/default-access
      if (method === 'PUT' && rest.length === 3 && rest[2] === 'default-access') {
        if (!groupRow) return problem(404, 'Onbekende groep', `Geen groep met slug "${groupSlug}".`);
        groupRow.defaultAccess = readAccess();
        return json(200, groupRow);
      }

      // POST /groups/{group}/sites
      if (method === 'POST' && rest.length === 3 && rest[2] === 'sites') {
        if (!groupRow) return problem(404, 'Onbekende groep', `Geen groep met slug "${groupSlug}".`);
        const body = readJson();
        const slug = String(body.slug ?? '');
        const title = String(body.title ?? '');
        if (!SLUG_RE.test(slug)) {
          return problem(422, 'Ongeldige slug', `"${slug}" is geen geldige slug.`);
        }
        if (findSite(groupSlug, slug)) {
          return problem(409, 'Site bestaat al', `Er bestaat al een site met slug "${slug}" in deze groep.`);
        }
        const created: Site = {
          id: nextSiteId(),
          groupSlug,
          slug,
          title,
          access: { ...groupRow.defaultAccess },
          externalSources: true,
          sandbox: true,
          liveVersionsKept: null,
          liveVersionId: null,
          createdBy: 'dev-beheerder',
          hasLiveVersion: false,
          lastPublishedAt: null,
          previewCount: 0,
          previousSlugs: [],
          feedbackEnabled: false,
          feedbackIdentity: 'account',
          feedbackLive: false,
          openFeedbackCount: 0,
        };
        data.sites.push(created);
        return json(201, created);
      }

      // /groups/{group}/members
      if (rest.length === 3 && rest[2] === 'members') {
        if (!groupRow) return problem(404, 'Onbekende groep', `Geen groep met slug "${groupSlug}".`);
        if (method === 'GET') {
          return json(200, groupMemberRows(data, groupSlug));
        }
        if (method === 'POST') {
          const body = readJson();
          const identifier = String(body.identifier ?? '');
          if (!EMAIL_RE.test(identifier)) {
            return problem(422, 'Ongeldige identifier', 'Verwacht een e-mailadres.');
          }
          const member: MockGroupMember = {
            groupSlug,
            memberId: data.members.find((l) => l.email === identifier)?.id ?? identifier,
            identifier,
            name: identifier,
            email: identifier,
            role: (body.role as Role) ?? 'reader',
          };
          data.groupMembers.push(member);
          return json(201, withSiteRoles(data, member));
        }
      }
      // GET /groups/{group}/members/search
      if (method === 'GET' && rest.length === 4 && rest[2] === 'members' && rest[3] === 'search') {
        if (!groupRow) return problem(404, 'Onbekende groep', `Geen groep met slug "${groupSlug}".`);
        const query = (url.searchParams.get('q') ?? '').trim();
        if (query.length < SEARCH_MIN_LENGTH) return searchTooShort();
        const taken = new Set(
          data.groupMembers
            .filter((l) => l.groupSlug === groupSlug)
            .flatMap((l) => [l.identifier, l.email]),
        );
        return json(200, memberSuggestions(data, query, taken));
      }
      if (rest.length === 5 && rest[2] === 'members' && rest[4] === 'role' && method === 'PUT') {
        if (!groupRow) return problem(404, 'Onbekende groep', `Geen groep met slug "${groupSlug}".`);
        const memberId = decodeURIComponent(rest[3]!);
        const member = data.groupMembers.find(
          (l) => l.groupSlug === groupSlug && l.memberId === memberId,
        );
        if (!member) return problem(404, 'Onbekend lid', 'Dit lid zit niet in deze groep.');
        const body = readJson();
        member.role = body.role as Role;
        return json(200, withSiteRoles(data, member));
      }
      if (rest.length === 4 && rest[2] === 'members' && method === 'DELETE') {
        if (!groupRow) return problem(404, 'Onbekende groep', `Geen groep met slug "${groupSlug}".`);
        const memberId = rest[3]!;
        const leaving = data.groupMembers.find(
          (l) => l.groupSlug === groupSlug && l.memberId === memberId,
        );
        if (leaving && url.searchParams.get('siteRoles') === 'remove') {
          // Only sites in this group, like the backend.
          data.siteRoles = data.siteRoles.filter(
            (r) => !(r.groupSlug === groupSlug && r.identifier === leaving.identifier),
          );
        }
        data.groupMembers = data.groupMembers.filter(
          (l) => !(l.groupSlug === groupSlug && l.memberId === memberId),
        );
        return empty(204);
      }
    }

    // PUT /me/language
    if (method === 'PUT' && rest.length === 2 && rest[0] === 'me' && rest[1] === 'language') {
      const body = readJson();
      const value = body.language;
      if (value !== null && value !== 'nl' && value !== 'en') {
        return problem(422, 'Onbekende taal', `"${String(value)}" is geen ondersteunde taal.`);
      }
      data.myLanguage = value as MemberLanguage | null;
      return empty(204);
    }

    // /me/cli-sessions
    if (rest[0] === 'me' && rest[1] === 'cli-sessions') {
      if (method === 'GET' && rest.length === 2) {
        return json(200, data.cliSessions);
      }
      if (method === 'DELETE' && rest.length === 3) {
        const id = rest[2]!;
        const before = data.cliSessions.length;
        data.cliSessions = data.cliSessions.filter((s) => s.id !== id);
        if (data.cliSessions.length === before) {
          return problem(404, 'Onbekende CLI-sessie', `Geen gekoppelde sessie met id "${id}".`, 'CLI_SESSION_UNKNOWN');
        }
        return empty(204);
      }
    }

    // /cli/device-authorizations/{lookup,approve,deny}
    if (rest[0] === 'cli' && rest[1] === 'device-authorizations' && method === 'POST' && rest.length === 3) {
      const action = rest[2]!;
      const body = readJson();
      const userCode = String(body.userCode ?? '')
        .toUpperCase()
        .replace(/[\s-]/g, '');
      const authorization = data.deviceAuthorizations.find(
        (a) => a.userCode.replace(/-/g, '') === userCode && a.status === 'pending',
      );
      if (!authorization || new Date(authorization.expiresAt).getTime() < Date.now()) {
        return problem(
          404,
          'Onbekende code',
          'Deze code is onbekend, verlopen of al gebruikt.',
          'USER_CODE_UNKNOWN',
        );
      }
      if (action === 'lookup') {
        const response: DeviceAuthorization = {
          userCode: authorization.userCode,
          clientName: authorization.clientName,
          ipTruncated: authorization.ipTruncated,
          sameNetwork: authorization.sameNetwork,
          createdAt: authorization.createdAt,
          expiresAt: authorization.expiresAt,
        };
        return json(200, response);
      }
      if (action === 'approve') {
        authorization.status = 'approved';
        data.cliSessions.push({
          id: nextId('cli-sessie'),
          clientName: authorization.clientName,
          createdAt: now(),
          lastUsedAt: null,
          expiresAt: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString(),
        });
        return empty(204);
      }
      if (action === 'deny') {
        authorization.status = 'denied';
        return empty(204);
      }
    }

    // /platform/storage
    if (rest[0] === 'platform' && rest[1] === 'storage' && method === 'GET') {
      const mib = 1024 * 1024;
      const volume: Volume = {
        totalBytes: 1024 * mib,
        usedBytes: 700 * mib,
        freeBytes: 324 * mib,
        reserveBytes: 100 * mib,
        maxDeployBytes: 200 * mib,
      };
      return json(200, volume);
    }

    // /platform/audit/purge-hold
    if (rest[0] === 'platform' && rest[1] === 'audit' && rest[2] === 'purge-hold') {
      const state = (): AuditPurgeHold => ({
        onHold: data.auditPurgeHold !== null,
        hold: data.auditPurgeHold,
      });
      // Like the backend, before anything else: only a platform admin gets in.
      const asking = data.members.find((l) => l.id === data.loggedInMemberId);
      if (asking?.platformRole !== 'admin') {
        return problem(403, 'Verboden', 'Only a platform administrator may do this.', 'NOT_ADMIN');
      }
      if (method === 'GET' && rest.length === 3) return json(200, state());
      const ending = rest.length === 4 && rest[3] === 'end';
      if (method === 'POST' && (rest.length === 3 || ending)) {
        // The backend's normalising and refusals of the reason field, each
        // with its own code and a detail in the language asked for.
        const reason = String(readJson().reason)
          .replace(/\r\n?/g, '\n')
          .replace(/\t/g, ' ')
          .trim();
        const dutch = (new Headers(init.headers).get('accept-language') ?? '').startsWith('nl');
        const refuse = (code: string, nl: string, en: string): Response =>
          problem(422, dutch ? 'Onverwerkbare invoer' : 'Unprocessable input', dutch ? nl : en, code);
        if (reason.length === 0) {
          return refuse(
            'HOLD_REASON_EMPTY',
            'Geef een reden, zoals een zaak- of ticketnummer.',
            'Give a reason, such as a case or ticket number.',
          );
        }
        if (reason.length > 10_000) {
          return refuse(
            'HOLD_REASON_TOO_LONG',
            'De reden is langer dan 10000 tekens. Maak hem korter, of verwijs naar het zaak- of ticketnummer.',
            'The reason is longer than 10000 characters. Shorten it, or refer to the case or ticket number.',
          );
        }
        if (/[\p{Cc}\p{Cf}]/u.test(reason.replace(/\n/g, ' '))) {
          return refuse(
            'HOLD_REASON_INVISIBLE_CHARACTER',
            'De reden bevat een onzichtbaar teken, zoals een spatie zonder breedte. Typ de reden opnieuw of plak hem als platte tekst.',
            'The reason holds an invisible character, such as a zero-width space. Type the reason again or paste it as plain text.',
          );
        }
        if (/[^\s@]+@[^\s@]+\.[^\s@]+/.test(reason)) {
          return refuse(
            'HOLD_REASON_EMAIL',
            'De reden bevat een e-mailadres. Elke platformbeheerder kan de reden lezen in het auditlog. Noem daarom een zaak- of ticketnummer.',
            'The reason holds an e-mail address. Every platform administrator can read the reason in the audit log. Give a case or ticket number instead.',
          );
        }
        if (ending) {
          if (data.auditPurgeHold === null) {
            return problem(409, 'Geen pauze', 'The purge is not paused.', 'PURGE_NOT_ON_HOLD');
          }
          data.auditPurgeHold = null;
          return json(200, state());
        }
        if (data.auditPurgeHold !== null) {
          return problem(409, 'Al gepauzeerd', 'The purge is already paused.', 'PURGE_ALREADY_ON_HOLD');
        }
        const caller = data.members.find((l) => l.id === data.loggedInMemberId)!;
        data.auditPurgeHold = { reason, startedAt: now(), startedByName: caller.name };
        return json(201, state());
      }
    }

    // /platform/members...
    if (rest[0] === 'platform' && rest[1] === 'members') {
      if (method === 'GET' && rest.length === 2) {
        return json(200, data.members);
      }
      if (method === 'POST' && rest.length === 4 && (rest[3] === '_activate' || rest[3] === '_deactivate')) {
        const member = data.members.find((l) => l.id === rest[2]);
        if (!member) return problem(404, 'Onbekend lid', `Geen lid met id "${rest[2]}".`);
        member.status = rest[3] === '_activate' ? 'active' : 'deactivated';
        return json(200, member);
      }
      if (method === 'PUT' && rest.length === 4 && rest[3] === 'platform-role') {
        const member = data.members.find((l) => l.id === rest[2]);
        if (!member) return problem(404, 'Onbekend lid', `Geen lid met id "${rest[2]}".`);
        // The three refusals the real backend makes (yourself, the last active
        // admin, the bootstrap account) are deliberately not mocked: the
        // dev mock has one admin and no session of its own to compare
        // against, so it would refuse everything.
        const roleBody = readJson() as { platformRole: PlatformRole };
        member.platformRole = roleBody.platformRole;
        return json(200, member);
      }
    }

    // /sites/{group}/{site}...
    if (rest[0] === 'sites' && rest.length >= 3) {
      const groupSlug = rest[1]!;
      const siteSlug = rest[2]!;
      const siteRow = findSite(groupSlug, siteSlug);
      const siteNotFound = (): Response =>
        problem(
          404,
          'Onbekende site',
          `Geen site "${siteSlug}" in groep "${groupSlug}".`,
          'UNKNOWN_SITE',
        );

      // GET /sites/{group}/{site}: a role on the site or in its group, or platform admin
      if (method === 'GET' && rest.length === 3) {
        const caller = loggedInMember();
        if (!caller) return notLoggedIn();
        const roles = myRoles(data, caller);
        const hasRole =
          roles.groupRoles.some((r) => r.groupSlug === groupSlug) ||
          roles.siteRoles.some((r) => r.groupSlug === groupSlug && r.siteSlug === siteSlug);
        if (!hasRole && caller.platformRole !== 'admin') return siteNotFound();
        if (!siteRow) return siteNotFound();
        return json(200, siteDetailOf(data, siteRow));
      }

      if (method === 'DELETE' && rest.length === 3) {
        if (!siteRow) return siteNotFound();
        data.sites = data.sites.filter((p) => !(p.groupSlug === groupSlug && p.slug === siteSlug));
        data.versions = data.versions.filter((v) => !(v.groupSlug === groupSlug && v.siteSlug === siteSlug));
        data.previews = data.previews.filter((p) => !(p.groupSlug === groupSlug && p.siteSlug === siteSlug));
        data.invitees = data.invitees.filter(
          (g) => !(g.groupSlug === groupSlug && g.siteSlug === siteSlug),
        );
        data.keys = data.keys.filter(
          (s) => !(s.groupSlug === groupSlug && s.siteSlug === siteSlug),
        );
        data.siteRoles = data.siteRoles.filter(
          (r) => !(r.groupSlug === groupSlug && r.siteSlug === siteSlug),
        );
        data.feedback = data.feedback.filter(
          (f) => !(f.groupSlug === groupSlug && f.siteSlug === siteSlug),
        );
        return empty(204);
      }

      if (method === 'PUT' && rest.length === 4 && rest[3] === 'title') {
        const caller = loggedInMember();
        if (!caller) return notLoggedIn();
        if (!siteRow) return siteNotFound();
        const roles = myRoles(data, caller);
        const groupRole = roles.groupRoles.find((r) => r.groupSlug === groupSlug)?.role;
        const siteRole = roles.siteRoles.find(
          (r) => r.groupSlug === groupSlug && r.siteSlug === siteSlug,
        );
        if (caller.platformRole !== 'admin' && !groupRole && !siteRole) return siteNotFound();
        if (groupRole !== 'admin' && siteRole?.effectiveRole !== 'admin') return insufficientRole();
        const resolved = resolveText(String(readJson().title ?? ''), 'title');
        if (!resolved.ok) return resolved.response;
        siteRow.title = resolved.text;
        return json(200, siteDerived(data, siteRow));
      }

      // PUT /sites/{group}/{site}/slug
      if (method === 'PUT' && rest.length === 4 && rest[3] === 'slug') {
        const caller = loggedInMember();
        if (!caller) return notLoggedIn();
        if (!siteRow) return siteNotFound();
        const roles = myRoles(data, caller);
        const groupRole = roles.groupRoles.find((r) => r.groupSlug === groupSlug)?.role;
        const siteRole = roles.siteRoles.find(
          (r) => r.groupSlug === groupSlug && r.siteSlug === siteSlug,
        );
        if (caller.platformRole !== 'admin' && !groupRole && !siteRole) return siteNotFound();
        if (groupRole !== 'admin' && siteRole?.effectiveRole !== 'admin') return insufficientRole();
        // An admin of this site alone may change its title but not its address.
        if (!groupRole) {
          return problem(
            403,
            'Geen toegang',
            'Het adres van een site wijzigen kan alleen met een rol in de groep van de site.',
            'INSUFFICIENT_ROLE',
          );
        }
        const body = readJson();
        // Taking an address another site gave up ends its redirect: only for a group admin.
        const release = body.release === true;
        if (release && groupRole !== 'admin') return insufficientRole();
        const slug = String(body.slug ?? '');
        if (!SLUG_RE.test(slug)) return slugInvalid(slug);
        if (slug === siteRow.slug) return json(200, siteDerived(data, siteRow));
        const others = data.sites.filter((p) => p.groupSlug === groupSlug && p !== siteRow);
        const refusal = addressRefusal(
          siteRow,
          slug,
          release
            ? others.map((p) => ({ slug: p.slug, previousSlugs: p.previousSlugs.filter((o) => o.slug !== slug) }))
            : others,
          {
            current: `Er bestaat al een site met slug "${slug}" in deze groep.`,
            recent: `De slug "${slug}" was kort geleden het adres van een andere site in deze groep. Kies een andere slug.`,
          },
        );
        if (refusal) return refusal;
        if (release) {
          for (const other of others) other.previousSlugs = other.previousSlugs.filter((o) => o.slug !== slug);
        }
        applyAddress(siteRow, slug);
        // The rows that name the site by its slug follow it.
        for (const row of [
          ...data.siteRoles,
          ...data.versions,
          ...data.previews,
          ...data.invitees,
          ...data.keys,
          ...data.repositories,
          ...data.feedback,
        ]) {
          if (row.groupSlug === groupSlug && row.siteSlug === siteSlug) row.siteSlug = slug;
        }
        for (const preview of data.previews) {
          if (preview.groupSlug === groupSlug && preview.siteSlug === slug) {
            preview.url = `/${groupSlug}/${slug}/${preview.url.slice(groupSlug.length + siteSlug.length + 3)}`;
          }
        }
        return json(200, siteDerived(data, siteRow));
      }

      if (method === 'PUT' && rest.length === 4 && rest[3] === 'external-sources') {
        if (!siteRow) return siteNotFound();
        const body = readJson();
        siteRow.externalSources = Boolean(body.externalSources);
        return json(200, siteDerived(data, siteRow));
      }

      if (method === 'PUT' && rest.length === 4 && rest[3] === 'sandbox') {
        if (!siteRow) return siteNotFound();
        const body = readJson();
        siteRow.sandbox = Boolean(body.sandbox);
        return json(200, siteDerived(data, siteRow));
      }

      if (method === 'PUT' && rest.length === 4 && rest[3] === 'live-versions-kept') {
        if (!siteRow) return siteNotFound();
        const kept = (readJson() as { liveVersionsKept: number | null }).liveVersionsKept;
        if (kept !== null && (!Number.isInteger(kept) || kept < 0)) {
          return problem(
            422,
            'Ongeldig aantal',
            'Het aantal bewaarde vorige versies moet een geheel getal van 0 of meer zijn.',
            'LIVE_VERSIONS_KEPT_INVALID',
          );
        }
        // Stands in for the integer column of the real database.
        if (kept !== null && kept > 2147483647) {
          return problem(
            422,
            'Te groot aantal',
            'Dit getal is te groot om op te slaan. Kies een kleiner aantal.',
            'LIVE_VERSIONS_KEPT_TOO_LARGE',
          );
        }
        siteRow.liveVersionsKept = kept;
        return json(200, siteDerived(data, siteRow));
      }

      if (method === 'PUT' && rest.length === 4 && rest[3] === 'access') {
        if (!siteRow) return siteNotFound();
        siteRow.access = readAccess();
        return json(200, siteDerived(data, siteRow));
      }

      // /sites/{group}/{site}/members
      if (rest.length === 4 && rest[3] === 'members') {
        if (!siteRow) return siteNotFound();
        if (method === 'GET') {
          return json(200, siteMemberRows(data, groupSlug, siteSlug));
        }
        if (method === 'POST') {
          const body = readJson();
          const identifier = String(body.identifier ?? '');
          if (!EMAIL_RE.test(identifier)) {
            return problem(422, 'Ongeldige identifier', 'Verwacht een e-mailadres.');
          }
          // Like the backend: a site role hangs on an existing account, so
          // someone has to have logged in on the admin once themselves.
          if (!data.members.some((l) => l.email === identifier)) {
            return problem(
              404,
              'Onbekend lid',
              'Onbekend lid. Diegene moet eerst zelf inloggen op het beheer.',
            );
          }
          if (
            data.siteRoles.some(
              (r) =>
                r.groupSlug === groupSlug && r.siteSlug === siteSlug && r.identifier === identifier,
            )
          ) {
            return problem(409, 'Al lid van deze site', 'Dit lid heeft al een rol op deze site.');
          }
          data.siteRoles.push({
            groupSlug,
            siteSlug,
            identifier,
            role: (body.role as Role) ?? 'reader',
          });
          const added = siteMemberRows(data, groupSlug, siteSlug).find(
            (l) => l.identifier === identifier,
          );
          return json(201, added);
        }
      }
      // GET /sites/{group}/{site}/members/search
      if (method === 'GET' && rest.length === 5 && rest[3] === 'members' && rest[4] === 'search') {
        if (!siteRow) return siteNotFound();
        const query = (url.searchParams.get('q') ?? '').trim();
        if (query.length < SEARCH_MIN_LENGTH) return searchTooShort();
        const rows = siteMemberRows(data, groupSlug, siteSlug);
        const taken = new Set(
          rows.filter((l) => l.siteRole !== null).flatMap((l) => [l.identifier, l.email]),
        );
        const viaGroup = new Map<string, Role>(
          rows.flatMap((l) =>
            l.groupRole === null
              ? []
              : ([
                  [l.identifier, l.groupRole],
                  [l.email, l.groupRole],
                ] as [string, Role][]),
          ),
        );
        return json(200, memberSuggestions(data, query, taken, viaGroup));
      }
      if (rest.length === 6 && rest[3] === 'members' && rest[5] === 'role' && method === 'PUT') {
        if (!siteRow) return siteNotFound();
        const memberId = rest[4]!;
        const identifier = siteMemberRows(data, groupSlug, siteSlug).find(
          (l) => l.memberId === memberId,
        )?.identifier;
        const row = data.siteRoles.find(
          (r) =>
            r.groupSlug === groupSlug && r.siteSlug === siteSlug && r.identifier === identifier,
        );
        if (!row) {
          return problem(404, 'Geen siterol', 'Dit lid heeft geen rol op deze site.');
        }
        row.role = readJson().role as Role;
        const changed = siteMemberRows(data, groupSlug, siteSlug).find(
          (l) => l.memberId === memberId,
        );
        return json(200, changed);
      }
      if (rest.length === 5 && rest[3] === 'members' && method === 'DELETE') {
        if (!siteRow) return siteNotFound();
        const memberId = rest[4]!;
        const identifier = siteMemberRows(data, groupSlug, siteSlug).find(
          (l) => l.memberId === memberId,
        )?.identifier;
        const before = data.siteRoles.length;
        data.siteRoles = data.siteRoles.filter(
          (r) =>
            !(r.groupSlug === groupSlug && r.siteSlug === siteSlug && r.identifier === identifier),
        );
        if (data.siteRoles.length === before) {
          return problem(404, 'Geen siterol', 'Dit lid heeft geen rol op deze site.');
        }
        return empty(204);
      }

      // invitees
      if (rest.length === 4 && rest[3] === 'invitees') {
        if (!siteRow) return siteNotFound();
        if (method === 'GET') {
          return json(200, data.invitees.filter((g) => g.groupSlug === groupSlug && g.siteSlug === siteSlug));
        }
        if (method === 'POST') {
          const body = readJson();
          const identifier = String(body.identifier ?? '').toLowerCase();
          if (!EMAIL_RE.test(identifier)) {
            return problem(422, 'Ongeldige identifier', 'Verwacht een e-mailadres.');
          }
          if (data.invitees.some((g) => g.groupSlug === groupSlug && g.siteSlug === siteSlug && g.identifier === identifier)) {
            return problem(409, 'Al genodigd', `"${identifier}" staat al op de genodigdenlijst.`);
          }
          const invitee: Invitee = {
            id: `genodigde-${data.invitees.length + 1}`,
            siteSlug,
            groupSlug,
            identifier,
            addedBy: 'dev-beheerder',
            addedAt: now(),
          };
          data.invitees.push(invitee);
          return json(201, invitee);
        }
      }
      if (rest.length === 5 && rest[3] === 'invitees' && method === 'DELETE') {
        if (!siteRow) return siteNotFound();
        const inviteeId = rest[4]!;
        data.invitees = data.invitees.filter(
          (g) => !(g.groupSlug === groupSlug && g.siteSlug === siteSlug && g.id === inviteeId),
        );
        return empty(204);
      }

      // secret-link keys
      if (rest.length === 4 && rest[3] === 'keys') {
        if (!siteRow) return siteNotFound();
        if (method === 'GET') {
          return json(200, data.keys.filter((s) => s.groupSlug === groupSlug && s.siteSlug === siteSlug));
        }
        if (method === 'POST') {
          const body = readJson();
          const rawLabel = typeof body.label === 'string' ? body.label.trim() : '';
          const label = rawLabel || defaultKeyLabel();
          const expiry = resolveExpiry((body.expiresAt as string | null) ?? null);
          if (!expiry.ok) return expiry.response;
          const selector = nextId('sel');
          const key: Key = {
            siteSlug,
            groupSlug,
            label,
            selector,
            status: 'active',
            createdAt: now(),
            expiresAt: expiry.expiresAt,
          };
          data.keys.push(key);
          const response: KeyCreated = { key, value: `${selector}.${nextId('ver')}` };
          return json(201, response);
        }
      }
      if (rest.length === 5 && rest[3] === 'keys' && method === 'DELETE') {
        if (!siteRow) return siteNotFound();
        const selector = rest[4]!;
        const key = data.keys.find(
          (s) => s.groupSlug === groupSlug && s.siteSlug === siteSlug && s.selector === selector,
        );
        if (!key) return problem(404, 'Onbekende sleutel', `Geen sleutel met selector "${selector}".`);
        key.status = 'revoked';
        return empty(204);
      }

      // site repository (trusted CI publishing)
      if (rest.length === 4 && rest[3] === 'repository') {
        if (!siteRow) return siteNotFound();
        const existing = data.repositories.find(
          (r) => r.groupSlug === groupSlug && r.siteSlug === siteSlug,
        );
        if (method === 'GET') {
          if (!existing) {
            return problem(
              404,
              'Geen gekoppelde repository',
              'Er is nog geen repository aan deze site gekoppeld.',
              'REPOSITORY_NOT_SET',
            );
          }
          return json(200, existing);
        }
        if (method === 'PUT') {
          const body = readJson();
          const provider = body.provider as RepositoryProvider;
          const owner = String(body.owner ?? '');
          const repo = String(body.repo ?? '');
          const host = provider === 'forgejo' ? String(body.host ?? '') : 'https://github.com';
          if (!owner || !repo) {
            return problem(422, 'Ongeldig repository', 'Vul zowel eigenaar als repository in.', 'REPOSITORY_INVALID');
          }
          if (provider === 'forgejo' && !MOCK_CI_FORGEJO_HOSTS.some((allowed) => allowed === host)) {
            return problem(422, 'Host niet toegestaan', `"${host}" is geen toegestane Forgejo-host.`, 'HOST_NOT_ALLOWED');
          }
          const positive = (value: unknown): value is number => Number.isInteger(value) && (value as number) > 0;
          const entered = body.repositoryId !== undefined || body.ownerId !== undefined;
          if (entered && !(positive(body.repositoryId) && positive(body.ownerId))) {
            return problem(
              422,
              'Ongeldige ids',
              'Vul het repository-id en het eigenaar-id allebei in, als positief geheel getal.',
              'REPOSITORY_IDS_INVALID',
            );
          }
          // In the mock a repository whose name starts with "prive" is
          // private: the anonymous lookup does not find it.
          if (!entered && repo.toLowerCase().startsWith('prive')) {
            return problem(
              422,
              'Repository niet gevonden',
              `Repository ${owner}/${repo} niet gevonden, of niet openbaar. Is ze privé, vul dan het repository-id en het eigenaar-id zelf in.`,
              'REPOSITORY_NOT_FOUND',
            );
          }
          const liveBranch = (body.liveBranch as string | null) ?? null;
          const repositoryId = entered ? (body.repositoryId as number) : (existing?.repositoryId ?? nextSequenceNumber());
          // Like the backend: only the same repository keeps the choice; any other link starts out requiring the site id.
          const sameRepository =
            existing !== undefined &&
            existing.provider === provider &&
            existing.host === host &&
            existing.repositoryId === repositoryId;
          const linked: SiteRepository = {
            groupSlug,
            siteSlug,
            siteId: siteRow.id,
            siteIdRequired: sameRepository ? existing.siteIdRequired : true,
            provider,
            host,
            owner,
            repo,
            repositoryId,
            ownerId: entered ? (body.ownerId as number) : (existing?.ownerId ?? nextSequenceNumber()),
            liveBranch,
            // The lookup does not find a private repository, so its ids stay as entered.
            idsConfirmed: !repo.toLowerCase().startsWith('prive'),
            createdBy: 'Bea Heerder',
            createdAt: existing?.createdAt ?? now(),
          };
          data.repositories = [
            ...data.repositories.filter((r) => !(r.groupSlug === groupSlug && r.siteSlug === siteSlug)),
            linked,
          ];
          return json(200, linked);
        }
        if (method === 'DELETE') {
          if (!existing) {
            return problem(
              404,
              'Geen gekoppelde repository',
              'Er is nog geen repository aan deze site gekoppeld.',
              'REPOSITORY_NOT_SET',
            );
          }
          data.repositories = data.repositories.filter(
            (r) => !(r.groupSlug === groupSlug && r.siteSlug === siteSlug),
          );
          return empty(204);
        }
      }

      // PUT /sites/{group}/{site}/repository/site-id-required
      if (rest.length === 5 && rest[3] === 'repository' && rest[4] === 'site-id-required' && method === 'PUT') {
        if (!siteRow) return siteNotFound();
        const linkedRepository = data.repositories.find(
          (r) => r.groupSlug === groupSlug && r.siteSlug === siteSlug,
        );
        if (!linkedRepository) {
          return problem(
            404,
            'Geen gekoppelde repository',
            'Er is nog geen repository aan deze site gekoppeld.',
            'REPOSITORY_NOT_SET',
          );
        }
        const wanted = readJson().siteIdRequired === true;
        if (!wanted && linkedRepository.siteIdRequired) {
          return problem(
            422,
            'Site-ID blijft verplicht',
            'Zodra het site-ID verplicht is, blijft het verplicht.',
            'SITE_ID_REQUIRED_PERMANENT',
          );
        }
        if (wanted) linkedRepository.siteIdRequired = true;
        return json(200, linkedRepository);
      }

      // feedback, and the settings that decide who may give it. Like the
      // backend, these check who asks: no session (401), no such site (404),
      // no role on it (404, a platform admin is spared that), too narrow a
      // role (403).
      if (rest[3] === 'feedback' || (rest[3] === 'feedback-settings' && rest.length === 4)) {
        const caller = loggedInMember();
        if (!caller) return notLoggedIn();
        if (!siteRow) return siteNotFound();
        const roles = myRoles(data, caller);
        const role =
          roles.siteRoles.find((r) => r.groupSlug === groupSlug && r.siteSlug === siteSlug)?.effectiveRole ??
          roles.groupRoles.find((r) => r.groupSlug === groupSlug)?.role ??
          null;
        if (role === null && caller.platformRole !== 'admin') return siteNotFound();
        const atLeast = (wanted: Role): boolean =>
          role !== null && ROLE_ORDER.indexOf(role) >= ROLE_ORDER.indexOf(wanted);
        if (!atLeast('reader')) return insufficientRole();
        const withEmail = atLeast('editor');
        const ofSite = data.feedback.filter((f) => f.groupSlug === groupSlug && f.siteSlug === siteSlug);
        const row = ofSite.find((f) => f.id === rest[4]);
        const feedbackNotFound = (): Response =>
          problem(404, 'Niet gevonden', 'Onbekende feedback.', 'FEEDBACK_NOT_FOUND');

        // PUT /sites/{group}/{site}/feedback-settings
        if (rest[3] === 'feedback-settings' && method === 'PUT') {
          if (!atLeast('admin')) return insufficientRole();
          const body = readJson();
          siteRow.feedbackEnabled = Boolean(body.enabled);
          siteRow.feedbackIdentity = body.identity as FeedbackIdentity;
          siteRow.feedbackLive = Boolean(body.live);
          return json(200, siteDerived(data, siteRow));
        }

        // GET /sites/{group}/{site}/feedback
        if (rest[3] === 'feedback' && rest.length === 4 && method === 'GET') {
          const statuses = FEEDBACK_STATUS_FILTERS[url.searchParams.get('status') ?? 'open']!;
          const target = url.searchParams.get('target') ?? 'all';
          const ref = url.searchParams.get('ref');
          const limit = Number(url.searchParams.get('limit') ?? '50');
          const matching = ofSite
            .filter((f) => statuses.includes(f.status))
            .filter((f) => target === 'all' || f.target === target)
            .filter((f) => ref === null || f.previewRef === ref)
            .sort((a, b) => b.createdAt.localeCompare(a.createdAt) || b.id.localeCompare(a.id));
          // The mock's cursor is the id of the last item handed out: opaque all the same.
          const cursor = url.searchParams.get('cursor');
          const start = cursor === null ? 0 : matching.findIndex((f) => f.id === cursor) + 1;
          const slice = matching.slice(start, start + limit);
          const page: FeedbackPage = {
            items: slice.map((f) => feedbackItemOf(data, f, withEmail)),
            nextCursor: start + limit < matching.length ? slice[slice.length - 1]!.id : null,
            counts: {
              new: ofSite.filter((f) => f.status === 'new').length,
              seen: ofSite.filter((f) => f.status === 'seen').length,
              resolved: ofSite.filter((f) => f.status === 'resolved').length,
            },
          };
          return json(200, page);
        }

        // GET /sites/{group}/{site}/feedback/{id}
        if (rest.length === 5 && method === 'GET') {
          if (!row) return feedbackNotFound();
          return json(200, feedbackDetailOf(data, row, withEmail));
        }

        // DELETE /sites/{group}/{site}/feedback/{id}
        if (rest.length === 5 && method === 'DELETE') {
          if (!atLeast('admin')) return insufficientRole();
          if (!row) return feedbackNotFound();
          data.feedback = data.feedback.filter((f) => f !== row);
          return empty(204);
        }

        // PUT /sites/{group}/{site}/feedback/{id}/status
        if (rest.length === 6 && rest[5] === 'status' && method === 'PUT') {
          if (!atLeast('editor')) return insufficientRole();
          if (!row) return feedbackNotFound();
          const status = readJson().status as FeedbackStatus;
          // The same status again changes nothing, as in the backend.
          if (status !== row.status) {
            row.status = status;
            row.statusChangedAt = now();
            row.statusChangedBy = caller.name;
          }
          return json(200, feedbackDetailOf(data, row, withEmail));
        }

        // POST /sites/{group}/{site}/feedback/{id}/replies
        if (rest.length === 6 && rest[5] === 'replies' && method === 'POST') {
          if (!atLeast('editor')) return insufficientRole();
          if (!row) return feedbackNotFound();
          const body = String(readJson().body).trim();
          const reply: FeedbackReply = {
            id: nextId('reactie'),
            author: { kind: 'member', name: caller.name },
            body,
            createdAt: now(),
          };
          row.replies.push(reply);
          return json(201, reply);
        }
      }

      // shielding
      if (rest.length === 4 && rest[3] === 'shielding' && method === 'GET') {
        if (!siteRow) return siteNotFound();
        const applies =
          siteRow.hasLiveVersion && siteRow.sandbox && siteRow.access.base !== 'public';
        return json(200, { refused: applies ? data.shieldingRefuses : [] });
      }

      // storage
      if (rest.length === 4 && rest[3] === 'storage' && method === 'GET') {
        if (!siteRow) return siteNotFound();
        return json(200, {
          ...data.storage,
          liveVersionsKept: siteRow.liveVersionsKept ?? data.defaultLiveVersionsKept,
          liveVersionsKeptIsDefault: siteRow.liveVersionsKept === null,
          defaultLiveVersionsKept: data.defaultLiveVersionsKept,
        });
      }

      // versions
      if (rest.length === 4 && rest[3] === 'versions' && method === 'GET') {
        if (!siteRow) return siteNotFound();
        return json(200, data.versions.filter((v) => v.groupSlug === groupSlug && v.siteSlug === siteSlug));
      }
      if (rest.length === 6 && rest[3] === 'versions' && rest[5] === '_set-live' && method === 'POST') {
        if (!siteRow) return siteNotFound();
        const versionId = rest[4]!;
        const version = data.versions.find((v) => v.id === versionId && v.groupSlug === groupSlug && v.siteSlug === siteSlug);
        if (!version) return problem(404, 'Onbekende versie', `Geen versie met id "${versionId}".`);
        if (version.target !== 'live') {
          return problem(422, 'Ongeldig doel', 'Alleen versies met doel "live" kunnen live gezet worden.');
        }
        data.versions
          .filter((v) => v.groupSlug === groupSlug && v.siteSlug === siteSlug)
          .forEach((v) => {
            v.isLive = v.id === versionId;
          });
        siteRow.liveVersionId = versionId;
        return json(200, siteDerived(data, siteRow));
      }

      // previews
      if (rest.length === 4 && rest[3] === 'previews' && method === 'GET') {
        if (!siteRow) return siteNotFound();
        return json(
          200,
          data.previews
            .filter((p) => p.groupSlug === groupSlug && p.siteSlug === siteSlug)
            .map((p) => previewDerived(data, p)),
        );
      }
      if (rest.length === 6 && rest[3] === 'previews' && rest[5] === 'access' && method === 'PUT') {
        if (!siteRow) return siteNotFound();
        const ref = rest[4]!;
        const preview = data.previews.find((p) => p.groupSlug === groupSlug && p.siteSlug === siteSlug && p.ref === ref);
        if (!preview) return problem(404, 'Onbekende preview', `Geen preview met ref "${ref}".`);
        const body = readJson();
        const access = body.access as Partial<Access> | null | undefined;
        preview.accessOverride = access
          ? {
              base: (access.base ?? 'public') as AccessBase,
              keys: Boolean(access.keys),
              invitees: Boolean(access.invitees),
            }
          : null;
        preview.lastUpdatedAt = now();
        return json(200, previewDerived(data, preview));
      }
      if (rest.length === 5 && rest[3] === 'previews' && method === 'DELETE') {
        if (!siteRow) return siteNotFound();
        const ref = rest[4]!;
        const preview = data.previews.find((p) => p.groupSlug === groupSlug && p.siteSlug === siteSlug && p.ref === ref);
        // Idempotent: already gone is a 204 too, not a 404.
        if (preview) {
          data.previews = data.previews.filter((p) => p !== preview);
          data.versions = data.versions.filter((v) => v.id !== preview.versionId);
        }
        return empty(204);
      }

      // deploys (upload)
      if (rest.length === 4 && rest[3] === 'deploys' && method === 'POST') {
        if (!siteRow) return siteNotFound();
        const body = init.body;
        if (!(body instanceof FormData)) {
          return problem(422, 'Ongeldig verzoek', 'Verwacht multipart/form-data met een "bestand"-veld.');
        }
        const file = body.get('file');
        if (!file) {
          return problem(422, 'Ongeldig archief', 'Veld "bestand" ontbreekt.');
        }
        const previewRef = body.get('preview');
        const versionId = nextId('versie');
        const target = previewRef ? 'preview' : 'live';
        const version: Version = {
          id: versionId,
          siteSlug,
          groupSlug,
          target,
          storageRef: `${groupSlug}/${siteSlug}/${versionId}`,
          origin: 'upload',
          createdByMember: 'dev-beheerder',
          createdByName: 'Bea Heerder',
          createdByRepository: null,
          createdAt: now(),
          isLive: target === 'live',
        };
        data.versions.push(version);
        if (target === 'live') {
          data.versions
            .filter((v) => v.groupSlug === groupSlug && v.siteSlug === siteSlug && v.target === 'live')
            .forEach((v) => {
              v.isLive = v.id === versionId;
            });
          siteRow.liveVersionId = versionId;
          siteRow.hasLiveVersion = true;
          siteRow.lastPublishedAt = version.createdAt;
        } else {
          const ref = String(previewRef);
          const existing = data.previews.find(
            (p) => p.groupSlug === groupSlug && p.siteSlug === siteSlug && p.ref === ref,
          );
          if (existing) {
            data.versions = data.versions.filter((v) => v.id !== existing.versionId);
            existing.versionId = versionId;
            existing.lastUpdatedAt = version.createdAt;
          } else {
            data.previews.push({
              siteSlug,
              groupSlug,
              ref,
              versionId,
              accessOverride: null,
              lastUpdatedAt: version.createdAt,
              expiresAt: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString(),
              url: `/${groupSlug}/${siteSlug}/_preview/${ref}/`,
              openFeedbackCount: 0,
            });
          }
        }
        return json(201, { versionId });
      }
    }

    return problem(404, 'Onbekend eindpunt', `Geen route voor ${method} ${path}.`);
  }

  return { fetch: mockFetch as typeof fetch, data };
}
