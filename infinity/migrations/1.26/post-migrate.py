import logging

from odoo import SUPERUSER_ID
from odoo.api import Environment

_logger = logging.getLogger(__name__)

# What the system has handed out so far: 1.25's 0001/12/2026, and WO/00001
# where 1.25 and this version arrive in the same upgrade. Anything else in
# the field was typed by somebody and is kept.
_GENERATED = r"^([0-9]{4}/[0-9]{2}/[0-9]{4}|WO/[0-9]{5})$"


def migrate(cr, version):
    """Work Order No becomes WO/00001, and a sub-task carries its parent's.

    The sequence is marked noupdate, so its new format is written here
    rather than by the XML. The numbers the system gave out before are
    given out again in the new format, from WO/00001, to the tasks that
    have no parent, oldest first - a sub-task no longer takes a number of
    its own, so it is not counted. Then every sub-task, at any depth, is
    given the number of the task at the top of it.

    Written straight to the table, for the reason 1.25's migration gives:
    this is numbering, not editing, and nothing that watches tasks being
    edited has any business firing for it.
    """
    env = Environment(cr, SUPERUSER_ID, {})
    sequence = env.ref('infinity.seq_infinity_work_order', raise_if_not_found=False)
    if not sequence:
        return
    sequence.write({'prefix': 'WO/', 'suffix': False, 'padding': 5,
                    'number_next': 1})

    cr.execute("""
        SELECT id FROM project_task
         WHERE parent_id IS NULL
           AND (work_order_no IS NULL OR btrim(work_order_no) = ''
                OR work_order_no ~ %s)
         ORDER BY create_date, id
    """, (_GENERATED,))
    roots = [row[0] for row in cr.fetchall()]
    for task_id in roots:
        cr.execute("UPDATE project_task SET work_order_no = %s WHERE id = %s",
                   (sequence.next_by_id(), task_id))

    cr.execute("""
        WITH RECURSIVE tree AS (
            SELECT id, work_order_no AS root_no
              FROM project_task WHERE parent_id IS NULL
            UNION ALL
            SELECT child.id, tree.root_no
              FROM project_task child JOIN tree ON child.parent_id = tree.id
        )
        UPDATE project_task task
           SET work_order_no = tree.root_no
          FROM tree
         WHERE task.id = tree.id
           AND task.parent_id IS NOT NULL
           AND task.work_order_no IS DISTINCT FROM tree.root_no
    """)
    children = cr.rowcount
    env['project.task'].invalidate_model(['work_order_no'])
    _logger.info('infinity: Work Order No renumbered as WO/ on %d tasks, '
                 'and %d sub-tasks given their parent\'s', len(roots), children)
