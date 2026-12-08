from odoo import api, models
from odoo.exceptions import ValidationError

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

    def _infinity_named(self, name):
        """The active shared stage already called `name`, if there is one."""
        return self.search([
            ('user_id', '=', False),
            ('name', '=ilike', _like_literal(name)),
        ], order='id', limit=1)

    def _infinity_shared_name(self, vals):
        """The name a stage about to be made from `vals` would share.

        Empty when the stage would be someone's own: an owner handed in,
        or Odoo's default owner - whoever is working - which applies
        unless the caller says no owner, or the stage is made for a
        project. Empty too for a stage made archived, which takes no
        column on any board.
        """
        context = self.env.context
        if 'user_id' in vals:
            shared = not vals['user_id']
        elif 'default_user_id' in context:
            shared = not context['default_user_id']
        else:
            shared = bool(vals.get('project_ids') or context.get('default_project_id'))
        if not shared or not vals.get('active', True):
            return ''
        return (vals.get('name') or '').strip()

    @api.model_create_multi
    def create(self, vals_list):
        """A new project stage belongs to every project there is.

        A stage with no project against it shows up in none of them, not in
        all of them - Odoo reads that list as the stage's whole audience. So
        a stage made anywhere is given every project, which is what makes it
        appear everywhere.

        And it is not made twice. Asked for under a name a shared stage
        already has - from the + of a board, from the Stages menu, from the
        examples an empty board offers - the one there is is given back
        instead, and no copy ever exists. Two of one name in the same call
        come back as the same stage.

        Module data is left alone: an install or upgrade creating its own
        stages has to get its own records back, to hang its references on.
        """
        if self.env.context.get('install_mode'):
            stages = super().create(vals_list)
        else:
            placed = []         # per vals: a stage there is, or a slot in fresh
            fresh = []          # the vals that do make a stage
            in_batch = {}       # name -> its slot in fresh
            for vals in vals_list:
                name = self._infinity_shared_name(vals)
                key = name.casefold()
                if name:
                    twin = self._infinity_named(name)
                    if twin:
                        placed.append(twin)
                        continue
                    if key in in_batch:
                        placed.append(in_batch[key])
                        continue
                    in_batch[key] = len(fresh)
                placed.append(len(fresh))
                fresh.append(vals)
            made = super().create(fresh) if fresh else self.browse()
            stages = self.browse([
                made[slot].id if isinstance(slot, int) else slot.id
                for slot in placed
            ])
        shared = stages.filtered(lambda stage: not stage.user_id)
        if not shared:
            return stages
        projects = self.env['project.project'].search([])
        if projects:
            shared.write({'project_ids': [(4, project.id) for project in projects]})
        return stages

    @api.constrains('name', 'active')
    def _infinity_check_unique_name(self):
        """No project has two stages of one name.

        create() keeps copies from being made. This is the other way in:
        renaming a stage to a name another one has, or bringing back an
        archived stage whose name has been taken since.

        Checked on a stage's name and its being active, and not on its
        projects. Every new project is put on every stage, and a pair left
        over from before - copies that already hold tasks - would then stop
        any project from being created at all. Those are for someone to
        sort out by hand, and this keeps there from being more of them.
        """
        if self.env.context.get('install_mode'):
            return
        for stage in self:
            name = (stage.name or '').strip()
            if not name or not stage.active or stage.user_id or not stage.project_ids:
                continue
            other = self.search([
                ('id', '!=', stage.id),
                ('user_id', '=', False),
                ('project_ids', 'in', stage.project_ids.ids),
                ('name', '=ilike', _like_literal(name)),
            ], limit=1)
            if other:
                raise ValidationError(self.env._(
                    'There is already a stage called "%(name)s" on project '
                    '%(project)s. A project cannot have two stages with the '
                    'same name - use the one there is, or give this one a '
                    'different name.',
                    name=other.name,
                    project=(other.project_ids & stage.project_ids)[:1].display_name,
                ))
