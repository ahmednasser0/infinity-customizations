import logging

from odoo import SUPERUSER_ID
from odoo.api import Environment

_logger = logging.getLogger(__name__)

ROLE_GROUPS = (
    ('admin', 'infinity.group_technical_report_admin'),
    ('dispatcher', 'infinity.group_infinity_dispatcher'),
    ('user', 'infinity.group_technical_report_user'),
)


def migrate(cr, version):
    """Give every user the Infinity role their rights today match, then put
    their Project and Field Service rights in line with it.

    From the snapshot the pre-migrate took: a Technical Report
    Administrator stays Administrator, a Project Administrator becomes a
    Dispatcher, a Project User a User, and anyone else No.

    Then Field Service's Reporting and Configuration are kept to its
    administrators - Dispatchers and Administrators - the way Project's are.
    """
    env = Environment(cr, SUPERUSER_ID, {})
    groups = {role: env.ref(xmlid, raise_if_not_found=False) for role, xmlid in ROLE_GROUPS}
    if not all(groups.values()):
        _logger.warning('infinity: Infinity role groups missing, roles not set')
        return
    cr.execute("SELECT to_regclass('infinity_role_snapshot')")
    if not cr.fetchone()[0]:
        return
    cr.execute("SELECT uid, role FROM infinity_role_snapshot")
    rows = cr.fetchall()
    Users = env['res.users'].with_context(active_test=False, infinity_syncing=True)
    counts = {}
    for uid, role in rows:
        user = Users.browse(uid).exists()
        if not user:
            continue
        commands = [(3, group.id) for group in groups.values()]
        if role:
            commands.append((4, groups[role].id))
        user.write({'group_ids': commands})
        counts[role or 'no'] = counts.get(role or 'no', 0) + 1
    cr.execute("DROP TABLE infinity_role_snapshot")

    env['res.users'].with_context(active_test=False).browse(
        [uid for uid, _role in rows]).exists()._infinity_sync_app_rights()
    _logger.info('infinity: Infinity roles set: %s', counts)

    # Field Service's own Reporting and Configuration, for its administrators
    apps = env['res.users']._infinity_app_groups()
    fsm_manager = apps['manager'] - env.ref('project.group_project_manager')
    if not fsm_manager:
        _logger.warning('infinity: Field Service groups not found, its menus left alone')
        return
    roots = env['ir.model.data'].search([
        ('module', '=', 'industry_fsm'), ('model', '=', 'ir.ui.menu')])
    menus = env['ir.ui.menu'].browse(roots.mapped('res_id')).exists()
    root = menus.filtered(lambda menu: not menu.parent_id)[:1]
    restricted = env['ir.ui.menu']
    for menu in root.child_id:
        if menu.with_context(lang='en_US').name in ('Reporting', 'Configuration'):
            menu.group_ids = [(6, 0, fsm_manager.ids)]
            restricted |= menu
    _logger.info('infinity: Field Service menus kept to its administrators: %s',
                 ', '.join(restricted.mapped('complete_name')) or 'none found')
