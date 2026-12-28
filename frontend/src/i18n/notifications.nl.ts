/**
 * Dutch catalogue section: the notifications about new feedback. The e-mail
 * choice a member makes per level (profile, group, site) and the Mattermost
 * channel of a group or site.
 */
export const notificationsNl = {
  // -- The line on the Feedback tab ----------------------------------------
  'notifications.state.email.on': 'E-mail staat voor jou aan.',
  'notifications.state.email.off': 'E-mail staat voor jou uit.',
  'notifications.state.email.noAddress': 'Toon heeft geen bevestigd e-mailadres van je.',
  'notifications.state.webhook.own': 'De site heeft een eigen Mattermost-kanaal.',
  'notifications.state.webhook.group': 'De site gebruikt het Mattermost-kanaal van de groep.',
  'notifications.state.webhook.none': 'Er is geen Mattermost-kanaal.',

  // -- E-mail ---------------------------------------------------------------
  'notifications.email.heading': 'Stuur mij e-mail over nieuwe feedback',
  'notifications.email.profile.intro':
    'In de e-mail staan de site, de pagina, het soort feedback, het tijdstip en een link naar Toon, niet de tekst of de afzender.',
  'notifications.email.address': 'We mailen naar {address}.',
  'notifications.email.list.label': 'Stuur mij e-mail over nieuwe feedback',
  'notifications.email.profile.label': 'Stuur mij deze e-mail',
  'notifications.email.profile.hint':
    'Dit geldt voor elke groep en site waar je niets anders hebt gekozen.',
  'notifications.email.state.on': 'aan',
  'notifications.email.state.off': 'uit',
  'notifications.email.group.intro':
    'Deze keuze geldt alleen voor jou, niet voor de andere leden van de groep. Per site kun je iets anders kiezen.',
  'notifications.email.site.intro':
    'Deze keuze geldt alleen voor jou, niet voor de andere leden van de site.',
  'notifications.email.choice.follow.group': 'Zoals bij de groep (nu: {state})',
  'notifications.email.choice.follow.profile': 'Zoals op mijn profiel (nu: {state})',
  'notifications.email.choice.follow.unknown': 'Geen eigen keuze',
  'notifications.email.choice.on': 'Aan',
  'notifications.email.choice.off': 'Uit',
  'notifications.email.noAddress':
    'Toon heeft geen bevestigd e-mailadres van je en kan je dus geen e-mail sturen. Log opnieuw in. Helpt dat niet, vraag dan je organisatie om het adres in je account te bevestigen.',
  'notifications.email.saved': 'E-mailkeuze opgeslagen',
  'notifications.email.saved.on': 'Je krijgt nu e-mail over nieuwe feedback.',
  'notifications.email.saved.off': 'Je krijgt nu geen e-mail over nieuwe feedback.',
  'notifications.email.failed': 'Kon de e-mailkeuze niet opslaan',
  'notifications.email.failed.detail': 'Probeer het opnieuw.',
  'notifications.email.loadFailed': 'Kon de e-mailkeuze niet laden',
  'notifications.email.loadFailed.detail': 'Laad de pagina opnieuw.',

  // -- Mattermost -----------------------------------------------------------
  'notifications.webhook.group.heading': 'Mattermost-kanaal van de groep',
  'notifications.webhook.site.heading': 'Mattermost-kanaal van de site',
  'notifications.webhook.group.intro':
    'Krijg een bericht in Mattermost als er nieuwe feedback is op een site in deze groep. In het bericht staan de pagina, het soort feedback en een link naar Toon, niet de tekst of de afzender. Wil je voor een site een eigen kanaal? Stel dat in op het tabblad "Feedback" van die site, bij "Feedbackinstellingen".',
  'notifications.webhook.site.intro':
    'Krijg een bericht in Mattermost als er nieuwe feedback is op deze site. In het bericht staan de pagina, het soort feedback en een link naar Toon, niet de tekst of de afzender.',
  'notifications.webhook.status.label': 'Status van het Mattermost-kanaal',
  'notifications.webhook.status.own': 'Mattermost staat aan',
  'notifications.webhook.status.own.detail': 'Berichten gaan naar een kanaal op {host}.',
  'notifications.webhook.status.group': 'Mattermost staat aan via de groep',
  'notifications.webhook.status.group.detail':
    'Berichten over deze site gaan naar het kanaal van de groep op {host}.',
  'notifications.webhook.replace': 'Webhook vervangen',
  'notifications.webhook.ownChannel': 'Eigen kanaal instellen',
  'notifications.webhook.cancel': 'Annuleren',
  'notifications.webhook.steps.summary': 'Zo maak je een webhook in Mattermost',
  'notifications.webhook.steps.open':
    'Open in Mattermost het productmenu linksboven en kies "Integraties", daarna "Inkomende webhooks".',
  'notifications.webhook.steps.add':
    'Kies "Inkomende webhook toevoegen", geef een titel op en kies het kanaal.',
  'notifications.webhook.steps.copy': 'Sla de webhook op, kopieer het webhookadres en plak het in Toon.',
  'notifications.webhook.steps.missing':
    'Zie je "Integraties" niet? Vraag de beheerder van je Mattermost dan om de webhook te maken.',
  'notifications.webhook.url.label': 'Webhookadres',
  'notifications.webhook.url.hint':
    'Plak hier het webhookadres uit Mattermost. Daar kies je ook het kanaal. Je kunt alleen een webhook gebruiken van: {hosts}. Na het opslaan is het adres niet meer te zien, omdat iedereen die het kent berichten in het kanaal kan plaatsen.',
  'notifications.webhook.language.label': 'Taal van de berichten',
  'notifications.webhook.language.saved': 'Taal opgeslagen',
  'notifications.webhook.language.saved.detail': 'Nieuwe berichten in Mattermost zijn in het {language}.',
  'notifications.webhook.language.failed': 'Kon de taal niet opslaan',
  'notifications.webhook.language.failed.detail': 'Probeer het opnieuw.',
  'notifications.webhook.save': 'Webhook opslaan',
  'notifications.webhook.remove': 'Webhook verwijderen',
  'notifications.webhook.saved': 'Webhook opgeslagen',
  'notifications.webhook.saved.detail': 'Berichten gaan nu naar een Mattermost-kanaal op {host}.',
  'notifications.webhook.failed': 'Kon de webhook niet opslaan',
  'notifications.webhook.failed.detail': 'Probeer het opnieuw.',
  'notifications.webhook.test': 'Testbericht sturen',
  'notifications.webhook.tested': 'Testbericht verstuurd',
  'notifications.webhook.tested.detail': 'Kijk in het Mattermost-kanaal of het er staat.',
  'notifications.webhook.testFailed': 'Kon het testbericht niet versturen',
  'notifications.webhook.testFailed.detail': 'Probeer het opnieuw.',
  'notifications.webhook.removed': 'Webhook verwijderd',
  'notifications.webhook.removeFailed': 'Kon de webhook niet verwijderen',
  'notifications.webhook.removeFailed.detail': 'Probeer het opnieuw.',
  'notifications.webhook.loadFailed': 'Kon het Mattermost-kanaal niet laden',
  'notifications.webhook.loadFailed.detail': 'Laad de pagina opnieuw.',
  'notifications.webhook.confirm.title': 'De webhook verwijderen?',
  'notifications.webhook.confirm.text':
    'Nieuwe feedback komt niet meer in het kanaal. Wat er al staat, blijft staan.',
  'notifications.webhook.confirm.text.group':
    'Nieuwe feedback komt daarna in het kanaal van de groep. Wat al in dit kanaal staat, blijft staan.',
  'notifications.webhook.confirm.keep': 'Bewaren',
  'notifications.webhook.confirm.confirm': 'Webhook verwijderen',
} as const;
