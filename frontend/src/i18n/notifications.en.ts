/**
 * English counterpart of notifications.nl.ts. Typed against it, so a key
 * present in one language and missing from the other is a compile error.
 */
import type { notificationsNl } from './notifications.nl';

export const notificationsEn: Record<keyof typeof notificationsNl, string> = {
  // -- The line on the Feedback tab ----------------------------------------
  'notifications.state.email.on': 'Email is on for you.',
  'notifications.state.email.off': 'Email is off for you.',
  'notifications.state.email.noAddress': 'Toon has no verified email address for you.',
  'notifications.state.webhook.own': 'The site uses a separate Mattermost channel.',
  'notifications.state.webhook.group': "The site uses the group's Mattermost channel.",
  'notifications.state.webhook.none': 'There is no Mattermost channel.',

  // -- Email ----------------------------------------------------------------
  'notifications.email.heading': 'Email me about new feedback',
  'notifications.email.profile.intro':
    'The email holds the site, the page, the kind of feedback, the time and a link to Toon, not the text or who sent it.',
  'notifications.email.address': 'We email {address}.',
  'notifications.email.list.label': 'Email me about new feedback',
  'notifications.email.profile.label': 'Send me this email',
  'notifications.email.profile.hint':
    'This applies to every group and site where you have not chosen otherwise.',
  'notifications.email.state.on': 'on',
  'notifications.email.state.off': 'off',
  'notifications.email.group.intro':
    'This choice is only for you, not for the other members of the group. You can choose differently for each site.',
  'notifications.email.site.intro':
    'This choice is only for you, not for the other members of the site.',
  'notifications.email.choice.follow.group': 'Same as for the group (now: {state})',
  'notifications.email.choice.follow.profile': 'Same as on my profile (now: {state})',
  'notifications.email.choice.follow.unknown': 'No choice of my own',
  'notifications.email.choice.on': 'On',
  'notifications.email.choice.off': 'Off',
  'notifications.email.noAddress':
    'Toon has no verified email address for you, so it cannot send you email. Sign in again. If that does not help, ask your organisation to verify the address in your account.',
  'notifications.email.saved': 'Email choice saved',
  'notifications.email.saved.on': 'You now get email about new feedback.',
  'notifications.email.saved.off': 'You now get no email about new feedback.',
  'notifications.email.failed': 'Could not save the email choice',
  'notifications.email.failed.detail': 'Try again.',
  'notifications.email.loadFailed': 'Could not load the email choice',
  'notifications.email.loadFailed.detail': 'Reload the page.',

  // -- Mattermost -----------------------------------------------------------
  'notifications.webhook.group.heading': 'Mattermost channel of the group',
  'notifications.webhook.site.heading': 'Mattermost channel of the site',
  'notifications.webhook.group.intro':
    'Get a post in Mattermost when there is new feedback on a site in this group. The post holds the page, the kind of feedback and a link to Toon, not the text or who sent it. Do you want a separate channel for a site? Set it on the "Feedback" tab of that site, under "Feedback settings".',
  'notifications.webhook.site.intro':
    'Get a post in Mattermost when there is new feedback on this site. The post holds the page, the kind of feedback and a link to Toon, not the text or who sent it.',
  'notifications.webhook.status.label': 'Status of the Mattermost channel',
  'notifications.webhook.status.own': 'Mattermost is on',
  'notifications.webhook.status.own.detail': 'Posts go to a channel on {host}.',
  'notifications.webhook.status.group': 'Mattermost is on through the group',
  'notifications.webhook.status.group.detail':
    "Posts about this site go to the group's channel on {host}.",
  'notifications.webhook.replace': 'Replace webhook',
  'notifications.webhook.ownChannel': 'Use a separate channel',
  'notifications.webhook.cancel': 'Cancel',
  'notifications.webhook.steps.summary': 'How to create a webhook in Mattermost',
  'notifications.webhook.steps.open':
    'In Mattermost, open the product menu at the top left and choose "Integrations", then "Incoming Webhooks".',
  'notifications.webhook.steps.add':
    'Choose "Add Incoming Webhook", enter a title and choose the channel.',
  'notifications.webhook.steps.copy': 'Save the webhook, copy the webhook URL and paste it in Toon.',
  'notifications.webhook.steps.missing':
    'Do you not see "Integrations"? Ask the administrator of your Mattermost to create the webhook.',
  'notifications.webhook.url.label': 'Webhook URL',
  'notifications.webhook.url.hint':
    'Paste the webhook URL from Mattermost. That is also where you choose the channel. You can only use a webhook from: {hosts}. After saving you cannot see the URL again, because anyone who has it can post in the channel.',
  'notifications.webhook.language.label': 'Language of the posts',
  'notifications.webhook.language.saved': 'Language saved',
  'notifications.webhook.language.saved.detail': 'New posts in Mattermost are in {language}.',
  'notifications.webhook.language.failed': 'Could not save the language',
  'notifications.webhook.language.failed.detail': 'Try again.',
  'notifications.webhook.save': 'Save webhook',
  'notifications.webhook.remove': 'Remove webhook',
  'notifications.webhook.saved': 'Webhook saved',
  'notifications.webhook.saved.detail': 'Posts now go to a Mattermost channel on {host}.',
  'notifications.webhook.failed': 'Could not save the webhook',
  'notifications.webhook.failed.detail': 'Try again.',
  'notifications.webhook.test': 'Send test message',
  'notifications.webhook.tested': 'Test message sent',
  'notifications.webhook.tested.detail': 'Check that it is in the Mattermost channel.',
  'notifications.webhook.testFailed': 'Could not send the test message',
  'notifications.webhook.testFailed.detail': 'Try again.',
  'notifications.webhook.removed': 'Webhook removed',
  'notifications.webhook.removeFailed': 'Could not remove the webhook',
  'notifications.webhook.removeFailed.detail': 'Try again.',
  'notifications.webhook.loadFailed': 'Could not load the Mattermost channel',
  'notifications.webhook.loadFailed.detail': 'Reload the page.',
  'notifications.webhook.confirm.title': 'Remove the webhook?',
  'notifications.webhook.confirm.text':
    'New feedback no longer goes to the channel. What is already there stays.',
  'notifications.webhook.confirm.text.group':
    "New feedback then goes to the group's channel. What is already in this channel stays.",
  'notifications.webhook.confirm.keep': 'Keep it',
  'notifications.webhook.confirm.confirm': 'Remove webhook',
};
