/**
 * A session that ends while someone is filling in a form: the page says so,
 * the login opens beside it, and the form still holds what was typed.
 *
 * Its own group and its own member: every test that signs in as the admin
 * shares one hourly budget of new groups, sites and addresses.
 */
import { expect, test } from '@playwright/test';
import { fillMockLogin, logInOnAdmin } from '../helpers/oidc';
import { ADMIN_URL, CONTEXT_OPTIONS } from '../helpers/environment';

const GROUP = 'e2e-verlopen-sessie';
const MEMBER_SUB = 'verlopen-sessie';
const MEMBER = { email: 'verlopen-sessie@toon.local' };

test('a change refused without a session can be made after signing in beside it', async ({ browser }) => {
  const context = await browser.newContext({ ...CONTEXT_OPTIONS, locale: 'nl-NL' });
  const page = await context.newPage();
  await logInOnAdmin(page, ADMIN_URL, MEMBER_SUB, MEMBER);
  await page.goto(`${ADMIN_URL}/-/groups`);

  await page.getByRole('button', { name: 'Groep aanmaken' }).click();
  const sheet = page.locator('nldd-sheet[open]');
  await sheet.locator('input[name="name"]').fill('Verlopen sessie');
  await sheet.locator('input[name="slug"]').fill(GROUP);
  await context.clearCookies({ name: '__Host-toon-session' });
  const submit = sheet.getByRole('button', { name: 'Groep aanmaken' });
  await submit.click();

  // Inside the sheet: everything behind it is inert while it is open.
  const notice = sheet.getByTestId('signed-out-notice');
  await expect(notice).toBeVisible();
  await expect(notice).toContainText('Je bent niet meer ingelogd');

  const [login] = await Promise.all([
    context.waitForEvent('page'),
    notice.getByRole('link', { name: /Opnieuw inloggen/ }).press('Enter'),
  ]);
  await fillMockLogin(login, MEMBER_SUB, MEMBER);
  await login.waitForURL(`${ADMIN_URL}/-/groups`);
  await login.close();

  await expect(notice).toHaveCount(0);
  await expect(sheet.locator('input[name="name"]')).toHaveValue('Verlopen sessie');
  await submit.click();
  await expect(sheet).toHaveCount(0);
  await expect(page.getByText('Verlopen sessie').first()).toBeVisible();
  await context.close();
});
