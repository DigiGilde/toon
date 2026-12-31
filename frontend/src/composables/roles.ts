/**
 * Shared role checks against `Me.groupRoles`/`siteRoles` (see
 * `frontend/src/api/types.ts`), so pages and the publish flow do not each
 * grow their own copy of "may this member do X".
 */
import type { Me, Role } from '@/api/types';

const CAN_CREATE_SITE: readonly Role[] = ['editor', 'admin'];
const EDITOR_OR_ADMIN: readonly Role[] = ['editor', 'admin'];

/**
 * Whether `me` may create a site in this group right now: a group role of
 * editor or admin. Mirrors `create_site` in backend/src/toon/api/admin/sites/site.py,
 * which calls `_group_with_role(..., Role.EDITOR)` without a platform-admin
 * bypass, so a platform admin with no group role of their own is not eligible
 * either.
 */
export function mayCreateSiteIn(me: Me | null | undefined, groupSlug: string): boolean {
  return me?.groupRoles.some((r) => r.groupSlug === groupSlug && CAN_CREATE_SITE.includes(r.role)) ?? false;
}

/**
 * Whether `me` is admin of this group. Mirrors `delete_group` in
 * backend/src/toon/api/admin/groups/group.py: group role admin, no platform-admin bypass.
 */
export function isGroupAdmin(me: Me | null | undefined, groupSlug: string): boolean {
  return me?.groupRoles.some((r) => r.groupSlug === groupSlug && r.role === 'admin') ?? false;
}

/**
 * Whether `me` may add, remove and change the members of this group: group
 * role admin, or platform admin. Mirrors the routes in
 * backend/src/toon/api/admin/groups/members.py, which do let a platform admin
 * in. A role on a site in the group does not count.
 */
export function mayManageGroupMembers(me: Me | null | undefined, groupSlug: string): boolean {
  return isGroupAdmin(me, groupSlug) || me?.platformRole === 'admin';
}

/**
 * Whether `me` has a role in this group, a reader's included; no
 * platform-admin bypass. Changing the address of a site needs one besides
 * admin on the site.
 */
export function isGroupMember(me: Me | null | undefined, groupSlug: string): boolean {
  return me?.groupRoles.some((r) => r.groupSlug === groupSlug) ?? false;
}

/**
 * Whether the page of this group opens for `me`: any group role, or platform
 * admin. Mirrors `group_detail` in backend/src/toon/api/admin/groups/group.py.
 * Someone with only a role on a site in the group gets a 403 there, so nothing
 * should link them to it. An unknown member counts as yes: the page itself
 * says why it does not open.
 */
export function mayOpenGroup(me: Me | null | undefined, groupSlug: string): boolean {
  return !me || isGroupMember(me, groupSlug) || me.platformRole === 'admin';
}

/**
 * Whether `me` is editor or admin of this site: the widest of the group role
 * and the site role is one of those. Mirrors `effective_site_role` in the
 * backend, without a platform-admin bypass.
 */
export function isSiteEditor(me: Me | null | undefined, groupSlug: string, siteSlug: string): boolean {
  return (
    (me?.groupRoles.some((r) => r.groupSlug === groupSlug && EDITOR_OR_ADMIN.includes(r.role)) ||
      me?.siteRoles.some(
        (r) => r.groupSlug === groupSlug && r.siteSlug === siteSlug && EDITOR_OR_ADMIN.includes(r.effectiveRole),
      )) ??
    false
  );
}

/**
 * Whether `me` is admin of this site: the widest of the group role and the
 * site role is admin. Mirrors `effective_site_role` in the backend; no
 * platform-admin bypass.
 */
export function isSiteAdmin(me: Me | null | undefined, groupSlug: string, siteSlug: string): boolean {
  return (
    isGroupAdmin(me, groupSlug) ||
    (me?.siteRoles.some(
      (r) => r.groupSlug === groupSlug && r.siteSlug === siteSlug && r.effectiveRole === 'admin',
    ) ?? false)
  );
}
