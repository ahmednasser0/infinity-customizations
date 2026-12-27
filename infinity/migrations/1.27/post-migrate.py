import logging

from odoo import SUPERUSER_ID
from odoo.api import Environment

_logger = logging.getLogger(__name__)

# Every format the system has handed out: 1.25's 0001/12/2026, 1.26's
# WO/00001, and this version's 0001-12-2026. Anything else in the field was
# typed by somebody and is kept.
_GENERATED = r"^([0-9]{4}/[0-9]{2}/[0-9]{4}|WO/[0-9]{5}|[0-9]{4}-[0-9]{2}-[0-9]{4})$"


def migrate(cr, version):
    """Work Order No becomes 0001-12-2026.

    As in 1.26: the sequence is noupdate, so its format is written here;
    the numbers the system gave out are given out again in the new one,
    from 0001, to the tasks with no parent, oldest first, each with the
    month and year it was made in; then every sub-task, at any depth, takes
    the number of the task at the top of it. Straight to the table, so
    nothing watching tasks being edited fires for it.
    """
    env = Environment(cr, SUPERUSER_ID, {})
    sequence = env.ref('infinity.seq_infinity_work_order', raise_if_not_found=False)
    if not sequence:
        return
    sequence.write({'prefix': False, 'suffix': '-%(month)s-%(year)s',
                    'padding': 4, 'number_next': 1})

    cr.execute("""
        SELECT id, create_date FROM project_task
         WHERE parent_id IS NULL
           AND (work_order_no IS NULL OR btrim(work_order_no) = ''
                OR work_order_no ~ %s)
         ORDER BY create_date, id
    """, (_GENERATED,))
    roots = cr.fetchall()
    for task_id, created in roots:
        cr.execute("UPDATE project_task SET work_order_no = %s WHERE id = %s",
                   (sequence.next_by_id(sequence_date=created.date() if created else None),
                    task_id))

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
    _logger.info('infinity: Work Order No renumbered as 0001-MM-YYYY on %d tasks, '
                 'and %d sub-tasks given their parent\'s', len(roots), children)
