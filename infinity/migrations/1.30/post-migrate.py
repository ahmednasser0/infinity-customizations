import logging

from odoo import SUPERUSER_ID
from odoo.api import Environment

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Start the Technical Report Administrator group, back in 1.30, with
    the administrator in it - only while it has nobody, as 1.24 did.

    A database that had 1.29 lost the group and its members then; it is
    created again from security/infinity_groups.xml, empty, because data
    marked noupdate is not applied on an upgrade. Anyone else who should be
    in it is added again from Settings > Groups.
    """
    env = Environment(cr, SUPERUSER_ID, {})
    group = env.ref('infinity.group_technical_report_admin', raise_if_not_found=False)
    if not group or group.user_ids:
        return
    users = env['res.users']
    for xmlid in ('base.user_root', 'base.user_admin'):
        users |= env.ref(xmlid, raise_if_not_found=False) or env['res.users']
    if users:
        group.user_ids = [(4, user.id) for user in users]
    _logger.info('infinity: Technical Report Administrator group started with %s',
                 ', '.join(users.mapped('login')))
