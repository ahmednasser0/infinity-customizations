from odoo import api, models

# Odoo keeps a user's own stages - Inbox, Today, This Week and the rest - in
# this same table, told apart by having a Stage Owner. They belong to that
# person's My Tasks and to no project at all, so nothing here touches them.


def _like_literal(text):
    """`text` as an =ilike pattern that matches only itself."""
    return (text.replace('\\', '\\\\')
                .replace('%', '\\%')
                .replace('_', '\\_'))


class ProjectTaskType(models.Model):
    _inherit = 'project.task.type'

    # --- One stage of each name -------------------------------------------
    # Every shared stage is on every project, so two stages of one name are
    # two identical columns on every board, with the tasks split between
    # them. Odoo makes them without being asked: a project created on the
    # fly, from the Project box on a task or an order, is given a brand new
    # stage called New every time, and the examples an empty board offers
    # make To Do, In Progress and Done afresh. Each of those then spread to
    # every project.
    #
    # So a stage is not repeated: one made under a name that a shared
    # stage already has is folded into that stage - its projects are given
    # to the one that exists, and it is removed before anything can use
    # it. A project still ends up on every stage; it just joins the ones
    # there are instead of bringing copies of its own.
    #
    # Names are compared without regard to case or surrounding spaces, in
    # the language of whoever is working. Archived stages do not count: one
    # put away is not one to bring back by typing its name.

    def _infinity_twin(self):
        """The older shared stage this one repeats, if there is one."""
        self.ensure_one()
        if self.user_id or not (self.name or '').strip():
            return self.browse()
        return self.search([
            ('id', '<', self.id),
            ('user_id', '=', False),
            ('name', '=ilike', _like_literal(self.name.strip())),
        ], order='id', limit=1)

    def _infinity_fold_into_twins(self):
        """These stages, each replaced by the older one it repeats.

        Only for stages nothing uses yet. A stage that already holds a task
        is left where it is: folding it would mean moving work, which is a
        different decision from not making a copy in the first place.

        Returns the stages in the same order, twins in place of the copies,
        so a caller that asked for a stage gets the one there is.
        """
        Task = self.env['project.task'].with_context(active_test=False)
        kept = []
        for stage in self:
            twin = stage._infinity_twin()
            if not twin or Task.search_count([('stage_id', '=', stage.id)], limit=1):
                kept.append(stage.id)
                continue
            if stage.project_ids:
                twin.project_ids = [(4, project.id) for project in stage.project_ids]
            stage.unlink()
            kept.append(twin.id)
        return self.browse(kept)

    @api.model_create_multi
    def create(self, vals_list):
        """A new project stage belongs to every project there is.

        A stage with no project against it shows up in none of them, not in
        all of them - Odoo reads that list as the stage's whole audience. So
        a stage made anywhere is given every project, which is what makes it
        appear everywhere - unless a stage of that name is already there,
        in which case that one is what is given back.
        """
        stages = super().create(vals_list)._infinity_fold_into_twins()
        shared = stages.filtered(lambda stage: not stage.user_id)
        if not shared:
            return stages
        projects = self.env['project.project'].search([])
        if projects:
            shared.write({'project_ids': [(4, project.id) for project in projects]})
        return stages
