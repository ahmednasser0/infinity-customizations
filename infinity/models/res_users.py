import logging

from odoo import api, models

_logger = logging.getLogger(__name__)

# --- The Infinity role is what a person may do in Projects and Field Service --
# One choice on the user's form - No, User, Dispatcher, Administrator - and
# the Project and Field Service rights follow from it:
#
#   No             neither app at all
#   User           Project User, Field Service User
#   Dispatcher     Project Administrator, Field Service Administrator - so
#   Administrator  that Reporting and Configuration are theirs to see
#
# The User and Dispatcher Project rights are implied by the role's groups
# (security/infinity_groups.xml). Field Service is Enterprise, its groups
# cannot be named in this module's XML, so they are added here. And a
# Project or Field Service right somebody gives a person by hand, beyond what
# their role allows, is taken back off: the role is the one place this is
# decided.

ROLE_GROUPS = (
    ('admin', 'infinity.group_technical_report_admin'),
    ('dispatcher', 'infinity.group_infinity_dispatcher'),
    ('user', 'infinity.group_technical_report_user'),
)


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _infinity_role(self):
        """'admin', 'dispatcher', 'user', or None for No."""
        self.ensure_one()
        for role, xmlid in ROLE_GROUPS:
            if self.has_group(xmlid):
                return role
        return None

    @api.model
    def _infinity_app_groups(self):
        """{'user': groups, 'manager': groups} of Project and Field Service.

        Field Service's are looked up by name and, failing that, by the
        privilege they sit under: the module is Enterprise, and this one
        cannot read it to be sure of its names.
        """
        Groups = self.env['res.groups']
        user = self.env.ref('project.group_project_user', raise_if_not_found=False) or Groups
        manager = self.env.ref('project.group_project_manager', raise_if_not_found=False) or Groups
        fsm_user = self.env.ref('industry_fsm.group_fsm_user', raise_if_not_found=False)
        fsm_manager = self.env.ref('industry_fsm.group_fsm_manager', raise_if_not_found=False)
        if not (fsm_user and fsm_manager):
            privilege = self.env['res.groups.privilege'].sudo().search(
                [('name', '=', 'Field Service')], limit=1)
            levels = Groups.sudo().search(
                [('privilege_id', '=', privilege.id)], order='sequence, id') if privilege else Groups
            if len(levels) >= 2:
                fsm_user, fsm_manager = levels[0], levels[-1]
        return {
            'user': user | (fsm_user or Groups),
            'manager': manager | (fsm_manager or Groups),
        }

    def _infinity_sync_app_rights(self):
        """Give each of these users the Project and Field Service rights of
        their role, and take back any beyond it."""
        if self.env.context.get('infinity_syncing'):
            return
        apps = self._infinity_app_groups()
        managed = apps['user'] | apps['manager']
        if not managed:
            return
        for user in self.sudo().with_context(infinity_syncing=True, active_test=False):
            if user.share or user._is_superuser():
                continue
            role = user._infinity_role()
            wanted = self.env['res.groups']
            if role:
                wanted |= apps['user']
            if role in ('dispatcher', 'admin'):
                wanted |= apps['manager']
            commands = [(3, group.id) for group in managed & user.group_ids
                        if group not in wanted]
            commands += [(4, group.id) for group in wanted
                         if group not in user.all_group_ids]
            if commands:
                user.write({'group_ids': commands})

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        if not self.env.context.get('install_mode'):
            users._infinity_sync_app_rights()
        return users

    def write(self, vals):
        result = super().write(vals)
        if not self.env.context.get('install_mode') and any(
                key.startswith(('group_ids', 'sel_groups_', 'in_group_', 'all_group_ids'))
                for key in vals):
            self._infinity_sync_app_rights()
        return result


class ResGroups(models.Model):
    _inherit = 'res.groups'

    def write(self, vals):
        """People added to or taken out of a group from Settings > Groups
        get their rights put in line as well."""
        watched = ('user_ids' in vals or 'implied_ids' in vals) and \
            not self.env.context.get('install_mode')
        before = self.sudo().all_user_ids if watched else self.env['res.users']
        result = super().write(vals)
        if watched:
            # those who were in it, and those who are now
            (before | self.sudo().all_user_ids)._infinity_sync_app_rights()
        return result
