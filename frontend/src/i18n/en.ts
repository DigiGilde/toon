/**
 * The English catalogue. Typed as `Catalogue`, so leaving a key out is a
 * compile error rather than a raw key on screen.
 *
 * The role names keep their Dutch shape in spirit but not their words: an
 * English reader is not helped by "redacteur". The name "SSO Rijk" does
 * keep its name, because that is what the login service is called and
 * translating a proper noun only makes it unfindable.
 */
import { addressEn } from './address.en';
import { adminEn } from './admin.en';
import { designSystemEn } from './designSystem.en';
import { feedbackEn } from './feedback.en';
import { notificationsEn } from './notifications.en';
import { groupEn } from './group.en';
import { pagesEn } from './pages.en';
import { publishEn } from './publish.en';
import { siteEn } from './site.en';
import type { Catalogue } from './nl';

const shared = {
  'error.generic.title': 'Something went wrong',
  'error.generic.detail': 'Try again, or reload the page.',
  'error.search.title': 'The search did not work',
  'error.expired.title': 'You are no longer signed in',
  'error.expired.detail':
    'Your session expired or was ended. Sign in again to continue where you were.',
  'error.expired.again': 'You are no longer signed in. Sign in again and try once more.',
  'error.expired.unsaved':
    'Your change was not saved. Sign in again in a new tab, then come back here and try once more. What you typed stays here.',
  'error.expired.action': 'Sign in again',
  'error.guidance.ALREADY_GROUP_MEMBER': 'You change their role from the menu behind their row.',
  'error.guidance.ALREADY_SITE_MEMBER': 'You change that role from the menu behind their row.',
  'error.renamed.hint': 'Was the site or group renamed? Then look for it in your overview.',
  'error.renamed.link': 'Go to the overview',

  'beta.bar': 'Beta - Toon is under development and may contain errors',

  'role.reader': 'Reader',
  'role.editor': 'Editor',
  'role.admin': 'Administrator',
  'role.hint.group.reader': 'Looks on, changes nothing.',
  'role.hint.group.editor': 'Puts sites online and manages their content.',
  'role.hint.group.admin': 'Decides who may join and what the group does.',
  'role.hint.site.reader': 'Looks on, changes nothing.',
  'role.hint.site.editor': 'Publishes new versions of this site.',
  'role.hint.site.admin': 'Decides who may reach this site and how it is set up.',

  'access.base.public': 'Anyone',
  'access.base.sso': 'Anyone who signs in with SSO Rijk',
  'access.base.site_team': 'The site team only',
  'access.base.nobody': 'Only through a link or an invitation',
  'access.hint.public': 'The site is public. Viewing it needs no sign-in.',
  'access.hint.sso': 'Anyone with an SSO Rijk account can view the site after signing in.',
  'access.hint.site_team': 'Only whoever has a role on this site or on its group.',
  'access.hint.nobody':
    'The address of the site grants no access by itself. Only the exceptions below let somebody in.',
  'access.keys': 'Secret links',
  'access.invitees': 'Invitees',
  'access.short.public': 'Public',
  'access.short.sso': 'SSO Rijk',
  'access.short.site_team': 'Site team',
  'access.short.nobody': 'Link or invitation',
  'access.extra.keys': 'secret links',
  'access.extra.invitees': 'invitees',
  'access.extra.and': ' and ',
  'access.label.only': 'Only {extras}',
  'access.label.plus': '{base} plus {extras}',
  'access.keys.hint':
    'Whoever has the full link can view the site without signing in. You see each link only once, right after creating it.',
  'access.invitees.hint':
    'Addresses on the list below can view the site after signing in with SSO Rijk. Their verified e-mail address has to be on the list.',
  'access.summary.public': 'Anyone can view the site, without signing in.',
  'access.summary.public.extras':
    'Anyone can view the site, without signing in. The exceptions below add nothing to that: whoever comes by is already allowed to look.',
  'access.summary.nobody':
    'Nobody can view the site. Turn on secret links or invitees below to let somebody in.',
  'access.summary.nobody.only': 'Only {extras}.',
  'access.summary.plus': '{base} On top of that: {extras}.',
  'access.summary.extra.keys': 'whoever has a valid secret link, without signing in',
  'access.summary.extra.invitees': 'invitees from the list, after signing in with SSO Rijk',
  'access.summary.extra.both': '{first}, and {second}',
  'access.nobodyWarning': 'Nobody can view the site',
  'access.nobodyWarning.detail': 'Turn on secret links or invitees below to let somebody in.',

  'shell.skip': 'Skip to main content',
  'shell.brand.label': 'Toon, to the overview',
  'shell.menu': 'Menu',
  'page.cliPair.title': 'Link a CLI session',
  'page.done.title': 'The site is online',
  'nav.overview': 'Overview',
  'nav.groups': 'Groups',
  'nav.platform': 'Platform administration',
  'nav.account': 'Account',
  'nav.profile': 'Profile',
  'nav.sessions': 'Linked CLI sessions',
  'nav.logout': 'Sign out',
  'footer.whatsNew': "What's new",
  'footer.version': 'Version {version}',
  'footer.about': 'About Toon',
  'footer.accessibility': 'Accessibility',
  'footer.privacy': 'Privacy',
  'footer.api': 'API documentation',
  'footer.language.en': 'English',
  'footer.language.nl': 'Nederlands',

  'profile.title': 'Profile',
  'profile.subtitle': 'Your account, and how the admin adapts itself to you.',
  'profile.account.heading': 'Your account',
  'profile.account.name': 'Name',
  'profile.account.email': 'E-mail address',
  'profile.account.role': 'Role on the platform',
  'profile.account.role.admin': 'Platform administrator',
  'profile.account.role.member': 'Member',
  'profile.account.unknown': 'Unknown',
  'profile.account.hint':
    'These details come from SSO Rijk. Toon cannot change them. If something is wrong, report it to your own organisation.',
  'profile.language.heading': 'Language of the admin',
  'profile.language.subtitle':
    'The choice lives on your account, so it holds on every device you sign in from.',
  'profile.language.auto': 'Follow my browser',
  'profile.language.auto.hint': 'Now: {language}. If your browser asks for neither, it becomes English.',
  'profile.language.nl.hint': 'The admin is then always in Dutch.',
  'profile.language.en.hint': 'The admin is then always in English.',
  'profile.language.saved': 'Language saved',
  'profile.language.saved.detail': 'The admin is now in Dutch.',
  'profile.language.saved.detail.en': 'The admin is now in English.',
  'profile.language.saved.detail.auto': 'The admin now follows your browser.',
  'profile.language.failed': 'Language not saved',
  'profile.language.failed.detail': 'Saving did not work.',
  'profile.sessions.heading': 'Linked CLI sessions',
  'profile.sessions.body':
    'Every sign-in through "toon login" that still has access to your account, with a way to revoke it.',
  'profile.sessions.install.before': 'No Toon CLI yet? ',
  'profile.sessions.install.link': 'Here is how to install and use it.',
  'profile.sessions.link': 'View linked CLI sessions',

  'language.nl': 'Dutch',
  'language.en': 'English',
};

export const en: Catalogue = {
  ...shared,
  ...pagesEn,
  ...groupEn,
  ...addressEn,
  ...adminEn,
  ...siteEn,
  ...feedbackEn,
  ...notificationsEn,
  ...publishEn,
  ...designSystemEn,
};
