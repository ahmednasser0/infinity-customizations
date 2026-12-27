import logging

from odoo import SUPERUSER_ID
from odoo.api import Environment

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Remove the Technical Report Administrator group (1.24 - 1.28).

    From 1.29 the Technical Report's admin is the Project Administrator
    and nobody else, so the group has nothing left to grant. Taken away
    here rather than left to the upgrade: part of it was written as
    noupdate, and Odoo keeps such records when their file goes.
    """
    env = Environment(cr, SUPERUSER_ID, {})
    for xmlid in ('infinity.group_technical_report_admin',
                  'infinity.res_groups_privilege_technical_report'):
        record = env.ref(xmlid, raise_if_not_found=False)
        if record:
            record.unlink()
            _logger.info('infinity: removed %s', xmlid)
    env['ir.model.data'].search([
        ('module', '=', 'infinity'),
        ('name', 'in', ('group_technical_report_admin',
                        'res_groups_privilege_technical_report')),
    ]).unlink()
