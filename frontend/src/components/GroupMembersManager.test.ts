import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { nextTick } from 'vue';

import { acceptedChanges, ApiError } from '@/api/client';
import type { GroupMember, GroupSiteRole, MemberSuggestion, Role } from '@/api/types';
import { SEARCH_DEBOUNCE_MS } from '@/composables/memberSearch';

import GroupMembersManager from './GroupMembersManager.vue';

const member: GroupMember = {
  groupSlug: 'team-aurora',
  memberId: 'lid-7',
  identifier: 'lid@voorbeeld.nl',
  name: 'lid@voorbeeld.nl',
  email: 'lid@voorbeeld.nl',
  role: 'reader',
  siteRoles: [],
};

function siteRole(slug: string, title: string, role: Role = 'editor'): GroupSiteRole {
  return { siteSlug: slug, siteTitle: title, role };
}

function memberWith(overrides: Partial<GroupMember>): GroupMember {
  return { ...member, ...overrides };
}

function suggestionOf(overrides: Partial<MemberSuggestion> = {}): MemberSuggestion {
  return {
    identifier: 'ada@voorbeeld.nl',
    name: 'Ada Vermeer',
    email: 'ada@voorbeeld.nl',
    alreadyMember: false,
    groupRole: null,
    ...overrides,
  };
}

function mountComponent(props: {
  members?: GroupMember[];
  canManage?: boolean;
  add?: (identifier: string, role: Role) => Promise<GroupMember>;
  remove?: (memberId: string, siteRoles: 'keep' | 'remove') => Promise<void>;
  setRole?: (identifier: string, role: Role) => Promise<GroupMember>;
  search?: (query: string) => Promise<MemberSuggestion[]>;
}) {
  return mount(GroupMembersManager, {
    props: {
      members: props.members ?? [],
      canManage: props.canManage ?? true,
      add: props.add ?? vi.fn(),
      remove: props.remove ?? vi.fn(),
      setRole: props.setRole ?? vi.fn(),
      search: props.search ?? vi.fn().mockResolvedValue([]),
    },
    // Nothing teleports to body any more, but a sheet that comes back by
    // accident stays visible in the wrapper this way.
    global: { stubs: { teleport: true } },
  });
}

type Wrapper = ReturnType<typeof mountComponent>;

function pageRows(wrapper: Wrapper) {
  return wrapper
    .find('[data-testid="members-list"]')
    .findAll('nldd-table-row:not([slot="header"])');
}

/** The text per cell of one row, in column order. */
function cellTexts(row: ReturnType<typeof pageRows>[number]) {
  return row.findAll('nldd-text-cell').map((cell) => cell.attributes('text'));
}

function rowOf(wrapper: Wrapper, identifier: string) {
  const row = pageRows(wrapper).find((candidate) => candidate.html().includes(identifier));
  expect(row, `row for ${identifier} missing`).toBeDefined();
  return row!;
}

/**
 * An action from the menu of one row. Scoped to that row on purpose: every row
 * carries its own menu in the light DOM, so an unscoped query finds the first
 * one in the document, not the one you meant.
 */
function actionOf(wrapper: Wrapper, identifier: string, testid: string) {
  return rowOf(wrapper, identifier).find(`[data-testid="${testid}"]`);
}

/** The labels in the menu of one row, in the order it offers them. */
function actionTexts(wrapper: Wrapper, identifier: string) {
  return rowOf(wrapper, identifier)
    .findAll('nldd-menu-item')
    .map((item) => item.attributes('text'));
}

/** A menu item fires `select`, not `click`. */
async function runAction(wrapper: Wrapper, identifier: string, testid: string): Promise<void> {
  const item = actionOf(wrapper, identifier, testid);
  expect(item.exists(), `action "${testid}" missing for ${identifier}`).toBe(true);
  item.element.dispatchEvent(new CustomEvent('select'));
  await flushPromises();
}

/** The confirmation the remove action opens; teleport is stubbed away. */
function confirmation(wrapper: Wrapper) {
  return wrapper.find('nldd-modal-dialog');
}

/** Asking to remove someone from the group and going through with it. */
async function removeMember(wrapper: Wrapper, identifier: string): Promise<void> {
  await runAction(wrapper, identifier, `member-delete-${identifier}`);
  await wrapper.find('[data-testid="confirm-continue"]').trigger('click');
  await flushPromises();
}

/** Tick the box that takes the site roles along. */
async function tickSiteRoles(wrapper: Wrapper, checked = true): Promise<void> {
  wrapper
    .find('[data-testid="site-roles-include"]')
    .element.dispatchEvent(new CustomEvent('change', { detail: { checked } }));
  await nextTick();
}

async function pickRole(wrapper: Wrapper, role: Role): Promise<void> {
  await wrapper.find('[data-testid="member-role-new"]').setValue(role);
}

function comboBox(wrapper: Wrapper) {
  return wrapper.find('nldd-combo-box[name="identifier"]');
}

/** The help text under the role picker, scoped so the identifier field's own
 *  help text (an attribute on the field) is not picked up instead. */
function roleHelpText(wrapper: Wrapper): string {
  return wrapper
    .find('nldd-form-field[label="Rol"] > nldd-text[slot="help-text"]')
    .text();
}

/** Typing: nldd-combo-box reports what stands in the input as `detail.value`. */
async function typeIn(wrapper: Wrapper, value: string): Promise<void> {
  comboBox(wrapper).element.dispatchEvent(new CustomEvent('input', { detail: { value } }));
  await nextTick();
}

/**
 * Picking a suggestion: the combo box puts the item's `value` in its own value
 * and reports that as a `change`, not as a `select` on the item.
 */
async function pickSuggestion(wrapper: Wrapper, identifier: string): Promise<void> {
  comboBox(wrapper).element.dispatchEvent(
    new CustomEvent('change', { detail: { value: identifier } }),
  );
  await nextTick();
}

function suggestionItems(wrapper: Wrapper) {
  return wrapper.find('[data-testid="member-suggestions"]').findAll('nldd-menu-item');
}

/** Waits out the debounce and lets the answer land. */
async function afterDebounce(): Promise<void> {
  vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
  await flushPromises();
}

/** Typing and submitting without ever picking: what the form now refuses. */
async function typeAndSubmit(wrapper: Wrapper, value: string): Promise<void> {
  await typeIn(wrapper, value);
  await wrapper.find('[data-testid="member-form"]').trigger('submit');
}

/** The whole way in: type, pick the person the list answered with, submit. */
async function fillInAndSubmit(wrapper: Wrapper, value: string): Promise<void> {
  await typeIn(wrapper, value);
  await pickSuggestion(wrapper, value);
  await wrapper.find('[data-testid="member-form"]').trigger('submit');
}

describe('GroupMembersManager (empty)', () => {
  it('puts the empty state in the empty slot of the table', () => {
    const wrapper = mountComponent({});

    const empty = wrapper.find('nldd-table > nldd-inline-dialog[slot="empty"]');
    expect(empty.attributes('text')).toBe('Nog geen groepsleden');
    expect(pageRows(wrapper)).toHaveLength(0);
    // The list is empty, the form below it is there: that is the route to the
    // first member.
    expect(wrapper.find('[data-testid="member-form"]').exists()).toBe(true);
  });
});

describe('GroupMembersManager (filled)', () => {
  it('puts member and role in their own columns, with a header row above', () => {
    const wrapper = mountComponent({ members: [member] });

    const headings = wrapper.find('nldd-table-row[slot="header"]').findAll('nldd-text-cell');
    expect(headings.map((cell) => cell.attributes('text'))).toEqual(['**Lid**', '**Rol**', undefined]);
    // The action column carries a header too: an empty columnheader lands in
    // the accessibility tree without a name.
    expect(headings[2]!.find('nldd-visually-hidden').text()).toBe('Acties');

    const rows = pageRows(wrapper);
    expect(rows).toHaveLength(1);
    expect(cellTexts(rows[0]!)).toEqual(['lid@voorbeeld.nl', 'Lezer']);
  });

  it('shows the address in the name column when the account carries no name', () => {
    const wrapper = mountComponent({ members: [memberWith({ name: '', identifier: 'kaal@voorbeeld.nl' })] });

    expect(cellTexts(pageRows(wrapper)[0]!)).toEqual(['kaal@voorbeeld.nl', 'Lezer']);
  });

  it('puts the email address under the name, not in a column next to it', () => {
    const wrapper = mountComponent({
      members: [memberWith({ name: 'Ada Vermeer', email: 'ada@voorbeeld.nl' })],
    });

    const nameCell = rowOf(wrapper, 'ada@voorbeeld.nl').find('nldd-text-cell');
    expect(nameCell.attributes('text')).toBe('Ada Vermeer');
    expect(nameCell.attributes('supporting-text')).toBe('ada@voorbeeld.nl');
  });

  it('names every role in Dutch', () => {
    const wrapper = mountComponent({
      members: [
        memberWith({ identifier: 'lezer@voorbeeld.nl', role: 'reader' }),
        memberWith({ identifier: 'redacteur@voorbeeld.nl', role: 'editor' }),
        memberWith({ identifier: 'beheerder@voorbeeld.nl', role: 'admin' }),
      ],
    });

    expect(pageRows(wrapper).map((row) => cellTexts(row)[1])).toEqual([
      'Lezer',
      'Redacteur',
      'Beheerder',
    ]);
  });

  it('puts the actions in the row menu, without a side panel', () => {
    const wrapper = mountComponent({ members: [member] });

    expect(wrapper.find('nldd-sheet').exists()).toBe(false);

    const menuButton = rowOf(wrapper, 'lid@voorbeeld.nl').find('nldd-icon-button');
    expect(menuButton.attributes('accessible-label')).toBe('Acties voor lid@voorbeeld.nl');

    const action = actionOf(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');
    expect(action.element.tagName.toLowerCase()).toBe('nldd-menu-item');
    expect(action.attributes('text')).toBe('Uit de groep halen');
    expect(action.attributes('destructive')).toBeDefined();
    expect(action.attributes('disabled')).toBeUndefined();
  });

  it('offers in the menu only the roles the member does not have yet', () => {
    const wrapper = mountComponent({
      members: [
        memberWith({ identifier: 'lezer@voorbeeld.nl', role: 'reader' }),
        memberWith({ identifier: 'beheerder@voorbeeld.nl', role: 'admin' }),
      ],
    });

    expect(actionTexts(wrapper, 'lezer@voorbeeld.nl')).toEqual([
      'Maak redacteur',
      'Maak beheerder',
      'Uit de groep halen',
    ]);
    expect(
      actionOf(wrapper, 'lezer@voorbeeld.nl', 'member-role-lezer@voorbeeld.nl-reader').exists(),
    ).toBe(false);

    expect(actionTexts(wrapper, 'beheerder@voorbeeld.nl')).toEqual([
      'Maak lezer',
      'Maak redacteur',
      'Uit de groep halen',
    ]);
  });

  it('removes optimistically: the row is gone right away, the API confirms afterward', async () => {
    let confirm!: () => void;
    const remove = vi.fn().mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          confirm = resolve;
        }),
    );
    const wrapper = mountComponent({ members: [member], remove });

    await removeMember(wrapper, 'lid@voorbeeld.nl');

    expect(pageRows(wrapper)).toHaveLength(0);
    expect(remove).toHaveBeenCalledWith('lid-7', 'keep');
    expect(wrapper.emitted('removed')).toBeUndefined();

    confirm();
    await flushPromises();

    expect(wrapper.emitted('removed')?.[0]).toEqual(['lid@voorbeeld.nl']);
  });
});

describe('GroupMembersManager (confirming a removal)', () => {
  it('asks first and takes nobody out until the answer is yes', async () => {
    const remove = vi.fn().mockResolvedValue(undefined);
    const wrapper = mountComponent({ members: [member], remove });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');

    expect(pageRows(wrapper)).toHaveLength(1);
    expect(remove).not.toHaveBeenCalled();

    await wrapper.find('[data-testid="confirm-cancel"]').trigger('click');
    await flushPromises();

    expect(remove).not.toHaveBeenCalled();
    expect(pageRows(wrapper)).toHaveLength(1);
  });

  it('names the role and says it reaches every site in the group', async () => {
    const wrapper = mountComponent({
      members: [memberWith({ name: 'Lid Voorbeeld', role: 'editor' })],
    });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');

    expect(confirmation(wrapper).attributes('text')).toBe('Lid Voorbeeld uit de groep halen?');
    expect(confirmation(wrapper).attributes('supporting-text')).toBe(
      'Lid Voorbeeld is dan geen redacteur meer in deze groep en verliest die rol op elke ' +
        'site erin. Lid Voorbeeld heeft in deze groep geen eigen siterol, dus verder ' +
        'verandert er niets.',
    );
    expect(wrapper.find('[data-testid="site-roles-include"]').exists()).toBe(false);
  });

  it('puts the way out at the top and gives the removal the destructive variant', async () => {
    const wrapper = mountComponent({ members: [member] });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');

    const buttons = confirmation(wrapper).findAll('nldd-button');
    expect(buttons.map((button) => button.attributes('text'))).toEqual([
      'Behoud het lidmaatschap',
      'Uit de groep halen',
    ]);
    expect(buttons[0]!.attributes('appearance')).toBe('primary');
    expect(buttons[1]!.attributes('appearance')).toBe('destructive');
  });

  it('marks the removal busy while the API has not answered', async () => {
    let settle!: () => void;
    const remove = vi.fn().mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          settle = resolve;
        }),
    );
    const wrapper = mountComponent({ members: [member], remove });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');
    await wrapper.find('[data-testid="confirm-continue"]').trigger('click');
    await flushPromises();

    expect(wrapper.find('[data-testid="confirm-continue"]').attributes('loading')).toBeDefined();

    settle();
    await flushPromises();

    expect(wrapper.find('[data-testid="confirm-continue"]').attributes('loading')).toBeUndefined();
    expect(wrapper.emitted('removed')?.[0]).toEqual(['lid@voorbeeld.nl']);
  });
});

describe('GroupMembersManager (site roles in the confirmation)', () => {
  it('names the sites this person holds a role on in this group', async () => {
    const wrapper = mountComponent({
      members: [
        memberWith({
          name: 'Lid Voorbeeld',
          siteRoles: [
            siteRole('jaarverslag', 'Jaarverslag 2025', 'admin'),
            siteRole('kerncijfers', 'Kerncijfers'),
          ],
        }),
      ],
    });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');

    expect(confirmation(wrapper).attributes('supporting-text')).toBe(
      'Lid Voorbeeld is dan geen lezer meer in deze groep en verliest die rol op elke site ' +
        'erin. Op 2 sites in deze groep heeft Lid Voorbeeld daarnaast een eigen siterol:',
    );
    const rows = wrapper.find('[data-testid="site-roles-list"]').findAll('nldd-text-cell');
    expect(rows.map((row) => row.attributes('text'))).toEqual(['Jaarverslag 2025', 'Kerncijfers']);
    expect(rows.map((row) => row.attributes('supporting-text'))).toEqual(['Beheerder', 'Redacteur']);
  });

  it('leaves the site roles alone unless the box is ticked', async () => {
    const remove = vi.fn().mockResolvedValue(undefined);
    const wrapper = mountComponent({
      members: [memberWith({ siteRoles: [siteRole('jaarverslag', 'Jaarverslag 2025')] })],
      remove,
    });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');

    expect(
      wrapper.find('[data-testid="site-roles-include"]').attributes('checked'),
    ).toBeUndefined();
    expect(wrapper.find('[data-testid="confirm-continue"]').attributes('text')).toBe(
      'Uit de groep halen',
    );

    await wrapper.find('[data-testid="confirm-continue"]').trigger('click');
    await flushPromises();

    expect(remove).toHaveBeenCalledWith('lid-7', 'keep');
  });

  it('takes the site roles along once the box is ticked, and says so on the button', async () => {
    const remove = vi.fn().mockResolvedValue(undefined);
    const wrapper = mountComponent({
      members: [memberWith({ siteRoles: [siteRole('jaarverslag', 'Jaarverslag 2025')] })],
      remove,
    });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');
    await tickSiteRoles(wrapper);

    expect(wrapper.find('[data-testid="confirm-continue"]').attributes('text')).toBe(
      'Uit de groep halen en siterollen weghalen',
    );

    await wrapper.find('[data-testid="confirm-continue"]').trigger('click');
    await flushPromises();

    expect(remove).toHaveBeenCalledWith('lid-7', 'remove');
  });

  it('untick puts the choice back to keeping them', async () => {
    const remove = vi.fn().mockResolvedValue(undefined);
    const wrapper = mountComponent({
      members: [memberWith({ siteRoles: [siteRole('jaarverslag', 'Jaarverslag 2025')] })],
      remove,
    });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');
    await tickSiteRoles(wrapper);
    await tickSiteRoles(wrapper, false);

    await wrapper.find('[data-testid="confirm-continue"]').trigger('click');
    await flushPromises();

    expect(remove).toHaveBeenCalledWith('lid-7', 'keep');
  });

  it('names five sites and counts the rest, so a long list cannot grow the modal', async () => {
    const many = Array.from({ length: 8 }, (_, index) =>
      siteRole(`site-${index}`, `Site ${index}`),
    );
    const wrapper = mountComponent({ members: [memberWith({ siteRoles: many })] });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');

    const rows = wrapper.find('[data-testid="site-roles-list"]').findAll('nldd-list-item');
    expect(rows).toHaveLength(6);
    expect(
      wrapper.find('[data-testid="site-roles-rest"]').find('nldd-text-cell').attributes('text'),
    ).toBe('En nog 3 sites');
  });

  it('counts a single unnamed site in the singular', async () => {
    const many = Array.from({ length: 6 }, (_, index) =>
      siteRole(`site-${index}`, `Site ${index}`),
    );
    const wrapper = mountComponent({ members: [memberWith({ siteRoles: many })] });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');

    expect(
      wrapper.find('[data-testid="site-roles-rest"]').find('nldd-text-cell').attributes('text'),
    ).toBe('En nog 1 site');
  });

  it('ignores a change without a detail, which is the same tick reaching here twice', async () => {
    const remove = vi.fn().mockResolvedValue(undefined);
    const wrapper = mountComponent({
      members: [memberWith({ siteRoles: [siteRole('jaarverslag', 'Jaarverslag 2025')] })],
      remove,
    });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');
    await tickSiteRoles(wrapper);
    wrapper.find('[data-testid="site-roles-include"]').element.dispatchEvent(new Event('change'));
    await nextTick();

    await wrapper.find('[data-testid="confirm-continue"]').trigger('click');
    await flushPromises();

    expect(remove).toHaveBeenCalledWith('lid-7', 'remove');
  });

  it('starts the box off again for the next person', async () => {
    const remove = vi.fn().mockResolvedValue(undefined);
    const wrapper = mountComponent({
      members: [
        memberWith({ siteRoles: [siteRole('jaarverslag', 'Jaarverslag 2025')] }),
        memberWith({
          memberId: 'lid-8',
          identifier: 'tweede@voorbeeld.nl',
          name: 'tweede@voorbeeld.nl',
          email: 'tweede@voorbeeld.nl',
          siteRoles: [siteRole('kerncijfers', 'Kerncijfers')],
        }),
      ],
      remove,
    });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-delete-lid@voorbeeld.nl');
    await tickSiteRoles(wrapper);
    await wrapper.find('[data-testid="confirm-cancel"]').trigger('click');
    await flushPromises();

    await runAction(wrapper, 'tweede@voorbeeld.nl', 'member-delete-tweede@voorbeeld.nl');

    expect(
      wrapper.find('[data-testid="site-roles-include"]').attributes('checked'),
    ).toBeUndefined();

    await wrapper.find('[data-testid="confirm-continue"]').trigger('click');
    await flushPromises();

    expect(remove).toHaveBeenCalledWith('lid-8', 'keep');
  });
});

describe('GroupMembersManager (changing role)', () => {
  it('changes the role from the row menu and reports the confirmed member', async () => {
    const promoted = memberWith({ role: 'editor' });
    const setRole = vi.fn().mockResolvedValue(promoted);
    const wrapper = mountComponent({ members: [member], setRole });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-role-lid@voorbeeld.nl-editor');

    expect(setRole).toHaveBeenCalledWith('lid-7', 'editor');
    expect(wrapper.emitted('roleChanged')?.[0]).toEqual([promoted]);
  });

  it('keeps the row menu short: a label with an icon, no explanation per role', () => {
    const wrapper = mountComponent({ members: [member] });
    const item = actionOf(wrapper, 'lid@voorbeeld.nl', 'member-role-lid@voorbeeld.nl-admin');

    expect(item.attributes('text')).toBe('Maak beheerder');
    expect(item.attributes('icon')).toBe('key');
    // What a role means sits under the choice in the form; three sentences
    // in a menu bury the very thing it was opened for.
    expect(item.attributes('details')).toBeUndefined();
  });

  it('leaves the row on the old role when changing fails, with a notification', async () => {
    const setRole = vi.fn().mockRejectedValue(
      new ApiError({
        type: 'about:blank',
        title: 'Laatste beheerder',
        status: 409,
        detail: 'De groep moet minstens één beheerder houden.',
      }),
    );
    const wrapper = mountComponent({
      members: [memberWith({ name: 'Ada Vermeer', role: 'admin' })],
      setRole,
    });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-role-lid@voorbeeld.nl-reader');

    expect(cellTexts(pageRows(wrapper)[0]!)).toEqual(['Ada Vermeer', 'Beheerder']);
    const notice = wrapper.find('nldd-notification');
    expect(notice.attributes('variant')).toBe('critical');
    expect(notice.attributes('text')).toBe('De rol van Ada Vermeer wijzigen is niet gelukt');
    expect(notice.attributes('supporting-text')).toBe(
      'De groep moet minstens één beheerder houden.',
    );
    expect(wrapper.emitted('roleChanged')).toBeUndefined();
  });

  it('dismisses a notice when the notification asks to close itself', async () => {
    const setRole = vi.fn().mockRejectedValue(
      new ApiError({
        type: 'about:blank',
        title: 'Laatste beheerder',
        status: 409,
        detail: 'De groep moet minstens één beheerder houden.',
      }),
    );
    const wrapper = mountComponent({
      members: [memberWith({ name: 'Ada Vermeer', role: 'admin' })],
      setRole,
    });

    await runAction(wrapper, 'lid@voorbeeld.nl', 'member-role-lid@voorbeeld.nl-reader');
    expect(wrapper.find('nldd-notification').exists()).toBe(true);

    await wrapper.find('nldd-notification').trigger('dismiss');

    expect(wrapper.find('nldd-notification').exists()).toBe(false);
  });
});

describe('GroupMembersManager (adding)', () => {
  it('puts the add field under the list, in a labeled form field', () => {
    const wrapper = mountComponent({});

    expect(wrapper.find('nldd-sheet').exists()).toBe(false);
    const field = wrapper.find('nldd-form-field[label="Naam of e-mailadres"] > nldd-combo-box');
    expect(field.exists()).toBe(true);
    expect(field.attributes('required')).toBeDefined();
    // Without allow-custom: only someone the list answered with goes through.
    expect(field.attributes('allow-custom')).toBeUndefined();
    const requirement = wrapper.find(
      'nldd-form-field > nldd-validation-list > nldd-validation-item#member-add-required',
    );
    expect(requirement.attributes('required')).toBeDefined();
    expect(requirement.text()).toBe('Iemand uit de lijst');
  });

  it('puts the address field before the role: first who, then what they may do', () => {
    const wrapper = mountComponent({});

    const fields = wrapper.findAll('nldd-form-field');
    expect(fields.map((field) => field.attributes('label'))).toEqual([
      'Naam of e-mailadres',
      'Rol',
    ]);
  });

  it('offers reader as the default role, with the role explanation at the role field', () => {
    const wrapper = mountComponent({});

    const select = wrapper.find('[data-testid="member-role-new"]');
    expect(select.findAll('option').map((option) => option.text().trim())).toEqual([
      'Lezer',
      'Redacteur',
      'Beheerder',
    ]);
    expect((select.element as HTMLSelectElement).value).toBe('reader');
    expect(roleHelpText(wrapper)).toBe('Kijkt mee, verandert niets.');
  });

  it('adds as reader without a choice: anything more is a deliberate step', async () => {
    const add = vi.fn().mockResolvedValue(member);
    const wrapper = mountComponent({ add });

    await fillInAndSubmit(wrapper, 'lid@voorbeeld.nl');
    await flushPromises();

    expect(add).toHaveBeenCalledWith('lid@voorbeeld.nl', 'reader');
  });

  it('passes the chosen role on to the callback', async () => {
    const add = vi.fn().mockResolvedValue(memberWith({ role: 'admin' }));
    const wrapper = mountComponent({ add });

    await pickRole(wrapper, 'admin');
    expect(roleHelpText(wrapper)).toBe('Bepaalt wie erbij mag en wat de groep doet.');

    await fillInAndSubmit(wrapper, 'lid@voorbeeld.nl');
    await flushPromises();

    expect(add).toHaveBeenCalledWith('lid@voorbeeld.nl', 'admin');
  });

  it('keeps the buttons usable: no disabled on the submit button', () => {
    const wrapper = mountComponent({});

    expect(wrapper.find('nldd-button[type="submit"]').attributes('disabled')).toBeUndefined();
  });

  it('puts no cancel button next to the primary button: there is nothing to cancel', () => {
    const wrapper = mountComponent({});

    const buttons = wrapper.find('nldd-form-actions').findAll('nldd-button');
    expect(buttons).toHaveLength(1);
    expect(buttons[0]!.attributes('appearance')).toBe('primary');
    expect(wrapper.html()).not.toContain('Annuleren');
  });

  it('rejects an empty field via the form, without calling the callback', async () => {
    const add = vi.fn();
    const wrapper = mountComponent({ add });

    await wrapper.find('[data-testid="member-form"]').trigger('submit');
    await flushPromises();

    expect(add).not.toHaveBeenCalled();
    expect(comboBox(wrapper).attributes('invalid')).toBeDefined();
  });

  it('adds optimistically: the row is there with the chosen role before the API answers', async () => {
    let confirm!: (member: GroupMember) => void;
    const add = vi.fn().mockImplementation(
      () =>
        new Promise<GroupMember>((resolve) => {
          confirm = resolve;
        }),
    );
    const wrapper = mountComponent({ add });

    await pickRole(wrapper, 'editor');
    await fillInAndSubmit(wrapper, 'lid@voorbeeld.nl');

    expect(add).toHaveBeenCalledWith('lid@voorbeeld.nl', 'editor');
    const rows = pageRows(wrapper);
    expect(rows).toHaveLength(1);
    expect(cellTexts(rows[0]!)).toEqual(['lid@voorbeeld.nl', 'Redacteur']);

    confirm(member);
    await flushPromises();

    expect(wrapper.emitted('added')?.[0]).toEqual([member]);
  });

  it('does not get ahead of an address already in the list', async () => {
    let confirm!: (member: GroupMember) => void;
    const add = vi.fn().mockImplementation(
      () =>
        new Promise<GroupMember>((resolve) => {
          confirm = resolve;
        }),
    );
    const wrapper = mountComponent({ members: [member], add });

    await fillInAndSubmit(wrapper, 'lid@voorbeeld.nl');

    expect(add).toHaveBeenCalledWith('lid@voorbeeld.nl', 'reader');
    expect(pageRows(wrapper)).toHaveLength(1);

    confirm(member);
    await flushPromises();

    expect(pageRows(wrapper)).toHaveLength(1);
  });
});

describe('GroupMembersManager (nothing picked)', () => {
  it('refuses an outright empty submit, nothing ever typed', async () => {
    const add = vi.fn();
    const wrapper = mountComponent({ add });

    await wrapper.find('[data-testid="member-form"]').trigger('submit');
    await flushPromises();

    expect(add).not.toHaveBeenCalled();
    expect(comboBox(wrapper).attributes('invalid')).toBeDefined();
  });

  it('refuses what was only typed, name or address, without calling the callback', async () => {
    const add = vi.fn();
    const wrapper = mountComponent({ add });

    await typeAndSubmit(wrapper, 'Cato Jansen');
    await flushPromises();
    await typeAndSubmit(wrapper, 'nieuw@voorbeeld.nl');
    await flushPromises();

    expect(add).not.toHaveBeenCalled();
    expect(comboBox(wrapper).attributes('invalid')).toBeDefined();
  });

  it('clears the notice as soon as typing resumes', async () => {
    const wrapper = mountComponent({});

    await typeAndSubmit(wrapper, 'Cato Jansen');
    expect(comboBox(wrapper).attributes('invalid')).toBeDefined();

    await typeIn(wrapper, 'Cato Jansen c');
    expect(comboBox(wrapper).attributes('invalid')).toBeUndefined();
  });

  it('takes an earlier pick back once typing goes on', async () => {
    const search = vi.fn().mockResolvedValue([suggestionOf()]);
    const add = vi.fn();
    const wrapper = mountComponent({ search, add });

    await typeIn(wrapper, 'ada');
    await pickSuggestion(wrapper, 'ada@voorbeeld.nl');
    await typeAndSubmit(wrapper, 'ada@voorbeeld.n');
    await flushPromises();

    expect(add).not.toHaveBeenCalled();
    expect(comboBox(wrapper).attributes('invalid')).toBeDefined();
  });

  it('still submits a chosen suggestion', async () => {
    const search = vi.fn().mockResolvedValue([suggestionOf()]);
    const add = vi.fn().mockResolvedValue(member);
    const wrapper = mountComponent({ search, add });

    await typeIn(wrapper, 'ada');
    await pickSuggestion(wrapper, 'ada@voorbeeld.nl');
    await wrapper.find('[data-testid="member-form"]').trigger('submit');
    await flushPromises();

    expect(add).toHaveBeenCalledWith('ada@voorbeeld.nl', 'reader');
  });
});

describe('GroupMembersManager (error)', () => {
  it('rolls back a failed add and reports it with a notification', async () => {
    const add = vi.fn().mockRejectedValue(
      new ApiError({
        type: 'about:blank',
        title: 'Ongeldige identifier',
        status: 422,
        detail: 'Verwacht een e-mailadres.',
      }),
    );
    const wrapper = mountComponent({ add });

    await fillInAndSubmit(wrapper, 'onbekend@voorbeeld.nl');
    await flushPromises();

    expect(pageRows(wrapper)).toHaveLength(0);
    const notice = wrapper.find('nldd-notification');
    expect(notice.attributes('variant')).toBe('critical');
    expect(notice.attributes('text')).toBe('Groepslid onbekend@voorbeeld.nl toevoegen is niet gelukt');
    expect(notice.attributes('supporting-text')).toBe('Verwacht een e-mailadres.');
    // A 422 reads the request and refuses what is in it, so the same address
    // gets the same answer.
    expect(notice.find('nldd-button[slot="actions"]').exists()).toBe(false);
    expect(wrapper.emitted('added')).toBeUndefined();
  });

  it.each([
    { status: 409, detail: 'Dit lid zit al in de groep.', again: false },
    { status: 404, detail: 'Deze groep bestaat niet.', again: false },
    { status: 401, detail: 'Je bent niet ingelogd.', again: true },
    { status: 429, detail: 'Het ratelimit-budget is op.', again: true },
    { status: 500, detail: 'Er ging iets mis.', again: true },
    { status: 503, detail: 'Even niet bereikbaar.', again: true },
  ])('offers another go on a $status only where it could land differently', async (refusal) => {
    const add = vi.fn().mockRejectedValue(
      new ApiError({
        type: 'about:blank',
        title: 'Fout',
        status: refusal.status,
        detail: refusal.detail,
      }),
    );
    const wrapper = mountComponent({ add });

    await fillInAndSubmit(wrapper, 'lid@voorbeeld.nl');
    await flushPromises();

    expect(wrapper.find('nldd-notification nldd-button[slot="actions"]').exists()).toBe(
      refusal.again,
    );
  });

  it.each([
    { status: 401, left: 0 },
    { status: 500, left: 1 },
  ])('leaves $left notices of a $status once a change is accepted', async ({ status, left }) => {
    const add = vi.fn().mockRejectedValue(new ApiError({ type: 'about:blank', title: 'Fout', status }));
    const wrapper = mountComponent({ add });
    await fillInAndSubmit(wrapper, 'lid@voorbeeld.nl');
    await flushPromises();
    expect(wrapper.findAll('nldd-notification')).toHaveLength(1);

    acceptedChanges.value += 1;
    await flushPromises();

    expect(wrapper.findAll('nldd-notification')).toHaveLength(left);
  });

  it('offers another go when there was no answer at all', async () => {
    const add = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'));
    const wrapper = mountComponent({ add });

    await fillInAndSubmit(wrapper, 'lid@voorbeeld.nl');
    await flushPromises();

    expect(wrapper.find('nldd-notification nldd-button[slot="actions"]').exists()).toBe(true);
  });

  it('puts the address back in the field with "Opnieuw proberen" and clears the notice', async () => {
    const add = vi
      .fn()
      .mockRejectedValue(new ApiError({ type: 'about:blank', title: 'Serverfout', status: 500 }));
    const wrapper = mountComponent({ add });

    await fillInAndSubmit(wrapper, 'lid@voorbeeld.nl');
    await flushPromises();
    await wrapper.find('nldd-notification nldd-button[slot="actions"]').trigger('click');

    expect(comboBox(wrapper).attributes('value')).toBe('lid@voorbeeld.nl');
    expect(wrapper.find('nldd-notification').exists()).toBe(false);
  });

  it('puts a failed removal back in the list, with a notification', async () => {
    const remove = vi
      .fn()
      .mockRejectedValue(new ApiError({ type: 'about:blank', title: 'Serverfout', status: 500 }));
    const wrapper = mountComponent({ members: [member], remove });

    await removeMember(wrapper, 'lid@voorbeeld.nl');

    expect(pageRows(wrapper)).toHaveLength(1);
    expect(wrapper.find('nldd-notification').attributes('text')).toBe(
      'lid@voorbeeld.nl uit de groep halen is niet gelukt',
    );
    expect(wrapper.emitted('removed')).toBeUndefined();
  });

  it('adds where the role is changed to a refusal that only says what happened', async () => {
    const add = vi.fn().mockRejectedValue(
      new ApiError({
        type: 'about:blank',
        title: 'Conflict',
        status: 409,
        detail: 'Dit lid zit al in de groep.',
        code: 'ALREADY_GROUP_MEMBER',
      }),
    );
    const wrapper = mountComponent({ add });

    await fillInAndSubmit(wrapper, 'lid@voorbeeld.nl');
    await flushPromises();

    expect(wrapper.find('nldd-notification').attributes('supporting-text')).toBe(
      'Dit lid zit al in de groep. De rol wijzig je in het menu achter de regel van dit lid.',
    );
  });
});

describe('GroupMembersManager (what the field reaches)', () => {
  it('says that typing searches the platform and that a member is not choosable', () => {
    const help = mountComponent({})
      .find('nldd-form-field[label="Naam of e-mailadres"]')
      .attributes('help-text');

    expect(help).toContain('Vanaf twee letters');
    expect(help).toContain('Wie al lid is, staat er met die vermelding bij.');
  });
});

describe('GroupMembersManager (suggestions)', () => {
  // Only the timers of the debounce: flushPromises rides on setImmediate, and
  // faking that too would make every await in these tests hang.
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('searches only from two characters, not on every keystroke', async () => {
    const search = vi.fn().mockResolvedValue([suggestionOf()]);
    const wrapper = mountComponent({ search });

    await typeIn(wrapper, 'a');
    await afterDebounce();

    // One letter would fetch the whole directory of the organisation, which
    // is not what this field is for, and the backend refuses it too.
    expect(search).not.toHaveBeenCalled();
    expect(suggestionItems(wrapper)).toHaveLength(0);

    await typeIn(wrapper, 'ad');
    await typeIn(wrapper, 'ada');
    expect(search).not.toHaveBeenCalled();

    await afterDebounce();

    expect(search).toHaveBeenCalledTimes(1);
    expect(search).toHaveBeenCalledWith('ada');
    expect(suggestionItems(wrapper).map((item) => item.attributes('text'))).toEqual([
      'Ada Vermeer, ada@voorbeeld.nl',
    ]);
  });

  it('puts the address in the field on picking a suggestion, with the name in view', async () => {
    const search = vi.fn().mockResolvedValue([suggestionOf()]);
    const add = vi.fn().mockResolvedValue(member);
    const wrapper = mountComponent({ search, add });

    await typeIn(wrapper, 'ada');
    await afterDebounce();
    await pickSuggestion(wrapper, 'ada@voorbeeld.nl');

    // The name reads, the address counts: the address goes to the add route.
    expect(comboBox(wrapper).attributes('text')).toBe('Ada Vermeer');
    expect(comboBox(wrapper).attributes('value')).toBe('ada@voorbeeld.nl');

    await wrapper.find('[data-testid="member-form"]').trigger('submit');
    await flushPromises();

    expect(add).toHaveBeenCalledWith('ada@voorbeeld.nl', 'reader');
    expect(comboBox(wrapper).attributes('value')).toBe('');
  });

  it('says which of the three empty lists it is looking at', async () => {
    const search = vi.fn().mockResolvedValue([]);
    const wrapper = mountComponent({ search });
    const menu = () => wrapper.find('[data-testid="member-suggestions"]').attributes('empty-text');

    expect(menu()).toBe('Typ twee letters om te zoeken');

    await typeIn(wrapper, 'ad');
    expect(menu()).toBe('Zoeken...');

    await afterDebounce();
    expect(menu()).toBe('Niemand gevonden');
  });

  it('marks whoever is already a member, and still lets them be chosen', async () => {
    const search = vi.fn().mockResolvedValue([
      suggestionOf({ alreadyMember: true }),
      suggestionOf({
        identifier: 'sanne@voorbeeld.nl',
        name: 'Sanne Vermeulen',
        email: 'sanne@voorbeeld.nl',
      }),
    ]);
    const wrapper = mountComponent({ search });

    await typeIn(wrapper, 'ver');
    await afterDebounce();

    const items = suggestionItems(wrapper);
    // Whoever is already a member stays in the list: saying so beats leaving
    // the row out and looking broken.
    expect(items.map((item) => item.attributes('text'))).toEqual([
      // Name, address and note as three separated facts, so the name is a name.
      'Ada Vermeer, ada@voorbeeld.nl, al lid',
      'Sanne Vermeulen, sanne@voorbeeld.nl',
    ]);
    // No greying out: acting on it answers with what the server says about it,
    // which a row that cannot be clicked never gets to say.
    expect(items[0]!.attributes('disabled')).toBeUndefined();
    expect(items[1]!.attributes('disabled')).toBeUndefined();
    // The address is always shown, otherwise two namesakes cannot be told
    // apart.
    // Nothing in `details`: that cell does not shrink and wrecks a 320 px row.
    expect(items.map((item) => item.attributes('details'))).toEqual([undefined, undefined]);
  });

  it('refuses a typed address that appears in no suggestion', async () => {
    const search = vi.fn().mockResolvedValue([]);
    const add = vi.fn();
    const wrapper = mountComponent({ search, add });

    await typeIn(wrapper, 'nieuw@voorbeeld.nl');
    await afterDebounce();
    await wrapper.find('[data-testid="member-form"]').trigger('submit');
    await flushPromises();

    expect(add).not.toHaveBeenCalled();
  });

  it('says that the search failed instead of that nobody was found', async () => {
    const search = vi
      .fn()
      .mockRejectedValue(new ApiError({ type: 'about:blank', title: 'Serverfout', status: 500 }));
    const wrapper = mountComponent({ search });

    await typeIn(wrapper, 'ada@voorbeeld.nl');
    await afterDebounce();

    expect(suggestionItems(wrapper)).toHaveLength(0);
    expect(wrapper.find('[data-testid="member-suggestions"]').attributes('empty-text')).toBe(
      'Zoeken is niet gelukt',
    );
    expect(wrapper.find('[data-testid="member-form"] nldd-banner').attributes('text')).toBe(
      'Serverfout',
    );
  });

  it('offers the login when the search is refused without a session', async () => {
    const search = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiError({ type: 'about:blank', title: 'Niet geauthenticeerd', status: 401 }),
      )
      .mockResolvedValueOnce([suggestionOf()]);
    const wrapper = mountComponent({ search });

    await typeIn(wrapper, 'ada');
    await afterDebounce();

    expect(wrapper.find('[data-testid="member-suggestions"]').attributes('empty-text')).toBe(
      'Je bent niet meer ingelogd',
    );
    expect(wrapper.find('[data-testid="sign-in-again"]').attributes('href')).toContain('/-/login');

    await typeIn(wrapper, 'ada v');
    await afterDebounce();

    expect(suggestionItems(wrapper)).toHaveLength(1);
    expect(wrapper.find('nldd-banner').exists()).toBe(false);
  });

  it('shows someone without a name in their profile by their address', async () => {
    const search = vi.fn().mockResolvedValue([
      suggestionOf({
        identifier: 'kaal@voorbeeld.nl',
        name: '',
        email: 'kaal@voorbeeld.nl',
      }),
    ]);
    const wrapper = mountComponent({ search });

    await typeIn(wrapper, 'kaal');
    await afterDebounce();

    // An SSO profile does not have to carry a name. The address then stands
    // where the name would, and not twice on one row.
    const item = suggestionItems(wrapper)[0]!;
    expect(item.attributes('text')).toBe('kaal@voorbeeld.nl');
    expect(item.attributes('details')).toBeUndefined();

    await pickSuggestion(wrapper, 'kaal@voorbeeld.nl');

    expect(comboBox(wrapper).attributes('text')).toBe('kaal@voorbeeld.nl');
  });

  it('leaves no search behind after the form is gone', async () => {
    const search = vi.fn().mockResolvedValue([suggestionOf()]);
    const wrapper = mountComponent({ search });

    await typeIn(wrapper, 'ada');
    wrapper.unmount();
    await afterDebounce();

    // The debounce outlives the component otherwise, and fires at a form that
    // is no longer on screen.
    expect(search).not.toHaveBeenCalled();
  });

  it('names whoever was picked, not the address they were picked by', async () => {
    const search = vi.fn().mockResolvedValue([suggestionOf()]);
    const add = vi
      .fn()
      .mockRejectedValue(new ApiError({ type: 'about:blank', title: 'Serverfout', status: 500 }));
    const wrapper = mountComponent({ search, add });

    await typeIn(wrapper, 'ada');
    await afterDebounce();
    await pickSuggestion(wrapper, 'ada@voorbeeld.nl');
    await wrapper.find('[data-testid="member-form"]').trigger('submit');
    await flushPromises();

    expect(wrapper.find('nldd-notification').attributes('text')).toBe(
      'Groepslid Ada Vermeer toevoegen is niet gelukt',
    );
  });
});

describe('GroupMembersManager (without the right to change it)', () => {
  it('says who can add someone, where the form would only be refused', () => {
    const wrapper = mountComponent({ members: [member], canManage: false });

    // Under the heading of the form, in its place.
    const notice = wrapper.find('[data-testid="members-read-only"]');
    expect(notice.find('h3').text()).toBe('Lid toevoegen');
    expect(notice.find('p').text()).toBe(
      'Alleen een beheerder van de groep kan leden toevoegen, hun rol wijzigen of ze uit de groep halen. In de lijst hierboven zie je wie beheerder is.',
    );
    expect(wrapper.find('[data-testid="member-form"]').exists()).toBe(false);
  });

  it('keeps the list and its roles, and drops the menu with its column', () => {
    const wrapper = mountComponent({
      members: [memberWith({ name: 'Ada Vermeer', role: 'admin' })],
      canManage: false,
    });

    expect(cellTexts(pageRows(wrapper)[0]!)).toEqual(['Ada Vermeer', 'Beheerder']);
    expect(wrapper.find('[data-testid="member-delete-lid@voorbeeld.nl"]').exists()).toBe(false);
    expect(wrapper.findAll('nldd-table-row[slot="header"] nldd-text-cell')).toHaveLength(2);
    // The sentence points at the roles, so a phone shows them too.
    expect(wrapper.find('[hide-below]').exists()).toBe(false);
  });

  it('points an empty list at the form only for whoever has the form', () => {
    const hint = (canManage: boolean) =>
      mountComponent({ canManage }).find('nldd-inline-dialog').attributes('supporting-text');

    expect(hint(true)).toBe('Voeg het eerste groepslid hieronder toe.');
    expect(hint(false)).toBeUndefined();
  });

  it('says nothing about who can to someone who can', () => {
    const wrapper = mountComponent({ members: [member] });

    expect(wrapper.find('[data-testid="members-read-only"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="member-form"]').exists()).toBe(true);
  });
});
