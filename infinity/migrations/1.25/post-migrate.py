import logging

from odoo import SUPERUSER_ID
from odoo.api import Environment

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Number the tasks that have no Work Order No yet.

    From 1.25 every new task is numbered as it is made. The ones made
    before that and left empty are numbered here, oldest first, each with
    the month and year it was made in - so a task from March reads /03/,
    not the month of the upgrade. A number somebody already typed is kept.

    Written straight to the table: this is filling in a number, not editing
    a task, and nothing that watches tasks being edited - automation rules,
    the chatter - has any business firing for it.
    """
    env = Environment(cr, SUPERUSER_ID, {})
    Sequence = env['ir.sequence']
    cr.execute("""
        SELECT id, create_date
          FROM project_task
         WHERE work_order_no IS NULL OR btrim(work_order_no) = ''
         ORDER BY create_date, id
    """)
    rows = cr.fetchall()
    for task_id, created in rows:
        number = Sequence.next_by_code(
            'infinity.work.order',
            sequence_date=created.date() if created else None)
        cr.execute("UPDATE project_task SET work_order_no = %s WHERE id = %s",
                   (number, task_id))
    env['project.task'].invalidate_model(['work_order_no'])
    _logger.info('infinity: numbered %d tasks that had no Work Order No', len(rows))
