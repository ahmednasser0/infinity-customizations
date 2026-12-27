import logging

from odoo import SUPERUSER_ID
from odoo.api import Environment

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Make every internal user a Technical Report User.

    Up to 1.30 every internal user could fill Technical Reports in. From
    1.31 that is the User level of the Technical Report rights, and anybody
    with none - No - only reads them. So that nobody loses on the upgrade
    what they could do the day before it, every active internal user starts
    as User; the administrators already in the Administrator group stay
    Administrator. Whoever should be No is set so from their user form.

    Only while the User group has nobody in it of its own, so that this
    never undoes a choice made after it.
    """
    env = Environment(cr, SUPERUSER_ID, {})
    group = env.ref('infinity.group_technical_report_user', raise_if_not_found=False)
    if not group or group.user_ids:
        return
    users = env['res.users'].search([('share', '=', False)])
    group.user_ids = [(4, user.id) for user in users]
    _logger.info('infinity: %d internal users made Technical Report Users', len(users))
