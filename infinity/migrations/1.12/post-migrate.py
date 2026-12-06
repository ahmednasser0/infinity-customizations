import logging

from odoo import SUPERUSER_ID
from odoo.api import Environment

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Fold the stage copies already in the database into the stage they copy.

    1.11 stopped new copies being made. The ones made before it are still
    there: on STG every one of New, Planned, In Progress, Done and Cancelled
    existed three times over, each on every project, which put three
    identical columns of each on every board.

    Each copy is folded into the oldest shared stage of its name, the way
    1.11 folds a new one - its projects go to that stage and it is removed.
    Two kinds are left exactly where they are:

      - a copy that holds a task: folding it would move work, and that is a
        decision for a person, not an upgrade
      - a copy an automation rule names in "Stage is set to": the rule would
        go quiet with nobody told

    Names are compared in English, without regard to case or spaces.
    """
    env = Environment(cr, SUPERUSER_ID, {})
    Stage = env['project.task.type']

    named_by_rules = set()
    if 'base.automation' in env:
        rules = env['base.automation'].with_context(active_test=False).search(
            [('trigger', '=', 'on_stage_set')])
        named_by_rules = {rule.trg_field_ref for rule in rules if rule.trg_field_ref}

    shared = Stage.search([('user_id', '=', False)], order='id')
    candidates = shared.filtered(lambda stage: stage.id not in named_by_rules)
    before = len(shared)
    candidates._infinity_fold_into_twins()
    after = Stage.search_count([('user_id', '=', False)])
    _logger.info('infinity: folded %d duplicate project stages (%d -> %d shared)',
                 before - after, before, after)
    env.flush_all()
