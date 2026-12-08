import logging

from odoo import SUPERUSER_ID
from odoo.api import Environment

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Remove the project stage copies already in the database.

    1.15 stops new copies of a project stage being made. A copy made
    before it - a stage with the name of an older one of the very same
    company - is removed here, unless it is in use. Left exactly where
    they are, for a person to sort out:

      - a copy a project is in, archived projects included: removing it
        would move the project
      - a stage that came with a module: the module refers to it
      - a copy an automation rule names in "Stage is set to"

    Names are compared in English, without regard to case or spaces.
    """
    env = Environment(cr, SUPERUSER_ID, {})
    Stage = env['project.project.stage']
    Project = env['project.project'].with_context(active_test=False)

    named_by_rules = set()
    if 'base.automation' in env:
        rules = env['base.automation'].with_context(active_test=False).search([
            ('trigger', '=', 'on_stage_set'),
            ('model_name', '=', 'project.project'),
        ])
        named_by_rules = {rule.trg_field_ref for rule in rules if rule.trg_field_ref}
    from_modules = set(env['ir.model.data'].search([
        ('model', '=', 'project.project.stage'),
    ]).mapped('res_id'))

    removed, kept = 0, []
    for stage in Stage.search([], order='id'):
        if not stage.exists() or not stage._infinity_twin():
            continue
        if (stage.id in named_by_rules or stage.id in from_modules
                or Project.search_count([('stage_id', '=', stage.id)], limit=1)):
            kept.append('%s [%d]' % (stage.name, stage.id))
            continue
        stage.unlink()
        removed += 1
    _logger.info('infinity: removed %d duplicate project stages', removed)
    if kept:
        _logger.info('infinity: duplicate project stages left in place (in use): %s',
                     ', '.join(kept))
    env.flush_all()
