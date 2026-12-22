import logging

from odoo import SUPERUSER_ID
from odoo.api import Environment

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Start the new Technical Report Administrator group with the
    administrator in it.

    security/infinity_groups.xml says the same for a fresh install, but a
    database that already has this module only gets the group created on
    this upgrade, and data marked noupdate is not applied then. Without
    this the group would start empty, and nobody could change a closed-out
    report until somebody was added by hand.

    Only while the group is empty: anyone taken out of it stays out.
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
